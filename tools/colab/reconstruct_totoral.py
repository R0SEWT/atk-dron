"""COLMAP poses + Gaussian Splatting (gsplat) for the totoral frames, on a Colab T4.

Run from the laptop against an existing session (never creates or stops one):

    echo '!mkdir -p /content/atk/totoral' | colab exec -s ID
    colab upload -s ID data/pruebas/totoral-3d/frames.tar content/atk/totoral/frames.tar
    colab upload -s ID tools/colab/reconstruct_totoral.py content/atk/totoral/reconstruct.py
    echo '!pip install -q gsplat==1.5.3 pycolmap==4.2.1' | colab exec -s ID --timeout 0
    echo '!uv venv -q /content/sfmenv && uv pip install -q --python /content/sfmenv/bin/python \\
        pycolmap-cuda12==4.2.1 pillow numpy' | colab exec -s ID --timeout 0
    echo '!cd /content/atk/totoral && tar xf frames.tar && /content/sfmenv/bin/python reconstruct.py sfm' \\
        | colab exec -s ID --timeout 0
    echo '!cd /content/atk/totoral && python reconstruct.py train --iters 7000' \\
        | colab exec -s ID --timeout 0
    colab download -s ID content/atk/totoral/out_7000.tar out.tar

pycolmap-cuda12 must stay out of the system Python: installed there it downgrades torch and
overwrites its NCCL library. SfM takes ~25 min on a T4 runtime (2 CPU cores), mostly matching
and mapping.

The first gsplat call compiles its CUDA extension (~14 min). Training took 12 min at 7k
iterations and 52 min at 15k; 15k scored slightly worse on held-out frames and made a 1.9 GB
.ply, so stay at 7k unless something else changes.

Licences: COLMAP/pycolmap BSD-3-Clause, gsplat Apache-2.0. The SIFT used by COLMAP's
GPU path is SiftGPU, which has its own non-commercial/research licence.
"""

import argparse
import json
import math
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import numpy as np

ROOT = Path("/content/atk/totoral")
FRAMES = ROOT / "frames"
SFM = ROOT / "sfm"
UNDIST = ROOT / "undistorted"


def run_sfm():
    import pycolmap

    shutil.rmtree(SFM, ignore_errors=True)
    shutil.rmtree(UNDIST, ignore_errors=True)
    (SFM / "sparse").mkdir(parents=True)
    db = SFM / "db.db"
    times = {}

    t = time.time()
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = "SIMPLE_RADIAL"
    pycolmap.extract_features(
        db, FRAMES, camera_mode=pycolmap.CameraMode.SINGLE, reader_options=reader
    )
    times["extract_s"] = time.time() - t
    print("extract", times, flush=True)

    t = time.time()
    pycolmap.match_exhaustive(db)
    times["match_s"] = time.time() - t
    print("match", times, flush=True)

    t = time.time()
    models = pycolmap.incremental_mapping(db, FRAMES, SFM / "sparse")
    times["mapping_s"] = time.time() - t

    summary = []
    for key, rec in models.items():
        summary.append(
            {
                "model": int(key),
                "registered": rec.num_reg_images(),
                "points3D": rec.num_points3D(),
                "mean_reproj_error_px": rec.compute_mean_reprojection_error(),
                "mean_track_length": rec.compute_mean_track_length(),
                "names": sorted(i.name for i in rec.images.values() if i.has_pose),
            }
        )
    summary.sort(key=lambda m: -m["registered"])
    stats = {"total_images": len(list(FRAMES.glob("*.jpg"))), "times": times, "models": summary}
    (SFM / "sfm.json").write_text(json.dumps(stats, indent=1))
    for m in summary:
        print({k: v for k, v in m.items() if k != "names"}, m["names"][0], m["names"][-1])

    best = SFM / "sparse" / str(summary[0]["model"])
    print("camera:", list(pycolmap.Reconstruction(best).cameras.values())[0].params)  # noqa: RUF015
    pycolmap.undistort_images(UNDIST, best, FRAMES)
    print("times", times)


