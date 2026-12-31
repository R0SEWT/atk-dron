"""Feed-forward / streaming reconstruction of the totoral frames, checked against COLMAP.

Meant for Delta3R / WorldMirror 3, but neither had released code or weights on 2026-12-27
(https://github.com/Wang-pengfei/WorldMirror-3). Two Apache-2.0 substitutes are run instead:
`facebook/map-anything-apache-v1` (all views at once) and `robbyant/lingbot-map` (streaming).

Runs on an existing Colab T4 session, in /content/atk/ff (never creates or stops a session):

    frames: tot/frames/f_XXXXX.jpg (tar xf frames.tar -C tot), poz/ (tar xf pozas_sel.tar -C poz)
    install:
        uv venv --system-site-packages venv
        git clone https://github.com/facebookresearch/map-anything     # tested at b9e220c
        uv pip install --python venv/bin/python -e ./map-anything opencv-python-headless
        git clone https://github.com/Robbyant/lingbot-map
        uv pip install --python venv/bin/python --no-deps -e ./lingbot-map
    run:
        venv/bin/python reconstruct_feedforward.py infer --run tot    # 226 frames, capture order
        venv/bin/python reconstruct_feedforward.py infer --run both   # plus 12 high-altitude frames
        venv/bin/python reconstruct_feedforward.py infer-lingbot --run tot    # and --run both
        # COLMAP baseline poses: reconstruct_totoral.py `sfm` stage with ROOT=/content/atk/ff/colmap
        sfmenv/bin/python reconstruct_feedforward.py export-colmap    # needs pycolmap
        venv/bin/python reconstruct_feedforward.py match              # pose-free SIFT matches
        venv/bin/python reconstruct_feedforward.py evaluate           # metrics.json, plots
        venv/bin/python reconstruct_feedforward.py render             # point cloud views

All lengths are in model units; nothing here is claimed to be metres.
"""

import argparse
import itertools
import json
import os
import time
from pathlib import Path

import numpy as np

ROOT = Path("/content/atk/ff")
OUT = ROOT / "out"
TOT = ROOT / "tot" / "frames"
POZ = ROOT / "poz"
MODEL = "facebook/map-anything-apache-v1"
TAGS = ("tot", "both", "lb_tot", "lb_both")  # lb_ = LingBot-Map
COLMAP_DROPPED = [(75, 110), (123, 191), (475, 504)]  # seconds, low nadir strips


def stamp(name):
    """Capture time in seconds for totoral frames, None for the high-altitude ones."""
    return int(name[2:7]) / 10 if name.startswith("f_") else None


def frame_paths(run):
    paths = sorted(TOT.glob("*.jpg"))
    if run == "both":
        paths += sorted((POZ / "frames").glob("*.jpg"))
    return paths


# --------------------------------------------------------------------------- inference


def infer(run, minibatch, amp):
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    import torch
    from mapanything.models import MapAnything
    from mapanything.utils.image import load_images

    OUT.mkdir(exist_ok=True)
    paths = frame_paths(run)
    t = time.time()
    model = MapAnything.from_pretrained(MODEL).to("cuda").eval()
    load_s = time.time() - t

    # The dense outputs of 200+ views plus their pointmap conversion do not fit beside the
    # network on a 16 GB card: finish everything after the prediction heads on the CPU.
    head = model.downstream_head

    def head_on_cpu(*a, **k):
        dense, pose, scale = head(*a, **k)

        def cpu(o):
            return o.__class__(**{key: v.cpu() for key, v in o.__dict__.items()})

        torch.cuda.empty_cache()
        return cpu(dense), None if pose is None else cpu(pose), scale.cpu()

    model.downstream_head = head_on_cpu
    views = load_images([str(p) for p in paths])
    shape = tuple(views[0]["img"].shape[-2:])
    print(f"{len(views)} views at {shape}, model loaded in {load_s:.0f}s", flush=True)

    torch.cuda.reset_peak_memory_stats()
    t = time.time()
    preds = model.infer(
        views,
        memory_efficient_inference=True,
        minibatch_size=minibatch,
        use_amp=True,
        amp_dtype=amp,
        apply_mask=True,
        mask_edges=True,
    )
    infer_s = time.time() - t
    peak = torch.cuda.max_memory_allocated() / 1e9
    peak_res = torch.cuda.max_memory_reserved() / 1e9

    def stack(key, dtype):
        return np.stack([p[key][0].float().cpu().numpy().astype(dtype) for p in preds])

    data = {
        "names": np.array([p.name for p in paths]),
        "c2w": stack("camera_poses", np.float64),
        "K": stack("intrinsics", np.float64),
        "depth": stack("depth_z", np.float32)[..., 0],
        "conf": stack("conf", np.float16),
        "mask": stack("mask", bool)[..., 0],
        "rgb": (stack("img_no_norm", np.float32) * 255).clip(0, 255).astype(np.uint8),
    }
    h, w = shape
    sc = max(w / 1920, h / 1080)  # resize, then centre crop
    data["pix"] = np.array([sc, sc, (1920 * sc - w) / 2, (1080 * sc - h) / 2])
    np.savez(OUT / f"run_{run}.npz", **data)
    info = {
        "model": MODEL,
        "views": len(paths),
        "input_hw": shape,
        "amp": amp,
        "minibatch": minibatch,
        "inference_s": infer_s,
        "model_load_s": load_s,
        "peak_vram_allocated_gb": peak,
        "peak_vram_reserved_gb": peak_res,
        "nonfinite_poses": int((~np.isfinite(data["c2w"]).all((1, 2))).sum()),
        "mask_fraction": float(data["mask"].mean()),
    }
    (OUT / f"infer_{run}.json").write_text(json.dumps(info, indent=1))
    print(info)


