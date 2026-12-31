"""Inventory of reed pits ("pozas de totora") from oblique aerial video frames.

Two stages, run on a Colab GPU runtime:

    python pozas_inventory.py segment --data DIR --raw DIR          # GPU
    python pozas_inventory.py analyze --data DIR --raw DIR --out DIR  # CPU

DIR for --data holds meta_pozas.json and frames/*.jpg.

Segmentation: SAM 2.1 hiera-large (facebook/sam2.1-hiera-large, Apache-2.0)
through the transformers mask-generation pipeline (Apache-2.0).
"""

import argparse
import csv
import json
import math
from pathlib import Path

import cv2
import numpy as np

# Assumption: the 16:9 video keeps the full width of the 4:3 sensor area, whose
# diagonal FOV is 83 deg, with no further digital crop and no lens distortion.
DIAG_43_DEG = 83.0
TAN_HALF_H = math.tan(math.radians(DIAG_43_DEG / 2)) * 4 / 5
TAN_HALF_V = TAN_HALF_H * 9 / 16

# Geometric filters (ground units come from the flat-ground projection).
MIN_AREA_M2 = 20.0
MAX_AREA_M2 = 450.0
MIN_RECTANGULARITY = 0.70  # ground area / ground min-area rectangle
MIN_SOLIDITY = 0.85
MAX_ASPECT = 4.0
MIN_MAIN_COMPONENT = 0.90
BORDER_PX = 3
OVERLAP_DUP = 0.50  # intersection / smaller mask

# Appearance thresholds (OpenCV 8-bit HSV; texture = mean Sobel magnitude of
# gray; exg = (2G-R-B)/(R+G+B)). Chosen by inspecting these frames only.
SAND_MIN_V = 135
SAND_MAX_S = 45
SAND_MAX_TEXTURE = 45.0
MIN_RING_CONTRAST = 12.0  # Lab distance between pit and the band around it
WEAK_RING_CONTRAST = 16.0  # weak boundary is accepted only if
WEAK_MIN_TEXTURE = 80.0  # the region is clearly textured
WATER_MAX_V = 35  # narrow margin: water 22-33, shaded reed pits from 37
GRASS_STRONG_EXG = 0.20
GRASS_SMOOTH_EXG = 0.05  # with texture below TOTORA_MIN_TEXTURE
TOTORA_MIN_TEXTURE = 50.0
DARK_V = 60  # only for the reported dark_frac feature

CLASSES = ["totora", "agua", "vacia/pasto", "dudosa"]
COLORS = {  # BGR
    "totora": (0, 140, 255),
    "agua": (255, 80, 0),
    "vacia/pasto": (0, 255, 0),
    "dudosa": (255, 0, 255),
}


def segment(args):
    import torch
    from PIL import Image
    from transformers import pipeline

    gen = pipeline(
        "mask-generation",
        model="facebook/sam2.1-hiera-large",
        device=0,
        dtype=torch.float32,
    )
    args.raw.mkdir(parents=True, exist_ok=True)
    for path in sorted((args.data / "frames").glob("*.jpg")):
        out = gen(
            Image.open(path).convert("RGB"),
            points_per_batch=64,
            points_per_crop=32,
            crops_n_layers=1,
            # factors other than 1 crash in transformers 5.24.1
            crop_n_points_downscale_factor=1,
            pred_iou_thresh=0.7,
            stability_score_thresh=0.85,
        )
        masks = np.stack([np.asarray(m, dtype=bool) for m in out["masks"]])
        np.savez_compressed(
            args.raw / f"{path.stem}.npz",
            masks=np.packbits(masks, axis=None),
            shape=masks.shape,
            scores=np.array([float(s) for s in out["scores"]]),
        )
        print(path.name, len(masks), flush=True)


