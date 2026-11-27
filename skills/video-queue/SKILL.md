---
name: video-queue
description: Show or manage the Video Studio render queue on this computer - progress of queued and rendering videos, cancel or retry a job, list recent videos, or start the render worker. Use when the user asks about video status, the queue, or wants to stop/retry a video.
argument-hint: "[status | cancel <id> | retry <id> | list | start]"
allowed-tools: Bash(python *), Bash(python3 *), Bash(py *)
---

# Video Studio queue

Commands are `<PY> "${CLAUDE_PLUGIN_ROOT}/vs.py" <command>`, where `<PY>` is `python3` (macOS/Linux) or
`python` (Windows); if one isn't found try the other, then `py`.

Request: $ARGUMENTS

- **status** (default): run `status` and summarize. Mention whether the worker is running. For a single job,
  use `status --job <id>`.
- **cancel <id>**: run `cancel <id>`. A rendering job stops within a few seconds.
- **retry <id>**: run `retry <id>`, then make sure a worker is running (see *start*).
- **list**: run `list -n 15`.
- **start**: if `status` says the worker is NOT running, start it in the background (Bash
  `run_in_background: true`) with `worker` (keeps watching the queue for this session) or
  `worker --until-empty` (stops when the queue is empty). Only one worker runs per computer; extra ones exit.

Finished videos, thumbnails and YouTube descriptions are in `~/VideoStudio`.
