"""Job pipeline on the user's computer: voice-over, visuals and motion via GMI APIs, then the local render."""
from __future__ import annotations

import json
import logging
import math
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Callable

from . import config, gmi, media, music, tts
from .config import FPS, option

log = logging.getLogger(__name__)

Progress = Callable[[str, float, str], None]  # (stage label, overall 0..1, detail)

# Price per unit, dollars (used for the estimate shown before rendering)
TTS_PER_1K = {"minimax-tts-speech-2.8-turbo": 0.06, "minimax-tts-speech-2.8-hd": 0.10, "inworld-tts-2": 0.03,
              "inworld-tts-1.5-max": 0.03, "inworld-tts-2-flash": 0.015, "edge-tts": 0.0}
IMAGE_EACH = {"": 0.0, "seedream-5.0-lite": 0.035, "gemini-3.1-flash-image": 0.067, "gemini-3-pro-image": 0.134,
              "gpt-image-2": 0.063}
MOTION_PER_S = {"": 0.0, "ltx-2-fast-image-to-video": 0.04, "kling-3.0-turbo-i2v": 0.112, "wan2.7-i2v": 0.10}
MAX_MOTION_SCENES = 8
FALLBACK_IMAGE_MODEL = "gemini-3.1-flash-image"

EDITORIAL_STYLE = ("Minimal editorial line-art illustration for an explainer video. Plain warm off-white background "
                   "(#FBF8F1) filling the entire image edge to edge. Thin charcoal outlines, flat pastel fills only in "
                   "butter yellow, soft lavender and peach; generous negative space; simple, clear shapes that show the "
                   "subject itself; any people are simple faceless outline figures. Subject: {p}. Absolutely no text, "
                   "letters, numbers, labels or logos. No shadows, no gradients, no 3D, no photo realism, no border.")
CINE_STYLE = ("Cinematic editorial photograph: {p}. Natural light, shallow depth of field, rich but realistic color, "
              "35mm film look, high detail, calm composition with empty space in the lower third. "
              "No text, no captions, no logos, no watermark.")


def effective_pick(pick: dict, fmt_key: str) -> dict:
    pick = dict(pick)
    if option("look", pick["look"]).model == "cinematic" and not option("image", pick["image"]).model:
        pick["image"] = "gfl"  # cinematic needs imagery
    if option("motion", pick["motion"]).model.startswith("ltx") and config.FORMATS[fmt_key].height > config.FORMATS[fmt_key].width:
        pick["motion"] = "kling"  # LTX is landscape-only
    if not option("image", pick["image"]).model:
        pick["motion"] = "none"  # motion animates an image
    return pick


def image_scenes(plan: dict, pick: dict) -> list[int]:
    if not option("image", pick["image"]).model:
        return []
    if option("look", pick["look"]).model == "cinematic":
        return [i for i, s in enumerate(plan["scenes"]) if s["layout"] != "outro"]
    return [i for i, s in enumerate(plan["scenes"]) if s["layout"] == "illustration"]


def motion_scenes(plan: dict, pick: dict) -> list[int]:
    if not option("motion", pick["motion"]).model:
        return []
    cands = image_scenes(plan, pick)
    if len(cands) <= MAX_MOTION_SCENES:
        return cands
    step = len(cands) / MAX_MOTION_SCENES
    return sorted({cands[int(k * step)] for k in range(MAX_MOTION_SCENES)})


def estimate_cost(plan: dict, pick: dict, fmt_key: str) -> float:
    pick = effective_pick(pick, fmt_key)
    chars = sum(len(s["narration"]) for s in plan["scenes"])
    voice = option("voice", pick["voice"])
    cost = chars / 1000 * TTS_PER_1K.get(voice.model, 0.08)
    cost += len(image_scenes(plan, pick)) * IMAGE_EACH.get(option("image", pick["image"]).model, 0.07)
    secs_per_scene = max(4, len(" ".join(s["narration"] for s in plan["scenes"]).split()) / 2.5 / len(plan["scenes"]))
    cost += len(motion_scenes(plan, pick)) * min(10, secs_per_scene) * MOTION_PER_S.get(option("motion", pick["motion"]).model, 0.1)
    return round(cost + 0.01, 2)