def to_ground(points, width, height, alt_m, pitch_deg):
    """Project pixel (u, v) points to flat ground: (right, forward) metres."""
    focal = (width / 2) / TAN_HALF_H
    theta = math.radians(-pitch_deg)
    u = (points[:, 0] - width / 2) / focal
    v = (points[:, 1] - height / 2) / focal
    down = math.sin(theta) + v * math.cos(theta)
    forward = math.cos(theta) - v * math.sin(theta)
    t = alt_m / down
    return np.stack([t * u, t * forward], axis=1)


def shoelace(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def candidates(image, masks, scores, meta):
    h, w = image.shape[:2]
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    texture = cv2.magnitude(
        cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    )
    bgr = image.astype(np.float32)
    total = bgr.sum(axis=2) + 1e-6
    exg = (2 * bgr[..., 1] - bgr[..., 0] - bgr[..., 2]) / total
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    ring_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))

    found = []
    for mask, score in zip(masks, scores):
        m = mask.astype(np.uint8)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(m)
        if n < 2:
            continue
        main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        if stats[main, cv2.CC_STAT_AREA] < MIN_MAIN_COMPONENT * m.sum():
            continue
        m = (labels == main).astype(np.uint8)
        contour = max(
            cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0],
            key=cv2.contourArea,
        )
        if len(contour) < 3:
            continue
        ground = to_ground(
            contour[:, 0, :].astype(np.float64),
            w,
            h,
            meta["height_m"],
            meta["gimbal_pitch_deg"],
        )
        area = shoelace(ground)
        if not MIN_AREA_M2 <= area <= MAX_AREA_M2:
            continue
        (_, _), (a, b), _ = cv2.minAreaRect(ground.astype(np.float32))
        if min(a, b) <= 0:
            continue
        rect = area / (a * b)
        aspect = max(a, b) / min(a, b)
        solidity = cv2.contourArea(contour) / cv2.contourArea(cv2.convexHull(contour))
        if rect < MIN_RECTANGULARITY or solidity < MIN_SOLIDITY or aspect > MAX_ASPECT:
            continue

        inner = cv2.erode(m, kernel).astype(bool)
        if inner.sum() < 50:
            inner = m.astype(bool)
        ring = (cv2.dilate(m, ring_kernel) - cv2.dilate(m, kernel)).astype(bool)
        x, y, bw, bh = cv2.boundingRect(contour)
        feat = {
            "v_med": float(np.median(hsv[..., 2][inner])),
            "s_med": float(np.median(hsv[..., 1][inner])),
            "h_med": float(np.median(hsv[..., 0][inner])),
            "exg_med": float(np.median(exg[inner])),
            "texture": float(texture[inner].mean()),
            "dark_frac": float((hsv[..., 2][inner] < DARK_V).mean()),
            "ring_contrast": float(
                np.linalg.norm(
                    np.median(lab[inner], axis=0) - np.median(lab[ring], axis=0)
                )
            )
            if ring.any()
            else 0.0,
        }
        sand = (
            feat["v_med"] > SAND_MIN_V
            and feat["s_med"] < SAND_MAX_S
            and feat["texture"] < SAND_MAX_TEXTURE
        )
        weak = (
            feat["ring_contrast"] < WEAK_RING_CONTRAST
            and feat["texture"] < WEAK_MIN_TEXTURE
        )
        if sand or weak or feat["ring_contrast"] < MIN_RING_CONTRAST:
            continue
        moments = cv2.moments(m, binaryImage=True)
        found.append(
            {
                "mask": m.astype(bool),
                "contour": contour,
                "area_px": int(m.sum()),
                "area_m2": float(area),
                "centroid_x": moments["m10"] / moments["m00"],
                "centroid_y": moments["m01"] / moments["m00"],
                "truncated": bool(
                    x <= BORDER_PX
                    or y <= BORDER_PX
                    or x + bw >= w - BORDER_PX
                    or y + bh >= h - BORDER_PX
                ),
                "rectangularity": float(rect),
                "aspect": float(aspect),
                "solidity": float(solidity),
                "sam_score": float(score),
                **feat,
            }
        )
    return found


