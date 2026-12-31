"""Offline bird detection on a drone video (or image), meant to run on a Colab GPU.

Plain or sliced (SAHI) inference with an Ultralytics YOLO or an RF-DETR model.

    python detect_video.py VIDEO --mode sahi
    python detect_video.py VIDEO --model RFDETRLarge --out /content/atk/out/run1

Writes detections.csv, annotated.mp4 and summary.json into --out.
"""

import argparse
import csv
import json
import subprocess
import time
from pathlib import Path

import cv2
import torch
from sahi import AutoDetectionModel
from sahi.predict import get_prediction, get_sliced_prediction

WEIGHTS = Path("/content/atk/weights")


def load_model(args):
    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    common = {"confidence_threshold": args.conf, "device": device}
    if args.model.startswith("RFDETR"):
        # RF-DETR runs at its own native resolution unless --imgsz is given.
        return AutoDetectionModel.from_pretrained(
            model_type="roboflow", model=args.model, image_size=args.imgsz, **common
        )
    path = WEIGHTS / args.model
    return AutoDetectionModel.from_pretrained(
        model_type="ultralytics",
        model_path=str(path if path.exists() else args.model),
        image_size=args.imgsz or 1280,
        **common,
    )


def detect(frame, model, args):
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    if args.mode == "sahi":
        result = get_sliced_prediction(
            rgb,
            model,
            slice_height=args.slice,
            slice_width=args.slice,
            overlap_height_ratio=args.overlap,
            overlap_width_ratio=args.overlap,
            batch_size=args.batch,
            verbose=0,
        )
    else:
        result = get_prediction(rgb, model)
    keep = None if args.classes == ["all"] else set(args.classes)
    height, width = frame.shape[:2]
    for p in result.object_prediction_list:
        name = p.category.name
        if keep is not None and name not in keep:
            continue
        x1, y1, x2, y2 = p.bbox.to_xyxy()
        box = (max(0, x1), max(0, y1), min(width, x2), min(height, y2))
        yield name, float(p.score.value), box


def open_writer(path, width, height, fps):
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", f"{fps:.6f}",
        "-i", "-",
        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
        str(path),
    ]  # fmt: skip
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video", type=Path)
    ap.add_argument("--out", type=Path, help="default: /content/atk/out/<name>_<model>_<mode>")
    ap.add_argument("--mode", choices=("plain", "sahi"), default="plain")
    ap.add_argument("--model", default="yolo26l.pt", help="*.pt, RFDETRMedium or RFDETRLarge")
    ap.add_argument("--imgsz", type=int, help="default: 1280 for YOLO, native for RF-DETR")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--slice", type=int, default=640, help="SAHI tile side in pixels")
    ap.add_argument("--overlap", type=float, default=0.2)
    ap.add_argument("--batch", type=int, default=8, help="SAHI tiles per forward pass")
    ap.add_argument("--stride", type=int, default=1, help="process one frame out of N")
    ap.add_argument("--max-frames", type=int, default=0, help="stop after N processed frames")
    ap.add_argument("--classes", nargs="+", default=["bird"], help='COCO names, or "all"')
    args = ap.parse_args()

    cap = cv2.VideoCapture(str(args.video))
    ok, frame = cap.read()
    if not ok:
        raise SystemExit(f"cannot read {args.video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    height, width = frame.shape[:2]
    name = f"{args.video.stem}_{Path(args.model).stem}_{args.mode}"
    out = args.out or Path("/content/atk/out") / name
    out.mkdir(parents=True, exist_ok=True)

    model = load_model(args)
    list(detect(frame, model, args))  # warm-up, so it does not count towards the speed

    writer = open_writer(out / "annotated.mp4", width, height, fps / args.stride)
    index = processed = with_birds = total = 0
    confidences = []
    start = time.time()
    with open(out / "detections.csv", "w", newline="") as fh:
        rows = csv.writer(fh)
        rows.writerow(["time_s", "frame", "class", "confidence", "x1", "y1", "x2", "y2"])
        while ok:
            found = list(detect(frame, model, args))
            for cls, conf, box in found:
                x1, y1, x2, y2 = (round(v) for v in box)
                rows.writerow([f"{index / fps:.3f}", index, cls, f"{conf:.3f}", x1, y1, x2, y2])
                confidences.append(conf)
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 255), 2)
                cv2.putText(
                    frame, f"{cls} {conf:.2f}", (x1, max(12, y1 - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1, cv2.LINE_AA,
                )  # fmt: skip
            writer.stdin.write(frame.tobytes())
            processed += 1
            total += len(found)
            with_birds += any(cls == "bird" for cls, _, _ in found)
            if processed % 100 == 0:
                print(
                    f"{processed} frames, {processed / (time.time() - start):.2f} fps", flush=True
                )
            if args.max_frames and processed >= args.max_frames:
                break
            # skip the frames between samples without decoding them into arrays
            for _ in range(args.stride - 1):
                cap.grab()
            index += args.stride
            ok, frame = cap.read()
    elapsed = time.time() - start
    writer.stdin.close()
    if writer.wait():
        raise SystemExit("ffmpeg failed while writing annotated.mp4")

    summary = {
        "video": args.video.name,
        "resolution": f"{width}x{height}",
        "video_fps": round(fps, 3),
        "model": args.model,
        "mode": args.mode,
        "imgsz": args.imgsz or ("native" if args.model.startswith("RFDETR") else 1280),
        "slice": args.slice if args.mode == "sahi" else None,
        "conf": args.conf,
        "stride": args.stride,
        "frames_processed": processed,
        "frames_with_birds": with_birds,
        "detections": total,
        "max_confidence": round(max(confidences), 3) if confidences else None,
        "processing_fps": round(processed / elapsed, 2),
        "seconds": round(elapsed, 1),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    print(f"outputs in {out}")


if __name__ == "__main__":
    main()