# --------------------------------------------------------------------------- asset generation
def _image_payload(model: str, prompt: str, aspect: str, hi: bool) -> dict:
    if model.startswith("seedream"):
        size = {"16:9": "2560x1440", "9:16": "1440x2560", "4:5": "1728x2160"}[aspect]
        return {"prompt": prompt, "size": size, "output_format": "jpeg", "watermark": False}
    if model.startswith("gpt-image"):
        size = "1536x1024" if aspect == "16:9" else "1024x1536"
        return {"prompt": prompt, "size": size, "quality": "medium", "output_format": "jpeg"}
    return {"prompt": prompt, "aspect_ratio": aspect, "image_size": "2K" if hi else "1K"}


def _motion_payload(model: str, image_url: str, prompt: str, seconds: int, vertical: bool) -> dict:
    if model.startswith("kling"):
        return {"first_frame": image_url, "prompt": prompt, "resolution": "720p", "duration": str(seconds)}
    if model.startswith("ltx"):
        secs = min((6, 8, 10), key=lambda v: abs(v - seconds))
        return {"image_uri": image_url, "prompt": prompt, "duration": secs, "resolution": "1920x1080",
                "fps": 25, "generate_audio": False}
    return {"first_frame": image_url, "prompt": prompt, "resolution": "720P", "duration": seconds,
            "prompt_extend": True, "watermark": False}


def _motion_prompt(scene: dict, cinematic: bool) -> str:
    base = scene.get("image_prompt", "")[:400]
    if cinematic:
        return f"Slow cinematic camera push-in with gentle natural motion. {base}. Keep it realistic; no text."
    return (f"Gentle animated explainer motion: elements softly drift and settle, subtle natural movement of the "
            f"subject, slow camera push-in. Keep the flat pastel line-art style and plain background exactly. {base}. No text.")


