# atk-dron

Turning an original **DJI Mini SE** into a low-cost platform for experiments in computer
vision, 3D reconstruction and aerial robotics — by reusing existing open-source software and
writing new code only where it adds experimental value.

> **Status — sprint 1 (evaluation).** No flight-control code exists yet. This sprint measures
> the ways of getting live video and telemetry from the drone to a Linux laptop and picks a
> software base. Working notes are in Spanish under [`docs/`](docs/).

## Hardware

| Item | Role |
|---|---|
| DJI Mini SE (original, 2021) + physical remote | Aircraft. Enhanced Wi-Fi link, no obstacle sensing |
| Google Pixel 9a, Android 17, DJI Fly | Connected to the remote over USB-C |
| ThinkPad T14s, Ubuntu 26.04, Intel iGPU | Ground station and light inference (CPU / iGPU) |
| Google Colab GPUs | Heavy offline work: SfM, Gaussian Splatting, training |

## Roadmap

1. **Sprint 1 — evaluate and decide.** Bench-test each connection route, measure latency,
   choose a base per layer (live video, telemetry, control). See
   [`docs/evaluacion-conexion.md`](docs/evaluacion-conexion.md).
2. **Sprint 2 — assisted control.** Virtual-stick commands from the laptop, pilot ready to
   take over, open field only.
3. **Later.** Detection, segmentation and tracking on the live stream; photogrammetry,
   visual SLAM and Gaussian Splatting on recorded flights.

## What the first round of research found

- The Mini SE is only reachable through DJI's **Mobile SDK v4**, which DJI no longer maintains
  and will not adapt to Android 15+. Mobile SDK v5 does not support this aircraft.
- **RosettaDrone**, the usual DJI-to-MAVLink bridge, is stale and its maintainer reports that
  video never worked on the Mini SE. Two 2026 projects are the candidates instead:
  [WenuLink](https://github.com/WenuLink/wenu-link-android) and
  [drone-bridge](https://github.com/jeanpedrogl/drone-bridge).
- Routes that need no custom app: DJI Fly's RTMP livestream into
  [MediaMTX](https://github.com/bluenviron/mediamtx), or mirroring the phone screen with
  `scrcpy`. Both give video only; telemetry then comes offline from DJI Fly flight logs via
  [Open DroneLog](https://github.com/arpanghosh8453/open-dronelog).

Sources, dates and what is still unverified:
[`docs/investigacion/2026-12-conexion-mini-se.md`](docs/investigacion/2026-12-conexion-mini-se.md).

## Development

```bash
uv sync --extra dev
uv run pytest -q
uv run ruff check .
```

Issues are tracked with [beads](https://github.com/gastownhall/beads): `bd ready`.

## Safety and data

- Third-party apps are bench-tested with **propellers removed** before any flight, and first
  flights with them happen in an open field with the pilot holding the remote.
- Flight logs and raw footage are **not committed**: logs contain the take-off coordinates.
- Flying follows the local civil-aviation rules that apply to the pilot.

## Use of generative AI

Research notes, documentation and code in this repository are produced with the help of
generative AI (Claude) and reviewed by the author. Claims in the research notes are labelled
*verificado* / *sin verificar*; unverified ones are treated as hypotheses until a bench test
confirms them.