def infer_lingbot(run, window):
    """Streaming: frames are fed one by one in capture order (the high frames come last)."""
    import torch
    from huggingface_hub import hf_hub_download
    from lingbot_map.models.gct_stream import GCTStream
    from lingbot_map.utils.load_fn import load_and_preprocess_images
    from lingbot_map.utils.pose_enc import pose_encoding_to_extri_intri

    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    OUT.mkdir(exist_ok=True)
    paths = frame_paths(run)
    t = time.time()
    model = GCTStream(
        img_size=518,
        patch_size=14,
        enable_3d_rope=True,
        max_frame_num=1024,
        kv_cache_sliding_window=window,
        kv_cache_scale_frames=8,
        kv_cache_cross_frame_special=True,
        kv_cache_include_scale_frames=True,
        use_sdpa=True,
        camera_num_iterations=4,
    )
    ck = hf_hub_download("robbyant/lingbot-map", "lingbot-map-long.pt")
    ck = torch.load(ck, map_location="cpu", weights_only=False)
    missing, unexpected = model.load_state_dict(ck.get("model", ck), strict=False)
    assert not missing and not unexpected, (len(missing), len(unexpected))
    del ck
    model = model.to("cuda").eval()
    model.aggregator = model.aggregator.to(torch.float16)
    load_s = time.time() - t
    images = load_and_preprocess_images(
        [str(p) for p in paths], mode="crop", image_size=518, patch_size=14
    )
    h, w = images.shape[-2:]

    torch.cuda.reset_peak_memory_stats()
    t = time.time()
    with torch.no_grad(), torch.amp.autocast("cuda", dtype=torch.float16):
        p = model.inference_streaming(
            images.cuda(),
            num_scale_frames=8,
            keyframe_interval=1,
            output_device=torch.device("cpu"),
        )
    infer_s = time.time() - t
    peak = torch.cuda.max_memory_allocated() / 1e9
    peak_res = torch.cuda.max_memory_reserved() / 1e9

    # The camera head is camera-to-world (demo.py inverts it for its viewer).
    e, k = pose_encoding_to_extri_intri(p["pose_enc"].float(), (h, w))
    c2w = np.tile(np.eye(4), (len(paths), 1, 1))
    c2w[:, :3] = e[0].cpu().numpy()
    depth = p["depth"][0, ..., 0].float().numpy()
    conf = p["depth_conf"][0].float().numpy()
    data = {
        "names": np.array([x.name for x in paths]),
        "c2w": c2w,
        "K": k[0].cpu().numpy().astype(np.float64),
        "depth": depth,
        "conf": conf.astype(np.float16),
        "mask": (conf > 1.5) & (depth > 0),  # demo.py's default confidence threshold
        "rgb": (images.permute(0, 2, 3, 1).numpy() * 255).clip(0, 255).astype(np.uint8),
        "pix": np.array([w / 1920, h / 1080, 0.0, 0.0]),
    }
    np.savez(OUT / f"run_lb_{run}.npz", **data)
    info = {
        "model": "robbyant/lingbot-map lingbot-map-long.pt",
        "views": len(paths),
        "input_hw": (h, w),
        "amp": "fp16",
        "kv_cache_sliding_window": window,
        "inference_s": infer_s,
        "model_load_s": load_s,
        "peak_vram_allocated_gb": peak,
        "peak_vram_reserved_gb": peak_res,
        "nonfinite_poses": int((~np.isfinite(c2w).all((1, 2))).sum()),
        "mask_fraction": float(data["mask"].mean()),
    }
    (OUT / f"infer_lb_{run}.json").write_text(json.dumps(info, indent=1))
    print(info)


# --------------------------------------------------------------- COLMAP poses and matches