def prepare_job(job_id: int, plan: dict, fmt_key: str, pick: dict, progress: Progress,
                cancelled: Callable[[], bool]) -> Path:
    """Voice-over, visuals and motion via GMI + scene timings. Writes jobs/job_N/manifest.json."""
    fmt = config.FORMATS[fmt_key]
    pick = effective_pick(pick, fmt_key)
    work = config.JOBS_DIR / f"job_{job_id:05d}"
    for sub in ("audio", "img", "clips"):
        (work / sub).mkdir(parents=True, exist_ok=True)
    scenes = plan["scenes"]
    n = len(scenes)
    vertical = fmt.height > fmt.width
    cinematic = option("look", pick["look"]).model == "cinematic"

    def check():
        if cancelled():
            raise gmi.Cancelled()

    # ---- 1. voice-over
    voice = option("voice", pick["voice"])
    progress("🎙 Voice-over", 0.0, f"0/{n} scenes")
    wavs: list[Path] = [None] * n  # type: ignore

    def voice_all(v) -> None:
        with ThreadPoolExecutor(4) as ex:
            futs = {ex.submit(tts.synthesize, scenes[i]["narration"], v, work / "audio" / f"s{i:03d}.wav",
                              cancelled): i for i in range(n)}
            for done, f in enumerate(futs, 1):
                wavs[futs[f]] = f.result()
                check()
                progress("🎙 Voice-over", 0.2 * done / n, f"{done}/{n} scenes")

    try:
        voice_all(voice)
    except gmi.Cancelled:
        raise
    except Exception as e:  # provider outage: redo the whole track with the fallback voice
        log.warning("voice %s failed (%s); switching to %s", voice.model, e, tts.FALLBACK_VOICE.label)
        for f in (work / "audio").glob("s*.*"):
            f.unlink()
        progress("🎙 Voice-over", 0.0, "(main voice unavailable, using backup voice)")
        backup = tts.FALLBACK_VOICE if tts.FALLBACK_VOICE.model != voice.model else tts.LAST_RESORT_VOICE
        try:
            voice_all(backup)
        except gmi.Cancelled:
            raise
        except Exception as e2:
            log.warning("backup voice failed too (%s); using %s", e2, tts.LAST_RESORT_VOICE.label)
            for f in (work / "audio").glob("s*.*"):
                f.unlink()
            voice_all(tts.LAST_RESORT_VOICE)

    # ---- timing: each scene lasts as long as its narration (+ breathing room)
    timings, start, parts = [], 0.0, []
    for i, w in enumerate(wavs):
        speech = tts.wav_duration(w)
        if scenes[i]["layout"] == "hook":
            lead, tail = 0.15, 0.45  # punchy opening: voice starts almost immediately
        else:
            lead = 0.5 if i == 0 else 0.3
            tail = 0.5 + (0.4 if scenes[i]["layout"] in ("cover", "big_number", "question") else 0)
        if i == n - 1:
            tail += 1.6
        frames = max(int(2.0 * FPS), math.ceil((lead + speech + tail) * FPS))
        timings.append(dict(start=start, dur=frames / FPS, lead=lead, speech=speech, frames=frames))
        parts.append((start + lead, w))
        start += frames / FPS
    total = start
    bed = None
    if pick.get("music") == "builtin":
        progress("🎵 Music", 0.2, f"composing a {plan.get('mood', 'calm')} background track")
        bed = music.builtin(plan.get("mood", "calm"), total)
    wav = media.build_track(parts, total, work / "audio" / "narration.wav", music=bed)
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-i", str(wav), "-c:a", "aac", "-b:a", "160k",
                    str(work / "narration.m4a")], check=True)

    # ---- 2. images
    assets: list[dict] = [{} for _ in range(n)]
    img_model = option("image", pick["image"]).model
    want = image_scenes(plan, pick)
    urls: dict[int, str] = {}
    if want:
        aspect = ("9:16" if vertical else "16:9") if cinematic else ("4:5" if vertical else "16:9")
        style = CINE_STYLE if cinematic else EDITORIAL_STYLE
        progress("🖼 Visuals", 0.2, f"0/{len(want)} images")

        def draw(i: int):
            dest = work / "img" / f"s{i:03d}.img"
            meta = dest.with_suffix(".url")
            if dest.exists() and meta.exists():
                return i, meta.read_text()
            p = scenes[i].get("image_prompt") or scenes[i].get("headline") or scenes[i]["narration"]
            url, last = None, None
            for model in dict.fromkeys([img_model, img_model, FALLBACK_IMAGE_MODEL]):  # retry, then fallback
                try:
                    url = gmi.run(model, _image_payload(model, style.format(p=p), aspect, cinematic),
                                  timeout=420, cancel=cancelled)
                    break
                except gmi.Cancelled:
                    raise
                except Exception as e:
                    log.warning("image with %s failed: %s", model, e)
                    last = e
            if url is None:
                raise last or RuntimeError("image failed")
            gmi.download(url, dest)
            meta.write_text(url)
            return i, url

        with ThreadPoolExecutor(4) as ex:
            for done, fut in enumerate([ex.submit(draw, i) for i in want], 1):
                try:
                    i, url = fut.result()
                    assets[i]["image"] = f"img/s{i:03d}.img"
                    urls[i] = url
                except gmi.Cancelled:
                    raise
                except Exception as e:  # one failed picture shouldn't sink the video
                    log.warning("image failed: %s", e)
                check()
                progress("🖼 Visuals", 0.2 + 0.15 * done / len(want), f"{done}/{len(want)} images")

    # ---- 3. motion clips
    mot_model = option("motion", pick["motion"]).model
    mwant = [i for i in motion_scenes(plan, pick) if i in urls]
    if mwant:
        progress("🎞 Motion", 0.35, f"0/{len(mwant)} clips")

        def animate(i: int):
            dest = work / "clips" / f"s{i:03d}.mp4"
            if not dest.exists():
                secs = int(min(10, max(5, math.ceil(timings[i]["dur"] / 1.6))))
                url = gmi.run(mot_model, _motion_payload(mot_model, urls[i], _motion_prompt(scenes[i], cinematic),
                                                         secs, vertical), timeout=1500, poll=6, cancel=cancelled)
                gmi.download(url, dest)
            return i

        with ThreadPoolExecutor(3) as ex:
            for done, fut in enumerate([ex.submit(animate, i) for i in mwant], 1):
                try:
                    i = fut.result()
                    assets[i]["clip"] = f"clips/s{i:03d}.mp4"
                except gmi.Cancelled:
                    raise
                except Exception as e:
                    log.warning("motion clip failed: %s", e)
                check()
                progress("🎞 Motion", 0.35 + 0.1 * done / len(mwant), f"{done}/{len(mwant)} clips")

    ctx = dict(W=fmt.width, H=fmt.height, fps=FPS, fmt=fmt_key, look="cinematic" if cinematic else "editorial",
               total=total, sources=plan.get("sources") or [], date_line=f"{date.today():%B %Y}".upper(),
               brand=config.BRAND_NAME, domain=config.BRAND_DOMAIN, captions=bool(pick.get("captions")))
    files = ["narration.m4a"] + [p for a in assets for p in a.values()]
    manifest = dict(job_id=job_id, title=plan["title"], fmt=fmt_key, ctx=ctx, scenes=scenes, timings=timings,
                    assets=assets, narration="narration.m4a", files=files)
    path = work / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return path