def merge(found):
    """Greedy duplicate removal, best-shaped and most contrasted masks first."""

    def quality(c):
        return (
            c["sam_score"]
            * c["rectangularity"] ** 2
            * min(c["ring_contrast"], 50.0) ** 0.5
        )

    kept = []
    for cand in sorted(found, key=quality, reverse=True):
        if all(
            (cand["mask"] & other["mask"]).sum()
            <= OVERLAP_DUP * min(cand["area_px"], other["area_px"])
            for other in kept
        ):
            kept.append(cand)
    kept.sort(key=lambda c: (round(c["centroid_y"] / 120), c["centroid_x"]))
    for i, c in enumerate(kept, 1):
        c["id"] = i
    return kept


def classify(c):
    smooth = c["texture"] < TOTORA_MIN_TEXTURE
    if c["v_med"] < WATER_MAX_V:
        return "agua"
    if c["exg_med"] >= GRASS_STRONG_EXG or (smooth and c["exg_med"] >= GRASS_SMOOTH_EXG):
        return "vacia/pasto"
    if not smooth:
        return "totora"
    return "dudosa"


def overlay(image, pits, title):
    out = image.copy()
    for c in pits:
        color = COLORS[c["class"]]
        cv2.drawContours(out, [c["contour"]], -1, color, 2)
        label = f"{c['id']}{'*' if c['truncated'] else ''}"
        org = (int(c["centroid_x"]) - 9, int(c["centroid_y"]) + 6)
        for col, thick in (((0, 0, 0), 4), ((255, 255, 255), 2)):
            cv2.putText(out, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, thick)
    legend = np.zeros((60, out.shape[1], 3), np.uint8)
    cv2.putText(legend, title, (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255,) * 3, 1)
    x = 10
    for name in CLASSES:
        text = f"{name}: {sum(c['class'] == name for c in pits)}"
        cv2.rectangle(legend, (x, 36), (x + 18, 52), COLORS[name], -1)
        cv2.putText(legend, text, (x + 26, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255,) * 3, 1)
        x += 210
    cv2.putText(legend, "* = cortada por el borde", (x, 50),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255,) * 3, 1)
    return np.vstack([out, legend])


def cross_match(img_a, pits_a, img_b, pits_b):
    """Match pits of two frames through a SIFT ground-plane homography."""
    sift = cv2.SIFT_create(6000)
    ka, da = sift.detectAndCompute(cv2.cvtColor(img_a, cv2.COLOR_BGR2GRAY), None)
    kb, db = sift.detectAndCompute(cv2.cvtColor(img_b, cv2.COLOR_BGR2GRAY), None)
    good = [
        m
        for m, n in cv2.BFMatcher().knnMatch(da, db, k=2)
        if m.distance < 0.75 * n.distance
    ]
    if len(good) < 10:
        return {"inliers": 0, "pairs": []}
    src = np.float32([ka[m.queryIdx].pt for m in good])
    dst = np.float32([kb[m.trainIdx].pt for m in good])
    hom, inl = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
    pairs = []
    for a in pits_a:
        warped = cv2.warpPerspective(
            a["mask"].astype(np.uint8), hom, img_b.shape[1::-1], flags=cv2.INTER_NEAREST
        ).astype(bool)
        best, iou = None, 0.0
        for b in pits_b:
            value = (warped & b["mask"]).sum() / max((warped | b["mask"]).sum(), 1)
            if value > iou:
                best, iou = b, value
        if best is not None and iou >= 0.5:
            pairs.append(
                {
                    "id_a": a["id"],
                    "id_b": best["id"],
                    "iou": round(float(iou), 2),
                    "area_a_m2": round(a["area_m2"], 1),
                    "area_b_m2": round(best["area_m2"], 1),
                    "class_a": a["class"],
                    "class_b": best["class"],
                    "truncated": a["truncated"] or best["truncated"],
                }
            )
    return {"inliers": int(inl.sum()), "pairs": pairs}


