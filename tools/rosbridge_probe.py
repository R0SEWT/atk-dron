"""Bench probe for apps that speak the rosbridge v2 WebSocket protocol (e.g. drone-bridge).

Stands in for `rosbridge_websocket` so a bench test needs no ROS 2 install. It listens,
counts what the phone publishes, saves the latest camera frame and sends read-only RPCs.
It never sends flight commands.

    uv run --with websockets python tools/rosbridge_probe.py --seconds 60
"""

import argparse
import asyncio
import base64
import json
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from websockets.asyncio.server import serve

RPC_TOPIC = "/drone/rpc/request"
VIDEO_TOPIC = "/phone/drone_camera/compressed"
READ_ONLY_RPCS = ("system.ping", "system.info", "video.get")


async def probe(ws, args, stats):
    peer = ws.remote_address[0]
    print(f"[connect] {peer}")
    subscribed = set()
    sent_rpcs = False
    async for raw in ws:
        m = json.loads(raw)
        op, topic = m.get("op"), m.get("topic", "")
        if op == "subscribe":
            subscribed.add(topic)
            if topic == RPC_TOPIC and not sent_rpcs:
                sent_rpcs = True
                rpcs = [(c, {}) for c in READ_ONLY_RPCS]
                if args.fps:
                    quality = {"fps": args.fps, "max_width": args.width, "jpeg_quality": args.jpeg}
                    rpcs.append(("video.set_quality", quality))
                for i, (cmd, a) in enumerate(rpcs):
                    data = json.dumps({"id": f"probe-{i}", "cmd": cmd, "args": a})
                    await ws.send(json.dumps({"op": "publish", "topic": RPC_TOPIC, "msg": {"data": data}}))
        elif op == "publish":
            stats["count"][topic] += 1
            stats["first"].setdefault(topic, time.monotonic())
            stats["last"][topic] = time.monotonic()
            msg = m.get("msg", {})
            if topic == VIDEO_TOPIC:
                jpeg = base64.b64decode(msg.get("data", ""))
                stats["bytes"] += len(jpeg)
                args.out.mkdir(parents=True, exist_ok=True)
                (args.out / "drone-bridge-last.jpg").write_bytes(jpeg)
                if args.keep and stats["count"][topic] % args.keep == 0:
                    # Receive time in the same mm-ss-ms form as tools/reloj.html, to read latency.
                    now = datetime.now()
                    name = f"db-{now:%M-%S}-{now.microsecond // 1000:03d}.jpg"
                    (args.out / name).write_bytes(jpeg)
            elif stats["count"][topic] <= args.show:
                print(f"[{topic}] {str(msg.get('data', msg))[:400]}")
        else:
            stats["ops"][op] += 1
    print(f"[disconnect] {peer}; subscribed to: {sorted(subscribed)}")


def report(stats):
    print("\n--- summary ---")
    for topic, n in sorted(stats["count"].items()):
        span = stats["last"][topic] - stats["first"][topic]
        rate = (n - 1) / span if span > 0 else 0.0
        print(f"{topic}: {n} msgs, {rate:.1f} Hz")
    frames = stats["count"].get(VIDEO_TOPIC, 0)
    if frames:
        print(f"video: mean frame {stats['bytes'] / frames / 1024:.1f} KiB")
    if stats["ops"]:
        print(f"other ops: {dict(stats['ops'])}")


async def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=9090)
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--fps", type=int, default=0, help="ask the app for this video fps (0 = leave)")
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--jpeg", type=int, default=70, help="JPEG quality to ask for with --fps")
    p.add_argument("--keep", type=int, default=0, help="also save every Nth frame, timestamped")
    p.add_argument("--show", type=int, default=3, help="print the first N messages per topic")
    p.add_argument("--out", type=Path, default=Path("data/pruebas"))
    args = p.parse_args()
    stats = {"count": Counter(), "ops": Counter(), "first": {}, "last": {}, "bytes": 0}
    async with serve(lambda ws: probe(ws, args, stats), "0.0.0.0", args.port, max_size=None):
        print(f"listening on :{args.port} for {args.seconds:.0f} s")
        await asyncio.sleep(args.seconds)
    report(stats)


if __name__ == "__main__":
    asyncio.run(main())
