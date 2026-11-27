"""Video Studio engine CLI (run through vs.py, which manages the virtualenv).

  doctor                      check Python deps, ffmpeg/GPU, API keys, prompt version
  options                     formats, model packs and every model choice (JSON)
  plan --idea TEXT --format F --pack P [--llm K --image K --voice K --motion K --look K]
       [--music none|builtin] [--captions yes|no]
                              plan the video with a GMI LLM and add it to the queue
  worker [--until-empty]      render queued videos one at a time, oldest first, on this computer
  status [--job N] [--wait S] queue + live progress (--wait blocks up to S seconds for a change)
  cancel N | retry N | list
"""
from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import os
import sys
import time


def _out(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def bar(p: float, n: int = 20) -> str:
    k = int(round(max(0.0, min(1.0, p)) * n))
    return "█" * k + "░" * (n - k)


def fmt_secs(s: float) -> str:
    s = int(s)
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


# --------------------------------------------------------------------------- commands
def cmd_doctor(a):
    from videostudio import config, media, prompts
    checks = {}
    checks["python"] = sys.version.split()[0]
    checks["ffmpeg"] = media.FFMPEG
    checks["gpu_encoder"] = "NVENC (NVIDIA)" if media.has_nvenc() else "none - CPU x264 (slower, works fine)"
    checks["gmi_api_key"] = "set" if config.GMI_API_KEY else "MISSING"
    checks["braintrust_api_key"] = "set" if config.BRAINTRUST_API_KEY else "missing (uses bundled prompt copy)"
    try:
        spec = prompts.get("video-planner", config.PLANNER_PROMPT_VERSION)
        checks["planner_prompt"] = f"{spec['source']} version {spec['version']}"
    except Exception as e:
        checks["planner_prompt"] = f"ERROR {e}"
    if config.GMI_API_KEY and not a.quick:
        import httpx
        try:
            r = httpx.get(f"{config.GMI_LLM_BASE}/models", headers={"Authorization": f"Bearer {config.GMI_API_KEY}"},
                          timeout=20)
            checks["gmi_reachable"] = "ok" if r.status_code == 200 else f"HTTP {r.status_code}"
        except Exception as e:
            checks["gmi_reachable"] = f"ERROR {e.__class__.__name__}"
    checks["outputs_folder"] = str(config.OUTPUT_DIR)
    checks["ready"] = bool(config.GMI_API_KEY) and "ERROR" not in json.dumps(checks)
    _out(checks)


def cmd_options(a):
    from videostudio import config, db
    _out({
        "formats": [{"key": f.key, "label": f.label} for f in config.FORMATS.values()],
        "packs": [{"key": k, "label": label, "models": config.describe_pick(pick)}
                  for k, (label, pick) in config.PRESETS.items()],
        "last_used": db.get_pref("last_pick"),
        "custom_choices": {kind: [{"key": o.key, "label": o.label, "cost": o.cost} for o in opts]
                           for kind, opts in config.CATALOG.items()},
        "custom_order": ["llm", "image", "voice", "motion", "look"],
        "music_choices": [{"key": o.key, "label": o.label} for o in config.MUSICS],
        "captions_choices": [{"key": "no", "label": "No captions"}, {"key": "yes", "label": "Captions on"}],
    })


def cmd_plan(a):
    from videostudio import config, db, pipeline, planner
    idea = sys.stdin.read() if a.idea == "-" else a.idea
    idea = idea.strip()
    if len(idea) < 4:
        sys.exit("idea is empty")
    if a.pack == "last":
        pick = dict(db.get_pref("last_pick") or config.DEFAULT_PICK)
    elif a.pack == "custom":
        pick = dict(config.DEFAULT_PICK)
    else:
        pick = dict(config.PRESETS[a.pack][1])
    for kind in ("llm", "image", "voice", "motion", "look"):
        if getattr(a, kind):
            config.option(kind, getattr(a, kind))  # validates / falls back
            pick[kind] = getattr(a, kind)
    pick["music"] = a.music
    pick["captions"] = a.captions == "yes"
    if not config.GMI_API_KEY:
        sys.exit("GMI_API_KEY is not configured. Run the plugin setup (see README).")
    llm = config.option("llm", pick["llm"])
    plan = planner.plan_video(idea, a.format, llm.model)
    cost = pipeline.estimate_cost(plan, pick, a.format)
    jid = db.add_job(idea, a.format, pick, plan, cost)
    db.set_pref("last_pick", pick)
    _out({
        "job_id": jid,
        "title": plan["title"],
        "format": config.FORMATS[a.format].label,
        "models": config.describe_pick(pipeline.effective_pick(pick, a.format)),
        "estimated_length": fmt_secs(planner.estimate_seconds(plan)),
        "estimated_gmi_cost_usd": cost,
        "scenes": [f"{s['layout']}: {(s.get('headline') or s.get('quote') or s.get('number') or s['narration'])[:80]}"
                   for s in plan["scenes"]],
        "hook": f"{plan['scenes'][0].get('hook_style')}: {plan['scenes'][0]['headline']}"
                if plan["scenes"][0]["layout"] == "hook" else None,
        "mood": plan.get("mood"),
        "facts_from_links": plan.get("had_sources", False),
        "prompt_version": plan.get("prompt_version"),
        "queue_position": db.position(jid),
        "worker_running": worker_running(),
    })


def _lock_path():
    from videostudio import config
    return config.HOME / "worker.lock"


def worker_running() -> bool:
    """True if another worker process holds the lock."""
    f = open(_lock_path(), "a+")
    try:
        _lock(f)
    except OSError:
        f.close()
        return True
    _unlock(f)
    f.close()
    return False


def _lock(f):
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f):
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        pass