def export_colmap():
    import pycolmap

    root = ROOT / "colmap" / "sfm"
    summary = json.loads((root / "sfm.json").read_text())
    best = summary["models"][0]
    rec = pycolmap.Reconstruction(root / "sparse" / str(best["model"]))
    cam = next(iter(rec.cameras.values()))
    out = {
        "registered": best["registered"],
        "points3D": best["points3D"],
        "reproj_px": best["mean_reproj_error_px"],
        "submodels": [m["registered"] for m in summary["models"]],
        "times": summary["times"],
        "camera": {"params": list(cam.params), "width": cam.width, "height": cam.height},
        "poses": {},
    }
    for im in rec.images.values():
        if im.has_pose:
            m = np.eye(4)
            m[:3] = im.cam_from_world().matrix()
            out["poses"][im.name] = np.linalg.inv(m).tolist()
    OUT.mkdir(exist_ok=True)
    (OUT / "colmap_poses.json").write_text(json.dumps(out))
    print({k: v for k, v in out.items() if k != "poses"})


def match():
    """SIFT matches filtered by a RANSAC fundamental matrix; uses no predicted pose."""
    import cv2

    cv2.setRNGSeed(0)
    rng = np.random.default_rng(0)
    paths = frame_paths("both")
    names = [p.name for p in paths]
    sift = cv2.SIFT_create(nfeatures=2500)
    feats = []
    for p in paths:
        g = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        g = cv2.resize(g, (960, 540), interpolation=cv2.INTER_AREA)
        k, d = sift.detectAndCompute(g, None)
        feats.append((np.array([x.pt for x in k], np.float32), d))
    n_tot = sum(n.startswith("f_") for n in names)

    pairs = {}
    for i in range(n_tot):
        for off in (1, 2, 5):
            j = i + off
            if j < n_tot and stamp(names[j]) - stamp(names[i]) <= 10:
                pairs[(i, j)] = "short"
        far = [j for j in range(i + 1, n_tot) if stamp(names[j]) - stamp(names[i]) > 30]
        for j in rng.choice(far, min(12, len(far)), replace=False):
            pairs[(i, int(j))] = "long"
    for i in range(n_tot, len(names)):  # high-altitude frames against every 4th low frame
        for j in range(0, n_tot, 4):
            pairs[(j, i)] = "cross"
        for j in range(n_tot, i):
            pairs[(j, i)] = "high"

    bf = cv2.FlannBasedMatcher({"algorithm": 1, "trees": 4}, {"checks": 48})
    out, meta = {}, []
    for c, ((i, j), kind) in enumerate(sorted(pairs.items())):
        (ki, di), (kj, dj) = feats[i], feats[j]
        if di is None or dj is None or len(ki) < 8 or len(kj) < 8:
            continue
        good = [
            m[0]
            for m in bf.knnMatch(di, dj, k=2)
            if len(m) == 2 and m[0].distance < 0.75 * m[1].distance
        ]
        if len(good) < 30:
            continue
        a = ki[[m.queryIdx for m in good]]
        b = kj[[m.trainIdx for m in good]]
        try:
            _, inl = cv2.findFundamentalMat(a, b, cv2.USAC_MAGSAC, 1.0, 0.999, 5000)
        except cv2.error:  # MAGSAC asserts on some degenerate match sets
            continue
        if inl is None or inl.sum() < 30:
            continue
        keep = inl.ravel().astype(bool)
        a, b = a[keep], b[keep]
        if len(a) > 200:
            s = rng.choice(len(a), 200, replace=False)
            a, b = a[s], b[s]
        out[f"{len(meta)}"] = np.stack([a, b]) * 2.0  # pixels of a 1920x1080 frame
        meta.append((names[i], names[j], kind))
        if c % 500 == 0:
            print(c, "/", len(pairs), flush=True)
    np.savez(OUT / "matches.npz", meta=np.array(meta), **out)
    print("pairs kept", len(meta), "of", len(pairs))


# --------------------------------------------------------------------------- evaluation


def skew(t):
    return np.array([[0, -t[2], t[1]], [t[2], 0, -t[0]], [-t[1], t[0], 0]])


def sampson(xa, xb, c2w_a, c2w_b, f):
    """Median Sampson distance; xa/xb are normalised coordinates, f converts to 1920 px."""
    rel = np.linalg.inv(c2w_b) @ c2w_a
    t = rel[:3, 3]
    E = skew(t / (np.linalg.norm(t) + 1e-12)) @ rel[:3, :3]
    a = np.c_[xa, np.ones(len(xa))]
    b = np.c_[xb, np.ones(len(xb))]
    Ea, Etb = a @ E.T, b @ E
    num = np.abs((b * Ea).sum(1))
    den = np.sqrt((Ea[:, :2] ** 2).sum(1) + (Etb[:, :2] ** 2).sum(1)) + 1e-12
    return float(np.median(num / den) * f)


