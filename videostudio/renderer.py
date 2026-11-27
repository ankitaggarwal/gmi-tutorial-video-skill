"""Local renderer: draws every frame with Pillow and encodes with ffmpeg (NVENC when available).

Scenes are rendered as separate segments in parallel worker processes, then joined losslessly
and muxed with the narration track."""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
import queue
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable

from . import media
from .config import FPS, MAX_OUTPUT_BYTES

log = logging.getLogger(__name__)


def _segment(args: dict) -> str:
    """Runs in a worker process: render one scene to an mp4 segment."""
    from .scenes import Scene

    out = Path(args["out"])
    if out.exists() and out.stat().st_size > 0 and args.get("reuse"):
        args["q"].put((args["idx"], args["frames"]))
        return str(out)
    W, H = args["ctx"]["W"], args["ctx"]["H"]
    scene = Scene(args["scene"], args["ctx"], args["timing"], args["assets"])
    tmp = out.with_suffix(".part.mp4")
    cmd = [media.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", *args["enc"], "-pix_fmt", "yuv420p", "-r", str(FPS), "-an", str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=media.NO_WINDOW)
    cancel_file = Path(args["cancel_file"])
    try:
        for i in range(args["frames"]):
            proc.stdin.write(scene.frame(i))
            if i % 15 == 14:
                args["q"].put((args["idx"], 15))
                if cancel_file.exists():
                    raise RuntimeError("cancelled")
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg failed on scene {args['idx']}: {err[-400:]}")
        args["q"].put((args["idx"], args["frames"] % 15))
    except BaseException:
        proc.kill()
        raise
    finally:
        scene.close()
    tmp.replace(out)
    return str(out)


def render_frame_png(scene: dict, ctx: dict, timing: dict, assets: dict, t: float, dest: Path) -> Path:
    """Render a single frame (used for thumbnails and previews)."""
    from PIL import Image

    from .scenes import Scene
    sc = Scene(scene, ctx, timing, assets)
    try:
        raw = sc.frame(int(t * FPS))
    finally:
        sc.close()
    Image.frombytes("RGB", (ctx["W"], ctx["H"]), raw).save(dest, quality=90)
    return dest


def render_video(scenes: list[dict], ctx: dict, timings: list[dict], assets: list[dict], narration: Path,
                 workdir: Path, out: Path, progress: Callable[[float], None], cancelled: Callable[[], bool]) -> Path:
    total = ctx["total"]
    frames = [t["frames"] for t in timings]
    all_frames = sum(frames)
    # bitrate that keeps the file small enough to share
    budget_kbps = int(MAX_OUTPUT_BYTES * 8 / 1024 / max(total, 1) * 0.88) - 128
    kbps = max(600, min(budget_kbps, 7000 if ctx["W"] * ctx["H"] >= 1920 * 1080 else 5000))
    enc = media.video_encoder_args(kbps)
    seg_dir = workdir / "segments"
    seg_dir.mkdir(exist_ok=True)
    cancel_file = workdir / "CANCEL"
    cancel_file.unlink(missing_ok=True)

    workers = max(1, min(4 if media.has_nvenc() else 6, (os.cpu_count() or 4) - 2, len(scenes)))
    manager = mp.Manager()
    q = manager.Queue()
    jobs = [dict(idx=i, scene=s, ctx={**ctx, "index": i, "start": timings[i]["start"]}, timing=timings[i],
                 assets=assets[i], frames=frames[i], out=str(seg_dir / f"seg_{i:03d}.mp4"), enc=enc, q=q,
                 cancel_file=str(cancel_file), reuse=False)
            for i, s in enumerate(scenes)]
    done_frames = 0
    started = time.time()
    try:
        with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn")) as pool:
            futs = [pool.submit(_segment, j) for j in jobs]
            while True:
                try:
                    while True:
                        _, n = q.get(timeout=0.5)
                        done_frames += n
                except queue.Empty:
                    pass
                progress(min(0.999, done_frames / all_frames))
                if cancelled():
                    cancel_file.touch()
                if all(f.done() for f in futs):
                    break
            for f in futs:
                f.result()  # re-raise worker errors
    finally:
        manager.shutdown()
    log.info("rendered %d frames in %.1fs with %d workers", all_frames, time.time() - started, workers)

    lst = seg_dir / "list.txt"
    lst.write_text("".join(f"file '{seg_dir / f'seg_{i:03d}.mp4'}'\n".replace("\\", "/") for i in range(len(scenes))))
    cmd = [media.FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(narration),
           "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
           "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True, creationflags=media.NO_WINDOW)

    if out.stat().st_size > MAX_OUTPUT_BYTES:  # rare: squeeze once more
        smaller = out.with_name(out.stem + "_tg.mp4")
        k2 = int(kbps * MAX_OUTPUT_BYTES / out.stat().st_size * 0.85)
        subprocess.run([media.FFMPEG, "-v", "error", "-y", "-i", str(out), *media.video_encoder_args(k2),
                        "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(smaller)],
                       check=True, creationflags=media.NO_WINDOW)
        smaller.replace(out)
    return out