def load_scene(width):
    """Registered images (undistorted, resized), intrinsics and poses in a z-up frame."""
    import pycolmap
    from PIL import Image

    rec = pycolmap.Reconstruction(UNDIST / "sparse")
    images = sorted((i for i in rec.images.values() if i.has_pose), key=lambda i: i.name)

    pts = np.array([p.xyz for p in rec.points3D.values()])
    rgb = np.array([p.color for p in rec.points3D.values()], dtype=np.float32) / 255.0
    err = np.array([p.error for p in rec.points3D.values()])
    length = np.array([p.track.length() for p in rec.points3D.values()])
    keep = (err < 2.0) & (length >= 3)
    pts, rgb = pts[keep], rgb[keep]

    w2c = []
    for im in images:
        m = np.eye(4)
        m[:3] = im.cam_from_world().matrix()
        w2c.append(m)
    c2w = np.linalg.inv(np.array(w2c))

    # Ground plane = the two main directions of the point cloud; +z points to the cameras.
    centre = np.median(pts, axis=0)
    d = pts - centre
    near = np.linalg.norm(d, axis=1) < np.percentile(np.linalg.norm(d, axis=1), 90)
    _, _, vt = np.linalg.svd(d[near], full_matrices=False)
    normal = vt[2]
    if np.dot(c2w[:, :3, 3].mean(0) - centre, normal) < 0:
        normal = -normal
    x = vt[0]
    y = np.cross(normal, x)
    rot = np.stack([x, y, normal])
    cams = (c2w[:, :3, 3] - centre) @ rot.T
    scale = 1.0 / np.percentile(np.linalg.norm(cams - cams.mean(0), axis=1), 90)
    pts = (pts - centre) @ rot.T * scale
    c2w[:, :3, :3] = rot @ c2w[:, :3, :3]
    c2w[:, :3, 3] = cams * scale

    names, pixels, ks = [], [], []
    for im in images:
        cam = rec.cameras[im.camera_id]
        img = Image.open(UNDIST / "images" / im.name).convert("RGB")
        w = width
        h = round(img.height * w / img.width)
        k = cam.calibration_matrix().copy()
        k[0] *= w / img.width
        k[1] *= h / img.height
        # All images share one camera; crop-free resize keeps a single size.
        pixels.append(np.asarray(img.resize((w, h), Image.LANCZOS)))
        ks.append(k)
        names.append(im.name)
    return names, np.stack(pixels), np.stack(ks), c2w, pts, rgb


def make_ssim(device):
    import torch
    import torch.nn.functional as F

    g = torch.exp(-((torch.arange(11.0) - 5) ** 2) / (2 * 1.5**2))
    g = (g / g.sum()).to(device)
    win = (g[:, None] * g[None, :]).expand(3, 1, 11, 11)

    def ssim(a, b):  # 1x3xHxW in [0, 1]
        def blur(t):
            return F.conv2d(t, win, groups=3)

        mu_a, mu_b = blur(a), blur(b)
        va = blur(a * a) - mu_a**2
        vb = blur(b * b) - mu_b**2
        cov = blur(a * b) - mu_a * mu_b
        c1, c2 = 0.01**2, 0.03**2
        s = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / (
            (mu_a**2 + mu_b**2 + c1) * (va + vb + c2)
        )
        return s.mean()

    return ssim


