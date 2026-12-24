# atk-dron — AI Agent Instructions

## Domain / Scientific Context

- **Problem**: use an original DJI Mini SE (consumer drone, no official open API) as a
  low-cost platform for computer vision, 3D reconstruction and aerial-robotics experiments,
  reusing existing open-source software instead of rebuilding it.
- **Outcome / target**: sprint 1 ends with a measured evaluation of the connection routes
  (live video, telemetry, control) and a recorded decision on the software base. No
  flight-control code is written in sprint 1. The longer-term aim is a research result usable
  for a paper or a funded master's application; the research line is still open.
- **Data provenance**: own data only — footage and DJI Fly flight logs from the author's own
  drone and flights. Flight logs contain take-off coordinates, so raw captures live in the
  gitignored `data/` directory and are never committed to this public repo.

## Hardware and hard constraints

- DJI Mini SE (original, 2021), physical remote, Enhanced Wi-Fi link, no obstacle sensing,
  no native waypoints.
- Pixel 9a on Android 17 running DJI Fly. Its USB-C port is taken by the remote, so `adb` and
  `scrcpy` run over wireless debugging.
- ThinkPad T14s, Ubuntu 26.04, Intel iGPU only: local inference means small models on
  CPU / iGPU (OpenVINO, ONNX Runtime). Google Colab is for heavy offline work.
- The aircraft is only reachable through DJI Mobile SDK **v4**, which DJI no longer
  maintains. Treat anything built on it as fragile.

## Architecture

Sprint 1 has no pipeline yet. The candidate data paths under evaluation:

```text
drone --wifi--> remote --usb--> Pixel 9a (DJI Fly)
    T1  screen mirror   --scrcpy/wifi-->          laptop
    T2  RTMP livestream --> MediaMTX --RTSP-->    laptop (ffmpeg / OpenCV)
    T3  FlightRecord logs --adb--> Open DroneLog  --> CSV (offline telemetry)
    T4  MSDK v4 app (drone-bridge | WenuLink) --> live telemetry + video, virtual stick later
```

## Key Files

| File | Purpose |
|------|---------|
| `docs/evaluacion-conexion.md` | Evaluation matrix, bench-test protocol, decision criteria, log |
| `docs/investigacion/2026-12-conexion-mini-se.md` | Web research with sources, labelled verified / unverified |
| `docs/decisiones/` | Decision records (ADR), one per choice |
| `src/atk_dron/` | Python package; empty until a software base is chosen |
| `tools/rosbridge_probe.py` | Bench probe standing in for rosbridge; read-only, never sends flight commands |
| `third_party/` | Gitignored: sources cloned for evaluation builds, and their secrets |
| `data/` | Gitignored: raw footage, flight logs, captures |

## Conventions

- **Language**: `README.md`, code, comments and commit messages in English; working notes and
  decision records under `docs/` in Spanish.
- **Evidence labels**: every factual claim in the research notes is `verificado` (read in a
  primary source, linked) or `sin verificar`. Never promote a claim without a source or a
  bench test.
- **Reuse first**: prefer an existing, maintained open-source tool; write code here only when
  it adds experimental value. No distributed architecture in the early sprints.
- **Flight safety**: bench-test third-party apps with propellers removed. No software-issued
  flight commands in sprint 1. Sprint 2 control happens in an open field with the pilot
  holding the remote.
- **Privacy**: never commit flight logs, raw footage or anything carrying GPS coordinates.
- **Git identity**: this repo uses a personal identity and the personal GitHub account set in
  the local git config; do not change the global config.
- **No AI attribution in git**: never add `Co-Authored-By` lines for Claude or any assistant,
  nor a "Generated with" footer, to commits or pull requests. The `commit-msg` hook in
  `.beads/hooks/` strips them and CI fails if one reaches a branch. AI use is disclosed in
  `README.md` instead.
  Accepted limitation: both match assistant names anywhere in a co-author line, so a human
  co-author whose name or address contains one (e.g. "Devin", `@openai.com`) would be
  stripped too; narrow the `ai=` list in the hook and the CI step together if that happens.


<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:6cd5cc61 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->

## Session Close (PR flow — supersedes the generic beads protocol in this file)

`main` is protected: a PR is required, and merges are gated on green CI plus resolved
review conversations — with **no approval count** (a solo dev can't self-approve, and
Copilot/Sourcery reviews only ever *Comment*, so they never satisfy a required-approval
rule). **Do not push directly to `main`.**

At session end:
1. Commit work on a **branch**; `git push -u origin <branch>`.
2. Open/update a **PR**; let the configured reviewer (Copilot/Sourcery) run.
3. The merge waits for **green CI + all review conversations resolved** — never `--admin`.
4. Tracking: `bd ready` at start; file follow-up issues at close for the cross-session
   backlog. **TodoWrite is fine for ephemeral, in-session steps.**
5. `bd dolt push` applies only if a dolt remote is configured; otherwise the git-tracked
   `.beads/issues.jsonl` is the sync. `bd remember` and an out-of-repo harness `MEMORY.md`
   don't conflict — use either.

> The generic beads "Session Completion" protocol elsewhere in this file assumes
> trunk-based development (direct push to `main`, `bd dolt push`) and is **superseded**
> by this section.