def load_run(run):
    z = np.load(OUT / f"run_{run}.npz")
    data = {k: z[k] for k in z.files}
    if "pix" not in data:  # MapAnything preprocessing: resize, then centre crop
        h, w = data["depth"].shape[1:]
        sc = max(w / 1920, h / 1080)
        data["pix"] = np.array([sc, sc, (1920 * sc - w) / 2, (1080 * sc - h) / 2])
    return data


def umeyama(src, dst):
    ms, md = src.mean(0), dst.mean(0)
    s, d = src - ms, dst - md
    U, S, Vt = np.linalg.svd(d.T @ s / len(src))
    D = np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))])
    R = U @ D @ Vt
    scale = np.trace(np.diag(S) @ D) / (s**2).sum(1).mean()
    return scale, R, md - scale * R @ ms


def robust_umeyama(src, dst):
    """Similarity fitted on the best-fitting half (RANSAC on 3 points), residuals on all."""
    rng = np.random.default_rng(0)
    best = None
    for _ in range(3000):
        s = rng.choice(len(src), 3, replace=False)
        sc, R, t = umeyama(src[s], dst[s])
        r = np.linalg.norm(sc * src @ R.T + t - dst, axis=1)
        if best is None or np.median(r) < best[0]:
            best = (np.median(r), r)
    inl = best[1] <= np.percentile(best[1], 50)
    return umeyama(src[inl], dst[inl])


def world_frame(run):
    """Rotation and origin putting the ground plane at z=0, cameras above; totoral frames."""
    c2w, K, depth, mask = run["c2w"], run["K"], run["depth"], run["mask"]
    pts = []
    h, w = depth.shape[1:]
    v, u = np.mgrid[0:h:12, 0:w:12]
    for i, name in enumerate(run["names"]):
        if not str(name).startswith("f_"):
            continue
        m = mask[i, v, u]
        d = depth[i, v, u][m]
        rays = np.linalg.inv(K[i]) @ np.stack([u[m], v[m], np.ones(m.sum())])
        pts.append((c2w[i, :3, :3] @ (rays * d)).T + c2w[i, :3, 3])
    pts = np.concatenate(pts)
    rng = np.random.default_rng(0)
    tol = 0.01 * np.linalg.norm(np.percentile(pts, 95, 0) - np.percentile(pts, 5, 0))
    best = (0, None)
    for _ in range(1500):  # RANSAC ground plane
        a, b, c = pts[rng.choice(len(pts), 3, replace=False)]
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) == 0:
            continue
        n /= np.linalg.norm(n)
        count = (np.abs((pts[::7] - a) @ n) < tol).sum()
        if count > best[0]:
            best = (count, (n, a))
    n, a = best[1]
    inl = np.abs((pts - a) @ n) < tol
    centre = pts[inl].mean(0)
    _, _, vt = np.linalg.svd(pts[inl] - centre, full_matrices=False)
    n = vt[2]
    if np.dot(np.median(c2w[:, :3, 3], 0) - centre, n) < 0:
        n = -n
    x = vt[0]
    return np.stack([x, np.cross(n, x), n]), centre, float(inl.mean())