def _keep_awake(on: bool):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))


def cmd_worker(a):
    from videostudio import config, db, gmi, pipeline
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(config.LOG_DIR / "worker.log", encoding="utf-8")])
    for noisy in ("httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    log = logging.getLogger("worker")
    lockf = open(_lock_path(), "a+")
    try:
        _lock(lockf)
    except OSError:
        print("A Video Studio worker is already running on this computer; it will pick up the queue.")
        return
    n = db.recover_after_crash()
    if n:
        log.info("resuming %d interrupted job(s)", n)
    log.info("worker started (oldest first, one at a time). Outputs: %s", config.OUTPUT_DIR)
    idle_since = time.time()
    while True:
        job = db.take_next()
        if not job:
            if a.until_empty and time.time() - idle_since > 20:
                log.info("queue empty, worker exiting")
                break
            time.sleep(3)
            continue
        jid = job["id"]
        log.info("job #%s started: %s", jid, job["plan"]["title"])
        t0 = time.time()
        _keep_awake(True)
        try:
            res = pipeline.run_job(job, lambda st, p, d: db.set_progress(jid, st, p, d),
                                   lambda: db.cancel_requested(jid))
            db.update(jid, status="done", finished_at=time.time(), output=res["path"], progress=1.0, stage="✅ Done")
            log.info("job #%s done in %s -> %s", jid, fmt_secs(time.time() - t0), res["path"])
        except gmi.Cancelled:
            db.update(jid, status="cancelled", finished_at=time.time())
            log.info("job #%s cancelled", jid)
        except Exception as e:
            if db.cancel_requested(jid):
                db.update(jid, status="cancelled", finished_at=time.time())
                log.info("job #%s cancelled", jid)
            else:
                db.update(jid, status="failed", finished_at=time.time(), error=f"{e.__class__.__name__}: {e}"[:2000])
                log.exception("job #%s failed", jid)
        finally:
            _keep_awake(False)
        idle_since = time.time()
    _unlock(lockf)


def _describe(j: dict) -> str:
    p = j.get("progress") or 0
    line = f"#{j['id']} [{j['status']}] {j['plan']['title'][:70]}"
    if j["status"] == "working":
        el = time.time() - (j.get("started_at") or time.time())
        line += f"\n    {bar(p)} {int(p * 100)}%  {j.get('stage') or ''} {j.get('detail') or ''}  ({fmt_secs(el)})"
    elif j["status"] == "queued":
        from videostudio import db
        line += f"\n    waiting, position {db.position(j['id'])}"
    elif j["status"] == "done":
        line += f"\n    video: {j['output']}"
    elif j["status"] == "failed":
        line += f"\n    error: {(j.get('error') or '')[:300]}"
    return line


def cmd_status(a):
    from videostudio import db
    deadline = time.time() + (a.wait or 0)
    if a.job:
        first = db.get(a.job)
        if not first:
            sys.exit(f"no job #{a.job}")
        key = (first["status"], round((first.get("progress") or 0) * 20))
        while a.wait and time.time() < deadline and first["status"] in ("queued", "working"):
            time.sleep(2)
            j = db.get(a.job)
            if (j["status"], round((j.get("progress") or 0) * 20)) != key or j["status"] not in ("queued", "working"):
                first = j
                break
            first = j
        print(_describe(first))
        if first["status"] == "done":
            base = first["output"].rsplit(".", 1)[0]
            print(f"    thumbnail: {base}.jpg\n    description: {base}.txt")
        return
    active = db.jobs(("queued", "working"), 50)
    print(f"worker: {'running' if worker_running() else 'NOT running'}")
    if not active:
        print("queue: empty")
    for j in sorted(active, key=lambda j: (j["status"] != "working", j["created_at"])):
        print(_describe(j))
    recent = [j for j in db.jobs(("done", "failed", "cancelled"), 5)]
    if recent:
        print("recent:")
        for j in recent:
            print(_describe(j))


def cmd_cancel(a):
    from videostudio import db
    j = db.get(a.job)
    if not j:
        sys.exit(f"no job #{a.job}")
    if j["status"] == "queued":
        db.update(a.job, status="cancelled", finished_at=time.time())
        print(f"job #{a.job} cancelled")
    elif j["status"] == "working":
        db.update(a.job, cancel=1)
        print(f"job #{a.job} is stopping")
    else:
        print(f"job #{a.job} is already {j['status']}")


def cmd_retry(a):
    from videostudio import db
    j = db.get(a.job)
    if not j or j["status"] not in ("failed", "cancelled"):
        sys.exit(f"job #{a.job} can't be retried ({j['status'] if j else 'not found'})")
    db.update(a.job, status="queued", cancel=0, error=None, created_at=time.time())
    print(f"job #{a.job} is back in the queue (position {db.position(a.job)})")


def cmd_list(a):
    from videostudio import db
    for j in db.jobs(None, a.n):
        print(_describe(j))


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="vstudio", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("doctor")
    d.add_argument("--quick", action="store_true")
    sub.add_parser("options")
    p = sub.add_parser("plan")
    p.add_argument("--idea", required=True, help="the video idea; '-' reads it from stdin")
    p.add_argument("--format", required=True, choices=["question", "explainer", "short"])
    p.add_argument("--pack", default="balanced", help="fast|balanced|premium|cinematic|free|last|custom")
    for kind in ("llm", "image", "voice", "motion", "look"):
        p.add_argument(f"--{kind}")
    p.add_argument("--music", choices=["none", "builtin"], default="none")
    p.add_argument("--captions", choices=["yes", "no"], default="no")
    w = sub.add_parser("worker")
    w.add_argument("--until-empty", action="store_true", help="exit once the queue has been empty for 20s")
    s = sub.add_parser("status")
    s.add_argument("--job", type=int)
    s.add_argument("--wait", type=int, default=0)
    for name in ("cancel", "retry"):
        c = sub.add_parser(name)
        c.add_argument("job", type=int)
    l = sub.add_parser("list")
    l.add_argument("-n", type=int, default=15)
    a = ap.parse_args()
    {"doctor": cmd_doctor, "options": cmd_options, "plan": cmd_plan, "worker": cmd_worker, "status": cmd_status,
     "cancel": cmd_cancel, "retry": cmd_retry, "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