def analyze(args):
    args.out.mkdir(parents=True, exist_ok=True)
    metas = json.loads((args.data / "meta_pozas.json").read_text())
    frames = {}
    for meta in metas:
        stem = Path(meta["file"]).stem
        image = cv2.imread(str(args.data / "frames" / meta["file"]))
        raw = np.load(args.raw / f"{stem}.npz")
        shape = tuple(raw["shape"])
        masks = np.unpackbits(raw["masks"], count=int(np.prod(shape))).reshape(shape)
        pits = merge(candidates(image, masks.astype(bool), raw["scores"], meta))
        for c in pits:
            c["class"] = classify(c)
        frames[stem] = {
            "meta": meta,
            "image": image,
            "pits": pits,
            "raw_masks": int(shape[0]),
            "altitude": "65m" if meta["height_m"] < 80 else "92m",
        }

    def counts(pits):
        return {name: sum(c["class"] == name for c in pits) for name in CLASSES}

    # Reference per altitude: most whole pits, then the least oblique view.
    refs = {
        alt: max(
            (s for s, f in frames.items() if f["altitude"] == alt),
            key=lambda s: (
                sum(not c["truncated"] for c in frames[s]["pits"]),
                -frames[s]["meta"]["gimbal_pitch_deg"],
            ),
        )
        for alt in ("65m", "92m")
    }

    fields = [
        "id", "class", "area_px", "area_m2", "centroid_x", "centroid_y",
        "truncated", "v_med", "s_med", "h_med", "exg_med", "texture",
        "dark_frac", "ring_contrast", "rectangularity", "aspect", "solidity",
        "sam_score",
    ]
    for stem, f in frames.items():
        meta = f["meta"]
        title = (
            f"{stem}  h={meta['height_m']} m  pitch={meta['gimbal_pitch_deg']}  "
            f"pozas={len(f['pits'])}" + ("  [REFERENCIA]" if stem in refs.values() else "")
        )
        cv2.imwrite(str(args.out / f"overlay_{stem}.jpg"), overlay(f["image"], f["pits"], title))
        with open(args.out / f"{stem}.csv", "w", newline="") as fh:
            writer = csv.DictWriter(fh, fields, extrasaction="ignore")
            writer.writeheader()
            for c in f["pits"]:
                writer.writerow(
                    {k: round(c[k], 3) if isinstance(c[k], float) else c[k] for k in fields}
                )

    summary = {
        "model": "facebook/sam2.1-hiera-large (Apache-2.0)",
        "fov_assumption_deg": {
            "horizontal": round(2 * math.degrees(math.atan(TAN_HALF_H)), 1),
            "vertical": round(2 * math.degrees(math.atan(TAN_HALF_V)), 1),
        },
        "area_note": "flat ground, height above take-off; counts are per frame, never add them",
        "references": {
            alt: {
                "frame": s,
                "pits": len(frames[s]["pits"]),
                "truncated": sum(c["truncated"] for c in frames[s]["pits"]),
                "by_class": counts(frames[s]["pits"]),
                "area_m2_by_class": {
                    name: round(
                        sum(c["area_m2"] for c in frames[s]["pits"] if c["class"] == name)
                    )
                    for name in CLASSES
                },
            }
            for alt, s in refs.items()
        },
        "frames": {
            s: {"raw_masks": f["raw_masks"], "pits": len(f["pits"]), **counts(f["pits"])}
            for s, f in frames.items()
        },
        "cross_altitude_match": cross_match(
            frames[refs["65m"]]["image"], frames[refs["65m"]]["pits"],
            frames[refs["92m"]]["image"], frames[refs["92m"]]["pits"],
        ),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["segment", "analyze"])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.stage == "segment":
        segment(args)
    else:
        if args.out is None:
            parser.error("analyze needs --out")
        analyze(args)


if __name__ == "__main__":
    main()