def evaluate():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colmap = json.loads((OUT / "colmap_poses.json").read_text())
    z = np.load(OUT / "matches.npz")
    meta = z["meta"]
    matches = [z[str(i)] for i in range(len(meta))]
    cp = colmap["camera"]
    f0, cx, cy, k1 = cp["params"]

    def undistort(x):  # SIMPLE_RADIAL, iterative
        d = (x - [cx, cy]) / f0
        u = d.copy()
        for _ in range(20):
            u = d / (1 + k1 * (u**2).sum(1, keepdims=True))
        return u

    colpose = {n: np.array(p) for n, p in colmap["poses"].items()}
    result = {"colmap_rerun": {k: v for k, v in colmap.items() if k not in ("poses",)}}

    def summary(vals):
        vals = np.array(vals)
        if not len(vals):
            return {"n": 0}
        return {
            "n": len(vals),
            "median_px": float(np.median(vals)),
            "p90_px": float(np.percentile(vals, 90)),
            "frac_under_3px": float((vals < 3).mean()),
            "frac_under_10px": float((vals < 10).mean()),
        }

    runs = {r: load_run(r) for r in TAGS if (OUT / f"run_{r}.npz").exists()}

    for tag, run in runs.items():
        names = [str(n) for n in run["names"]]
        idx = {n: i for i, n in enumerate(names)}
        h, w = run["depth"].shape[1:]
        # 1920x1080 pixel -> network pixel (resize then centre crop).
        scale, off = run["pix"][:2], run["pix"][2:]
        sc = float(scale.mean())
        c2w, K, depth, mask = run["c2w"], run["K"], run["depth"], run["mask"]
        fpx = float(np.median(K[:, 0, 0])) / sc

        per_pair = []
        for (a, b, kind), xy in zip(meta, matches):
            a, b, kind = str(a), str(b), str(kind)
            if a not in idx or b not in idx:
                continue
            i, j = idx[a], idx[b]
            pa, pb = xy[0] * scale - off, xy[1] * scale - off
            na = (np.c_[pa, np.ones(len(pa))] @ np.linalg.inv(K[i]).T)[:, :2]
            nb = (np.c_[pb, np.ones(len(pb))] @ np.linalg.inv(K[j]).T)[:, :2]
            rec = {"a": a, "b": b, "kind": kind}
            rec["ff_sampson"] = sampson(na, nb, c2w[i], c2w[j], fpx)
            # Transfer a match through predicted depth: checks depth, pose and scale together.
            u = np.clip(np.round(pa[:, 0]).astype(int), 0, w - 1)
            v = np.clip(np.round(pa[:, 1]).astype(int), 0, h - 1)
            ok = mask[i, v, u]
            if ok.sum() >= 10:
                X = np.c_[na[ok], np.ones(ok.sum())] * depth[i, v[ok], u[ok]][:, None]
                X = X @ c2w[i, :3, :3].T + c2w[i, :3, 3]
                Y = (X - c2w[j, :3, 3]) @ c2w[j, :3, :3]
                proj = (Y / np.maximum(Y[:, 2:], 1e-6)) @ K[j].T
                rec["ff_transfer"] = float(
                    np.median(np.linalg.norm(proj[:, :2] - pb[ok], axis=1)) / sc
                )
            if a in colpose and b in colpose:
                rec["col_sampson"] = sampson(
                    undistort(xy[0]), undistort(xy[1]), colpose[a], colpose[b], f0
                )
            per_pair.append(rec)

        res = {"pairs": {}}
        for kind in ("short", "long", "cross", "high"):
            sub = [p for p in per_pair if p["kind"] == kind]
            both = [p for p in sub if "col_sampson" in p]
            res["pairs"][kind] = {
                "ff_epipolar_all": summary([p["ff_sampson"] for p in sub]),
                "ff_transfer_all": summary([p["ff_transfer"] for p in sub if "ff_transfer" in p]),
                "ff_epipolar_on_colmap_pairs": summary([p["ff_sampson"] for p in both]),
                "colmap_epipolar_same_pairs": summary([p["col_sampson"] for p in both]),
            }

        per_frame = {}
        for n in names:
            vals = [
                p["ff_sampson"] for p in per_pair if p["kind"] == "short" and n in (p["a"], p["b"])
            ]
            tr = [
                p["ff_transfer"]
                for p in per_pair
                if "ff_transfer" in p and p["kind"] == "short" and n in (p["a"], p["b"])
            ]
            per_frame[n] = {
                "epipolar_px": float(np.median(vals)) if vals else None,
                "transfer_px": float(np.median(tr)) if tr else None,
                "colmap": n in colpose,
            }

        def group(sel, per_frame=per_frame):
            e = [
                per_frame[n]["epipolar_px"] for n in sel if per_frame[n]["epipolar_px"] is not None
            ]
            t = [
                per_frame[n]["transfer_px"] for n in sel if per_frame[n]["transfer_px"] is not None
            ]
            return {"frames": len(sel), "epipolar": summary(e), "transfer": summary(t)}

        tot = [n for n in names if n.startswith("f_")]
        dropped = [n for n in tot if any(a <= stamp(n) <= b for a, b in COLMAP_DROPPED)]
        res["frames"] = {
            "all_low": group(tot),
            "colmap_registered": group([n for n in tot if n in colpose]),
            "colmap_failed": group([n for n in tot if n not in colpose]),
            "dropped_nadir_strips": group(dropped),
            **{
                f"strip_{a}_{b}s": group([n for n in tot if a <= stamp(n) <= b])
                for a, b in COLMAP_DROPPED
            },
        }

        # Trajectory agreement with COLMAP (arbitrary units on both sides).
        common = [n for n in tot if n in colpose]
        A = np.array([c2w[idx[n], :3, 3] for n in common])
        B = np.array([colpose[n][:3, 3] for n in common])
        extent = float(np.linalg.norm(B - B.mean(0), axis=1).max())
        res["vs_colmap"] = {"common_frames": len(common), "colmap_extent_radius": extent}
        for label, fn in (("least_squares", umeyama), ("robust", robust_umeyama)):
            s, R, t = fn(A, B)
            r = np.linalg.norm(s * A @ R.T + t - B, axis=1)
            ang = [
                np.degrees(
                    np.arccos(
                        np.clip(
                            (np.trace((R @ c2w[idx[n], :3, :3]).T @ colpose[n][:3, :3]) - 1) / 2,
                            -1,
                            1,
                        )
                    )
                )
                for n in common
            ]
            res["vs_colmap"][label] = {
                "rmse": float(np.sqrt((r**2).mean())),
                "median": float(np.median(r)),
                "max": float(r.max()),
                "median_over_radius": float(np.median(r) / extent),
                "rmse_over_radius": float(np.sqrt((r**2).mean()) / extent),
                "rotation_median_deg": float(np.median(ang)),
                "rotation_p90_deg": float(np.percentile(ang, 90)),
                "fraction_within_5pct_radius": float((r < 0.05 * extent).mean()),
            }

        # Local agreement, free of accumulated drift. (A single global rotation is ill-defined
        # when the shared frames are nearly collinear, so also compare frame-to-frame rotations.)
        rel = []
        for a, b in itertools.pairwise(common):
            if stamp(b) - stamp(a) <= 5:
                Ra = c2w[idx[b], :3, :3].T @ c2w[idx[a], :3, :3]
                Rb = colpose[b][:3, :3].T @ colpose[a][:3, :3]
                rel.append(np.degrees(np.arccos(np.clip((np.trace(Ra.T @ Rb) - 1) / 2, -1, 1))))
        res["vs_colmap"]["consecutive_rotation_error_deg"] = {
            "n": len(rel),
            "median": float(np.median(rel)),
            "p90": float(np.percentile(rel, 90)),
        }
        gaps = np.where(np.diff([stamp(n) for n in common]) > 5)[0] + 1
        segs = []
        for seg in np.split(np.arange(len(common)), gaps):
            if len(seg) < 8:
                continue
            s, R, t = umeyama(A[seg], B[seg])
            r = np.linalg.norm(s * A[seg] @ R.T + t - B[seg], axis=1)
            radius = np.linalg.norm(B[seg] - B[seg].mean(0), axis=1).max()
            segs.append(
                {
                    "from_s": stamp(common[seg[0]]),
                    "to_s": stamp(common[seg[-1]]),
                    "frames": len(seg),
                    "rmse_over_segment_radius": float(np.sqrt((r**2).mean()) / radius),
                    "scale_to_colmap": float(s),
                }
            )
        res["vs_colmap"]["segments"] = segs

        # Ground-plane frame: heights, view angles, jumps.
        R0, origin, ground_frac = world_frame(run)
        C = (c2w[:, :3, 3] - origin) @ R0.T
        fwd = c2w[:, :3, 2] @ R0.T
        pitch = np.degrees(np.arcsin(np.clip(fwd[:, 2], -1, 1)))
        it = [idx[n] for n in tot]
        times = np.array([stamp(n) for n in tot])
        step = np.linalg.norm(np.diff(C[it], axis=0), axis=1)
        dt = np.diff(times)
        speed = np.where(dt <= 3, step / np.maximum(dt, 0.1), np.nan)
        med = np.nanmedian(speed)
        res["trajectory"] = {
            "ground_inlier_fraction": ground_frac,
            "cameras_below_ground": int((C[:, 2] <= 0).sum()),
            "median_speed_units_per_s": float(med),
            "jumps_over_5x_median_speed": [
                [tot[k], tot[k + 1], float(speed[k] / med)] for k in np.where(speed > 5 * med)[0]
            ],
            "low_frames_height_median": float(np.median(C[it, 2])),
            "strip_heights": {
                f"{a}-{b}s": float(np.median([C[idx[n], 2] for n in tot if a <= stamp(n) <= b]))
                for a, b in COLMAP_DROPPED
            },
            "focal_px_1920_median": fpx,
            "focal_px_1920_p5_p95": [float(x) for x in np.percentile(K[it, 0, 0] / sc, [5, 95])],
            "colmap_focal_px_1920": float(f0),
        }
        hi = [i for i, n in enumerate(names) if not n.startswith("f_")]
        if hi:
            mp = {m["file"]: m for m in json.loads((POZ / "meta_pozas.json").read_text())}
            unit = [C[i, 2] / mp[names[i]]["height_m"] for i in hi]
            res["high_altitude_check"] = [
                {
                    "name": names[i],
                    "pred_height_units": float(C[i, 2]),
                    "log_height_m": mp[names[i]]["height_m"],
                    "pred_pitch_deg": float(pitch[i]),
                    "log_pitch_deg": mp[names[i]]["gimbal_pitch_deg"],
                }
                for i in hi
            ]
            res["high_altitude_units_per_m_median"] = float(np.median(unit))
            res["high_altitude_units_per_m_min_max"] = [float(min(unit)), float(max(unit))]

        result[tag] = res
        (OUT / f"per_frame_{tag}.json").write_text(json.dumps(per_frame, indent=0))

        # Plots: MapAnything path, and COLMAP (robustly aligned) for reference.
        method = "LingBot-Map" if tag.startswith("lb_") else "MapAnything"
        s, R, t = robust_umeyama(B, A)
        Bm = (s * B @ R.T + t - origin) @ R0.T
        brk = np.where(dt > 5)[0] + 1
        fig, ax = plt.subplots(3, 1, figsize=(13, 22), gridspec_kw={"height_ratios": [3, 1.2, 1.2]})
        for a_, (p, q, lab) in zip(
            ax, [(0, 1, "top view (x, y)"), (0, 2, "side view (x, z)"), (1, 2, "side view (y, z)")]
        ):
            for seg in np.split(np.array(it), brk):
                a_.plot(C[seg, p], C[seg, q], color="0.7", lw=0.8)
            sc_ = a_.scatter(C[it, p], C[it, q], c=times, cmap="turbo", s=22, label=method)
            a_.scatter(
                Bm[:, p], Bm[:, q], marker="x", c="k", s=14, lw=0.7, label="COLMAP (aligned)"
            )
            if hi:
                a_.scatter(C[hi, p], C[hi, q], marker="^", c="magenta", s=50, label="high frames")
            if q == 2:
                a_.axhline(0, color="brown", lw=1)
            a_.set_aspect("equal", adjustable="datalim")
            a_.set_title(f"{tag}: {lab}, colour = capture time [s], relative units")
            a_.legend(loc="best")
        for k in range(0, len(it), 10):
            ax[0].annotate(f"{times[k]:.0f}", (C[it[k], 0], C[it[k], 1]), fontsize=7)
        fig.colorbar(sc_, ax=ax, shrink=0.4)
        fig.savefig(OUT / f"trajectory_{tag}.png", dpi=90)
        plt.close(fig)

        # One panel per time window, so overlapping passes can be told apart.
        windows = [
            (0, 75),
            (75, 110),
            (110, 123),
            (123, 191),
            (191, 300),
            (300, 400),
            (400, 475),
            (475, 504),
            (504, 1e9),
        ]
        fig, ax = plt.subplots(3, 3, figsize=(15, 15))
        for a_, (lo, hi_) in zip(ax.ravel(), windows):
            a_.scatter(C[it, 0], C[it, 1], c="0.85", s=6)
            sel = [idx[n] for n in tot if lo <= stamp(n) < hi_]
            if sel:
                a_.plot(C[sel, 0], C[sel, 1], color="0.5", lw=0.7)
                a_.scatter(
                    C[sel, 0], C[sel, 1], c=[stamp(names[i]) for i in sel], cmap="viridis", s=16
                )
                for i in sel[:: max(1, len(sel) // 12)]:
                    d = fwd[i, :2] * np.median(C[it, 2]) * 0.6
                    a_.arrow(C[i, 0], C[i, 1], d[0], d[1], color="red", lw=0.5, head_width=0.0)
            a_.set_aspect("equal", adjustable="datalim")
            drop = " (COLMAP dropped)" if (lo, hi_) in COLMAP_DROPPED else ""
            a_.set_title(f"{lo:.0f}-{min(hi_, times.max()):.0f} s{drop}, n={len(sel)}")
        fig.tight_layout()
        fig.savefig(OUT / f"windows_{tag}.png", dpi=80)
        plt.close(fig)

    (OUT / "metrics.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


# ------------------------------------------------------------------------------ renders


def cloud(run, sel, origin, R0, stride=2):
    c2w, K = run["c2w"], run["K"]
    h, w = run["depth"].shape[1:]
    v, u = np.mgrid[0:h:stride, 0:w:stride]
    P, C = [], []
    for i in sel:
        conf = run["conf"][i].astype(np.float32)
        m = run["mask"][i, v, u] & (conf[v, u] >= np.percentile(conf, 15))
        rays = np.linalg.inv(K[i]) @ np.stack([u[m], v[m], np.ones(m.sum())])
        X = (c2w[i, :3, :3] @ (rays * run["depth"][i, v, u][m])).T + c2w[i, :3, 3]
        P.append(((X - origin) @ R0.T).astype(np.float32))
        C.append(run["rgb"][i, v, u][m])
    return np.concatenate(P), np.concatenate(C)


def splat(P, C, R, centre, extent, size, radius=1):
    """Orthographic z-buffered point render. Rows of R are right, down, forward."""
    X = (P - centre) @ R.T
    W, H = size
    s = min(W / extent[0], H / extent[1])
    u = np.round(X[:, 0] * s + W / 2).astype(int)
    v = np.round(X[:, 1] * s + H / 2).astype(int)
    order = np.argsort(-X[:, 2])  # far first, near overwrites
    u, v, col = u[order], v[order], C[order]
    img = np.full((H, W, 3), 255, np.uint8)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            x, y = u + dx, v + dy
            ok = (x >= 0) & (x < W) & (y >= 0) & (y < H)
            img[y[ok], x[ok]] = col[ok]
    return img


def look(azimuth, elevation):
    a, e = np.radians(azimuth), np.radians(elevation)
    f = np.array([np.cos(e) * np.sin(a), np.cos(e) * np.cos(a), -np.sin(e)])
    right = np.array([np.cos(a), -np.sin(a), 0.0])
    return np.stack([right, np.cross(f, right), f])


def render():
    from PIL import Image

    for tag in TAGS:
        if not (OUT / f"run_{tag}.npz").exists():
            continue
        run = load_run(tag)
        R0, origin, _ = world_frame(run)
        names = [str(n) for n in run["names"]]
        low = [i for i, n in enumerate(names) if n.startswith("f_")]
        sets = {"low": low}
        if tag.endswith("both"):
            sets["all"] = list(range(len(names)))
        else:
            for a, b in COLMAP_DROPPED:
                sets[f"strip{a}"] = [i for i in low if a <= stamp(names[i]) <= b]
        lowP, _ = cloud(run, low, origin, R0, 4)
        lo, hi = np.percentile(lowP, [2, 98], axis=0)
        mid, ext = (lo + hi) / 2, (hi - lo) * 1.1
        mid[2] = 0
        span = float(max(ext[0], ext[1]))
        for name, sel in sets.items():
            P, C = cloud(run, sel, origin, R0, 2)
            keep = (P[:, 2] > -0.15 * span) & (P[:, 2] < 0.3 * span)
            P, C = P[keep], C[keep]
            top = splat(
                P,
                C,
                look(0, 89.9),
                mid,
                (ext[0], ext[1]),
                (1600, int(np.clip(1600 * ext[1] / ext[0], 500, 1800))),
            )
            Image.fromarray(top).save(OUT / f"render_{tag}_{name}_top.jpg", quality=88)
            if name in ("low", "all"):
                for k, (az, el) in enumerate([(20, 35), (200, 35), (110, 8)]):
                    img = splat(
                        P,
                        C,
                        look(az, el),
                        mid,
                        (span * 1.05, span * (0.7 if el > 20 else 0.4)),
                        (1600, 1067 if el > 20 else 610),
                    )
                    Image.fromarray(img).save(
                        OUT / f"render_{tag}_{name}_view{k + 1}.jpg", quality=88
                    )
        # Close-up of the ground actually flown over: the wide view is mostly far background.
        cams = (run["c2w"][low, :3, 3] - origin) @ R0.T
        h_med = float(np.median(cams[:, 2]))
        P, C = cloud(run, sets["all" if tag.endswith("both") else "low"], origin, R0, 1)
        clo, chi = cams[:, :2].min(0) - h_med, cams[:, :2].max(0) + h_med
        inside = ((P[:, :2] > clo) & (P[:, :2] < chi)).all(1) & (np.abs(P[:, 2]) < 0.8 * h_med)
        P, C = P[inside], C[inside]
        cmid, cext = np.r_[(clo + chi) / 2, 0.0], chi - clo
        height = int(np.clip(2400 * cext[1] / cext[0], 600, 2400))
        img = splat(P, C, look(0, 89.9), cmid, tuple(cext), (2400, height))
        Image.fromarray(img).save(OUT / f"render_{tag}_site_top.jpg", quality=88)
        s_ = float(max(cext))
        img = splat(P, C, look(20, 40), cmid, (s_, s_ * 0.6), (2400, 1440))
        Image.fromarray(img).save(OUT / f"render_{tag}_site_oblique.jpg", quality=88)
        print("rendered", tag, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "stage", choices=["infer", "infer-lingbot", "export-colmap", "match", "evaluate", "render"]
    )
    ap.add_argument("--run", choices=["tot", "both"], default="tot")
    ap.add_argument("--minibatch", type=int, default=1)
    ap.add_argument("--amp", default="fp16", help="T4 has no bfloat16")
    ap.add_argument(
        "--window",
        type=int,
        default=48,
        help="LingBot KV-cache window; its default of 64 ran out of memory on the shared T4",
    )
    args = ap.parse_args()
    if args.stage == "infer":
        infer(args.run, args.minibatch, args.amp)
    elif args.stage == "infer-lingbot":
        infer_lingbot(args.run, args.window)
    else:
        {"export-colmap": export_colmap, "match": match, "evaluate": evaluate, "render": render}[
            args.stage
        ]()
