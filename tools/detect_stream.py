"""Run a YOLOX ONNX detector over a video stream or file and log what it sees.

Observation only: it reads frames and writes detections, it never talks to the aircraft.

    uv run --extra vision python tools/detect_stream.py \
        --source rtsp://127.0.0.1:8554/dron --model models/yolox_s.onnx --seconds 300

Outputs go to --out: detections.csv, an annotated MP4 and the latest annotated frame as JPEG.
"""

import argparse
import csv
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

COCO = ["person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic_light", "fire_hydrant", "stop_sign", "parking_meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports_ball", "kite", "baseball_bat", "baseball_glove", "skateboard", "surfboard", "tennis_racket", "bottle", "wine_glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange", "broccoli", "carrot", "hot_dog", "pizza", "donut", "cake", "chair", "couch", "potted_plant", "bed", "dining_table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard", "cell_phone", "microwave", "oven", "toaster", "sink", "refrigerator", "book", "clock", "vase", "scissors", "teddy_bear", "hair_drier", "toothbrush"]


class Detector:
    """YOLOX ONNX model: letterbox in, decoded boxes out (in the pixels of the image given)."""

    def __init__(self, model_path, threads=0):
        opts = ort.SessionOptions()
        if threads:
            opts.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
        inp = self.sess.get_inputs()[0]
        self.name, self.h, self.w = inp.name, int(inp.shape[2]), int(inp.shape[3])
        grids, strides = [], []
        for s in (8, 16, 32):
            gy, gx = np.meshgrid(np.arange(self.h // s), np.arange(self.w // s), indexing="ij")
            grids.append(np.stack((gx, gy), 2).reshape(-1, 2))
            strides.append(np.full((grids[-1].shape[0], 1), s))
        self.grids, self.strides = np.concatenate(grids), np.concatenate(strides)

    def __call__(self, img, conf):
        r = min(self.h / img.shape[0], self.w / img.shape[1])
        nh, nw = int(img.shape[0] * r), int(img.shape[1] * r)
        canvas = np.full((self.h, self.w, 3), 114, np.uint8)
        canvas[:nh, :nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        blob = canvas.transpose(2, 0, 1)[None].astype(np.float32)
        out = self.sess.run(None, {self.name: blob})[0][0]
        xy = (out[:, :2] + self.grids) * self.strides
        wh = np.exp(out[:, 2:4]) * self.strides
        scores = out[:, 4:5] * out[:, 5:]
        cls = scores.argmax(1)
        score = scores[np.arange(len(cls)), cls]
        keep = score >= conf
        boxes = np.concatenate((xy - wh / 2, xy + wh / 2), 1)[keep] / r
        return boxes, score[keep], cls[keep]


def tiles(width, height, n, overlap=0.2):
    """Yield (x0, y0, x1, y1) for an n-column grid of overlapping tiles; n=1 is the full frame."""
    if n <= 1:
        return [(0, 0, width, height)]
    rows = max(1, round(n * height / width))
    tw, th = width / (n - (n - 1) * overlap), height / (rows - (rows - 1) * overlap)
    out = [(0, 0, width, height)]
    for j in range(rows):
        for i in range(n):
            x0, y0 = int(i * tw * (1 - overlap)), int(j * th * (1 - overlap))
            out.append((x0, y0, min(width, int(x0 + tw)), min(height, int(y0 + th))))
    return out


def detect(det, frame, conf, n_tiles, wanted):
    boxes, scores, classes = [], [], []
    for x0, y0, x1, y1 in tiles(frame.shape[1], frame.shape[0], n_tiles):
        b, s, c = det(frame[y0:y1, x0:x1], conf)
        boxes.append(b + [x0, y0, x0, y0])
        scores.append(s)
        classes.append(c)
    boxes, scores, classes = np.concatenate(boxes), np.concatenate(scores), np.concatenate(classes)
    if wanted is not None:
        m = np.isin(classes, wanted)
        boxes, scores, classes = boxes[m], scores[m], classes[m]
    if not len(boxes):
        return boxes, scores, classes
    xywh = np.concatenate((boxes[:, :2], boxes[:, 2:] - boxes[:, :2]), 1)
    offset = classes[:, None] * 10000.0  # class-aware NMS
    xywh_off = np.concatenate((xywh[:, :2] + offset, xywh[:, 2:]), 1)
    idx = cv2.dnn.NMSBoxes(xywh_off.tolist(), scores.tolist(), conf, 0.45)
    idx = np.array(idx).reshape(-1).astype(int)
    return boxes[idx], scores[idx], classes[idx]


class LatestFrame:
    """Reads a capture on a thread and keeps only the newest frame, so inference never lags."""

    def __init__(self, source):
        if str(source).startswith("rtsp"):
            os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
        self.live = "://" in str(source)
        self.cap = cv2.VideoCapture(str(source))
        self.frame, self.n, self.done = None, 0, not self.cap.isOpened()
        self.lock = threading.Lock()
        if self.live and not self.done:
            threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while not self.done:
            ok, f = self.cap.read()
            if not ok:
                self.done = True
                break
            with self.lock:
                self.frame, self.n = f, self.n + 1

    def read(self, last_n):
        if not self.live:  # files: every frame, in order
            ok, f = self.cap.read()
            self.done = not ok
            self.n += ok
            return (f, self.n) if ok else (None, self.n)
        while not self.done:
            with self.lock:
                if self.n != last_n and self.frame is not None:
                    return self.frame, self.n
            time.sleep(0.002)
        return None, self.n


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source", required=True, help="RTSP URL or video/image file")
    p.add_argument("--model", type=Path, default=Path("models/yolox_s.onnx"))
    p.add_argument("--classes", default="bird", help="comma-separated COCO names, or 'all'")
    p.add_argument("--conf", type=float, default=0.3)
    p.add_argument("--tiles", type=int, default=1, help="columns of overlapping tiles (small objects)")
    p.add_argument("--seconds", type=float, default=0, help="stop after this long (0 = until the end)")
    p.add_argument("--out", type=Path, default=Path("data/pruebas/deteccion"))
    p.add_argument("--no-video", action="store_true", help="do not write the annotated MP4")
    args = p.parse_args()

    wanted = None if args.classes == "all" else [COCO.index(c) for c in args.classes.split(",")]
    det = Detector(args.model)
    src = LatestFrame(args.source)
    if src.done:
        raise SystemExit(f"cannot open {args.source}")
    args.out.mkdir(parents=True, exist_ok=True)
    log = (args.out / "detections.csv").open("w", newline="")
    rows = csv.writer(log)
    rows.writerow(["t_s", "frame", "class", "conf", "x1", "y1", "x2", "y2"])
    writer, t0, last_n, processed, hits, infer_s, last_print = None, time.monotonic(), 0, 0, 0, 0.0, 0.0
    print(f"model {args.model.name} {det.w}x{det.h}, classes={args.classes}, tiles={args.tiles}")
    while True:
        frame, last_n = src.read(last_n)
        if frame is None or (args.seconds and time.monotonic() - t0 > args.seconds):
            break
        t1 = time.monotonic()
        boxes, scores, classes = detect(det, frame, args.conf, args.tiles, wanted)
        infer_s += time.monotonic() - t1
        processed += 1
        hits += bool(len(boxes))
        now = time.monotonic() - t0
        for (x1, y1, x2, y2), s, c in zip(boxes, scores, classes):
            rows.writerow([f"{now:.2f}", last_n, COCO[c], f"{s:.2f}", *(int(v) for v in (x1, y1, x2, y2))])
            cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2)
            cv2.putText(frame, f"{COCO[c]} {s:.2f}", (int(x1), max(15, int(y1) - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        if not args.no_video:
            if writer is None:
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                size = (frame.shape[1], frame.shape[0])
                writer = cv2.VideoWriter(str(args.out / "annotated.mp4"), fourcc, 15, size)
            writer.write(frame)
        if len(boxes) or processed % 30 == 1:
            cv2.imwrite(str(args.out / ("last_hit.jpg" if len(boxes) else "last.jpg")), frame)
        if now - last_print > 5:
            last_print = now
            log.flush()
            print(f"{now:6.1f}s  {processed / now:5.1f} fps  frames with hits: {hits}/{processed}", flush=True)
    total = time.monotonic() - t0
    if writer is not None:
        writer.release()
    log.close()
    if processed:
        print(f"done: {processed} frames in {total:.1f}s ({processed / total:.1f} fps, "
              f"{1000 * infer_s / processed:.0f} ms per frame in the model), "
              f"stream frames seen {src.n}, frames with hits {hits}")


if __name__ == "__main__":
    main()