def train(iters, width):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import torch
    from gsplat import DefaultStrategy, rasterization
    from PIL import Image, ImageDraw
    from scipy.spatial import cKDTree
    from scipy.spatial.transform import Rotation, Slerp

    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    dev = "cuda"
    out = ROOT / f"out_{iters}"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()

    names, pixels, ks, c2w, pts, rgb = load_scene(width)
    h, w = pixels.shape[1:3]
    n = len(names)
    test_ids = list(range(0, n, 8))
    train_ids = [i for i in range(n) if i % 8]
    viewmats = torch.tensor(np.linalg.inv(c2w), dtype=torch.float32, device=dev)
    kt = torch.tensor(ks, dtype=torch.float32, device=dev)
    scene_scale = 1.1 * float(
        np.linalg.norm(c2w[:, :3, 3] - c2w[:, :3, 3].mean(0), axis=1).max()
    )
    print(f"{n} images {w}x{h}, {len(pts)} init points, scene scale {scene_scale:.2f}")

    dist = cKDTree(pts).query(pts, k=4)[0][:, 1:]
    scales = np.log(np.clip(np.sqrt((dist**2).mean(1)), 1e-6, 0.5))
    m = len(pts)

    def param(a):
        return torch.nn.Parameter(torch.tensor(a, dtype=torch.float32, device=dev))

    splats = torch.nn.ParameterDict(
        {
            "means": param(pts),
            "scales": param(np.repeat(scales[:, None], 3, 1)),
            "quats": param(rng.random((m, 4))),
            "opacities": param(np.full(m, math.log(0.1 / 0.9))),
            "sh0": param((rgb[:, None] - 0.5) / 0.28209479177387814),
            "shN": param(np.zeros((m, 15, 3))),
        }
    )
    lrs = {
        "means": 1.6e-4 * scene_scale,
        "scales": 5e-3,
        "quats": 1e-3,
        "opacities": 5e-2,
        "sh0": 2.5e-3,
        "shN": 2.5e-3 / 20,
    }
    opts = {k: torch.optim.Adam([splats[k]], lr=v, eps=1e-15) for k, v in lrs.items()}
    decay = torch.optim.lr_scheduler.ExponentialLR(opts["means"], 0.01 ** (1.0 / iters))
    strategy = DefaultStrategy(refine_stop_iter=min(15000, int(iters * 0.7)))
    strategy.check_sanity(splats, opts)
    state = strategy.initialize_state(scene_scale=scene_scale)
    ssim = make_ssim(dev)

    def render(viewmat, k, rw, rh, degree=3):
        img, _, info = rasterization(
            means=splats["means"],
            quats=splats["quats"],
            scales=torch.exp(splats["scales"]),
            opacities=torch.sigmoid(splats["opacities"]),
            colors=torch.cat([splats["sh0"], splats["shN"]], 1),
            viewmats=viewmat[None],
            Ks=k[None],
            width=rw,
            height=rh,
            sh_degree=degree,
            packed=False,
        )
        return img, info

    t0 = time.time()
    order = []
    for step in range(iters):
        if not order:
            order = list(rng.permutation(train_ids))
        i = order.pop()
        gt = torch.from_numpy(pixels[i].copy()).to(dev).float()[None] / 255.0
        img, info = render(viewmats[i], kt[i], w, h, min(step // 1000, 3))
        strategy.step_pre_backward(splats, opts, state, step, info)
        l1 = (img - gt).abs().mean()
        s = ssim(img.permute(0, 3, 1, 2), gt.permute(0, 3, 1, 2))
        loss = 0.8 * l1 + 0.2 * (1 - s)
        loss.backward()
        for o in opts.values():
            o.step()
            o.zero_grad(set_to_none=True)
        decay.step()
        strategy.step_post_backward(splats, opts, state, step, info, packed=False)
        if step % 500 == 0 or step == iters - 1:
            print(
                f"step {step} loss {loss.item():.4f} gaussians {len(splats['means'])} "
                f"{time.time() - t0:.0f}s",
                flush=True,
            )
    train_s = time.time() - t0

    def to_u8(t):
        return (t[0].clamp(0, 1) * 255).byte().cpu().numpy()

    per_image = []
    renders = {}
    with torch.no_grad():
        for i in test_ids:
            gt = torch.from_numpy(pixels[i].copy()).to(dev).float()[None] / 255.0
            img = render(viewmats[i], kt[i], w, h)[0].clamp(0, 1)
            psnr = -10 * math.log10(((img - gt) ** 2).mean().item())
            s = ssim(img.permute(0, 3, 1, 2), gt.permute(0, 3, 1, 2)).item()
            per_image.append({"name": names[i], "psnr": psnr, "ssim": s})
            renders[names[i]] = (i, to_u8(img))

    # Comparisons: worst, median, best and three spread along the flight.
    ranked = sorted(per_image, key=lambda r: r["psnr"])
    picks = {"worst": ranked[0], "median": ranked[len(ranked) // 2], "best": ranked[-1]}
    for j, frac in enumerate((0.2, 0.5, 0.8)):
        picks[f"flight{j + 1}"] = per_image[int(frac * (len(per_image) - 1))]
    for tag, r in picks.items():
        i, img = renders[r["name"]]
        pair = Image.fromarray(np.concatenate([pixels[i], np.full((h, 8, 3), 255, np.uint8), img], 1))
        pair = pair.resize((1600, round(pair.height * 1600 / pair.width)), Image.LANCZOS)
        ImageDraw.Draw(pair).text(
            (8, 8), f"{r['name']}  GT | render  PSNR {r['psnr']:.2f}", fill=(255, 255, 0)
        )
        pair.save(out / f"cmp_{tag}.jpg", quality=90)

    cam_xyz = c2w[:, :3, 3]
    lo, hi = np.percentile(pts[:, :2], [2, 98], axis=0)

    # Point cloud seen from above, with the camera track.
    plt.figure(figsize=(12, 12 * max((hi[1] - lo[1]) / (hi[0] - lo[0]), 0.35)))
    srt = np.argsort(pts[:, 2])
    plt.scatter(pts[srt, 0], pts[srt, 1], c=rgb[srt], s=0.4)
    plt.scatter(cam_xyz[:, 0], cam_xyz[:, 1], c=np.arange(n), cmap="autumn", s=10)
    pad = 0.05 * (hi - lo)
    plt.xlim(lo[0] - pad[0], hi[0] + pad[0])
    plt.ylim(lo[1] - pad[1], hi[1] + pad[1])
    plt.gca().set_aspect("equal")
    plt.title("SfM points from above (dots: cameras, red to yellow in capture order)")
    plt.tight_layout()
    plt.savefig(out / "topdown_points.png", dpi=130)
    plt.close()

    # Near-orthographic top-down render of the splats (long focal length, far camera).
    mid = (lo + hi) / 2
    ext = (hi - lo) * 1.05
    tw = 1600
    th = int(np.clip(tw * ext[1] / ext[0], 400, 1600))
    height = 20 * float(ext.max())
    focal = min(tw / ext[0], th / ext[1]) * height
    top = np.eye(4)
    top[:3, :3] = np.diag([1.0, -1.0, -1.0])
    top[:3, 3] = [mid[0], mid[1], height]
    k_top = torch.tensor(
        [[focal, 0, tw / 2], [0, focal, th / 2], [0, 0, 1]], dtype=torch.float32, device=dev
    )
    with torch.no_grad():
        img, _, _ = rasterization(
            splats["means"],
            splats["quats"],
            torch.exp(splats["scales"]),
            torch.sigmoid(splats["opacities"]),
            torch.cat([splats["sh0"], splats["shN"]], 1),
            torch.tensor(np.linalg.inv(top), dtype=torch.float32, device=dev)[None],
            k_top[None],
            tw,
            th,
            sh_degree=3,
            near_plane=height * 0.5,
            far_plane=height * 2,
        )
    Image.fromarray(to_u8(img)).save(out / "topdown_render.jpg", quality=92)

    # Fly-through along the longest run of registered frames without a time gap over 5 s,
    # with the path smoothed and lifted slightly so it is not only a replay of the inputs.
    stamps = np.array([int(Path(x).stem.split("_")[1]) / 10 for x in names])
    runs = np.split(np.arange(n), np.where(np.diff(stamps) > 5)[0] + 1)
    seg = max(runs, key=len)
    if len(seg) >= 8:
        pos = cam_xyz[seg]
        quat = Rotation.from_matrix(c2w[seg, :3, :3]).as_quat()
        for a in range(1, len(quat)):
            if np.dot(quat[a], quat[a - 1]) < 0:
                quat[a] = -quat[a]
        kern = min(7, len(seg) // 2 * 2 - 1)

        def smooth(a):
            p = np.pad(a, ((kern // 2, kern // 2), (0, 0)), mode="edge")
            return np.stack([np.convolve(c, np.ones(kern) / kern, "valid") for c in p.T], 1)

        pos, quat = smooth(pos), smooth(quat)
        slerp = Slerp(np.arange(len(seg)), Rotation.from_quat(quat))
        fw, fh = 1280, 720
        k_fly = kt[0].clone()
        k_fly[0] *= fw / w
        k_fly[1] *= fh / h
        fdir = out / "fly"
        fdir.mkdir()
        with torch.no_grad():
            for f, s in enumerate(np.linspace(0, len(seg) - 1, 360)):
                pose = np.eye(4)
                pose[:3, :3] = slerp(s).as_matrix()
                pose[:3, 3] = [np.interp(s, np.arange(len(seg)), pos[:, a]) for a in range(3)]
                pose[2, 3] += 0.05
                v = torch.tensor(np.linalg.inv(pose), dtype=torch.float32, device=dev)
                Image.fromarray(to_u8(render(v, k_fly, fw, fh)[0])).save(fdir / f"{f:04d}.jpg")
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-framerate", "30", "-i", str(fdir / "%04d.jpg"),
             "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p", str(out / "flythrough.mp4")],
            check=True,
        )
        shutil.rmtree(fdir)

    # Standard 3DGS .ply layout.
    with torch.no_grad():
        cols = [
            splats["means"],
            torch.zeros_like(splats["means"]),
            splats["sh0"].reshape(len(splats["means"]), -1),
            splats["shN"].transpose(1, 2).reshape(len(splats["means"]), -1),
            splats["opacities"][:, None],
            splats["scales"],
            splats["quats"],
        ]
        data = torch.cat(cols, 1).cpu().numpy().astype("<f4")
    props = ["x", "y", "z", "nx", "ny", "nz", "f_dc_0", "f_dc_1", "f_dc_2"]
    props += [f"f_rest_{i}" for i in range(45)] + ["opacity"]
    props += [f"scale_{i}" for i in range(3)] + [f"rot_{i}" for i in range(4)]
    ply = ROOT / f"splat_{iters}.ply"
    with open(ply, "wb") as fh_:
        head = "ply\nformat binary_little_endian 1.0\n" + f"element vertex {len(data)}\n"
        head += "".join(f"property float {p}\n" for p in props) + "end_header\n"
        fh_.write(head.encode())
        fh_.write(data.tobytes())

    sfm = json.loads((SFM / "sfm.json").read_text())
    for model in sfm["models"]:
        model.pop("names")
    metrics = {
        "sfm": sfm,
        "gsplat": {
            "iterations": iters,
            "resolution": [w, h],
            "train_images": len(train_ids),
            "test_images": len(test_ids),
            "init_points": len(pts),
            "gaussians": len(splats["means"]),
            "train_s": train_s,
            "psnr_mean": float(np.mean([r["psnr"] for r in per_image])),
            "psnr_median": float(np.median([r["psnr"] for r in per_image])),
            "ssim_mean": float(np.mean([r["ssim"] for r in per_image])),
            "peak_vram_gb": torch.cuda.max_memory_allocated() / 1e9,
            "ply_mb": ply.stat().st_size / 1e6,
            "per_image": per_image,
        },
    }
    (out / "metrics.json").write_text(json.dumps(metrics, indent=1))
    with tarfile.open(ROOT / f"out_{iters}.tar", "w") as tar:
        tar.add(out, arcname=out.name)
    print({k: v for k, v in metrics["gsplat"].items() if k != "per_image"})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["sfm", "train"])
    ap.add_argument("--iters", type=int, default=7000)
    ap.add_argument("--width", type=int, default=1600)
    args = ap.parse_args()
    if args.stage == "sfm":
        run_sfm()
    else:
        train(args.iters, args.width)