def run_job(job: dict, progress: Progress, cancelled: Callable[[], bool]) -> dict:
    """Prepare assets (0-45%) then render every frame on this computer (45-100%)."""
    from . import renderer
    jid, plan = job["id"], job["plan"]
    man_path = prepare_job(jid, plan, job["fmt"], job["pick"], lambda st, p, d: progress(st, p, d), cancelled)
    man = json.loads(man_path.read_text(encoding="utf-8"))
    work = man_path.parent
    assets = [{k: str(work / v) for k, v in a.items()} for a in man["assets"]]
    progress("🎬 Rendering on this computer", 0.45, "0%")
    safe = "".join(c if c.isalnum() else "_" for c in plan["title"])[:60].strip("_") or "video"
    out = config.OUTPUT_DIR / f"{jid:04d}_{safe}.mp4"
    renderer.render_video(man["scenes"], man["ctx"], man["timings"], assets, work / man["narration"], work, out,
                          lambda p: progress("🎬 Rendering on this computer", 0.45 + 0.53 * p, f"{int(p * 100)}%"),
                          cancelled)
    if cancelled():
        raise gmi.Cancelled()
    thumb = out.with_suffix(".jpg")
    try:
        renderer.render_frame_png(man["scenes"][0], {**man["ctx"], "index": 0, "start": 0}, man["timings"][0],
                                  assets[0], man["timings"][0]["dur"] - 0.2, thumb)
    except Exception as e:
        log.warning("thumbnail failed: %s", e)
    desc = out.with_suffix(".txt")
    lines = [plan["title"], "", plan.get("description", ""), "", "Tags: " + ", ".join(plan.get("tags", [])),
             "Sources: " + "; ".join(plan.get("sources", []))]
    desc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    shutil.rmtree(work / "segments", ignore_errors=True)
    progress("✅ Done", 1.0, "")
    return dict(path=str(out), thumb=str(thumb) if thumb.exists() else None, description=str(desc),
                duration=man["ctx"]["total"])
