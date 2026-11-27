"""Settings, paths and the catalog of models the plugin can offer."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent  # engine dir: fonts, prompts
# Per-user home for keys, queue, work files (outside the plugin dir, which is replaced on updates)
HOME = Path(os.getenv("VSTUDIO_HOME") or Path.home() / ".video-studio")
load_dotenv(HOME / ".env")
load_dotenv(ROOT / ".env")  # dev checkout

DATA_DIR = HOME
JOBS_DIR = HOME / "jobs"
LOG_DIR = HOME / "logs"
OUTPUT_DIR = Path(os.getenv("VSTUDIO_OUTPUT_DIR") or Path.home() / "VideoStudio")
FONT_DIR = ROOT / "assets" / "fonts"
DB_PATH = HOME / "queue.sqlite3"
for _d in (HOME, JOBS_DIR, OUTPUT_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

GMI_API_KEY = os.getenv("GMI_API_KEY", "").strip()
BRAINTRUST_API_KEY = os.getenv("BRAINTRUST_API_KEY", "").strip()
BT_PROJECT = os.getenv("BRAINTRUST_PROJECT", "Video Studio")
PLANNER_PROMPT_VERSION = os.getenv("PLANNER_PROMPT_VERSION", "").strip() or None
BRAND_NAME = os.getenv("BRAND_NAME", "Video Studio")  # shown in each frame's header
BRAND_DOMAIN = os.getenv("BRAND_DOMAIN", "")  # optional website shown top-right / on the end card

GMI_LLM_BASE = "https://api.gmi-serving.com/v1"
GMI_MEDIA_BASE = "https://console.gmicloud.ai/api/v1/ie/requestqueue/apikey"

FPS = 30
MAX_OUTPUT_BYTES = 48 * 1024 * 1024  # keeps videos easy to share (chat apps and email have size limits)


# --------------------------------------------------------------------------- formats
@dataclass(frozen=True)
class Format:
    key: str
    label: str
    width: int
    height: int
    target_seconds: int
    min_scenes: int
    max_scenes: int
    series: str  # label printed in the header, e.g. "QUESTION BRIEF"


FORMATS = {
    "question": Format("question", "❓ Question Brief · ~90s · 16:9", 1920, 1080, 85, 8, 12, "QUESTION BRIEF"),
    "explainer": Format("explainer", "📘 Explainer · ~4 min · 16:9", 1920, 1080, 240, 15, 24, "EXPLAINER"),
    "short": Format("short", "📱 Vertical Short · ~50s · 9:16", 1080, 1920, 50, 6, 9, "SHORTS"),
}


# --------------------------------------------------------------------------- models
@dataclass(frozen=True)
class Option:
    key: str      # short id used in callback data
    label: str    # button text
    model: str    # provider model id ("" = none / local)
    extra: tuple = ()  # provider specific (voice id, etc.)
    cost: str = ""


LLMS = [
    Option("ds4f", "DeepSeek V4 Flash (fastest)", "deepseek-ai/DeepSeek-V4-Flash"),
    Option("gem38", "Gemini 3.8 Flash", "google/gemini-3.8-flash"),
    Option("gpt6", "GPT-6 Sol", "openai/gpt-6-sol"),
    Option("qwen", "Qwen 3.8 Max", "Qwen/Qwen3.8-Max"),
    Option("kimi", "Kimi K3", "moonshotai/kimi-k3"),
    Option("glm", "GLM-5.3", "zai-org/GLM-5.3"),
    Option("mm3", "MiniMax M3", "MiniMaxAI/MiniMax-M3"),
]

IMAGES = [
    Option("none", "No AI images (designed slides only)", "", cost="free"),
    Option("seed", "Seedream 5.0 Lite (unstable today)", "seedream-5.0-lite", cost="$0.035/img"),
    Option("gfll", "Gemini 3.1 Flash Lite Image", "gemini-3.1-flash-lite-image", cost="≈$0.04/img"),
    Option("gfl", "Gemini 3.1 Flash Image", "gemini-3.1-flash-image", cost="$0.067/img"),
    Option("gpro", "Gemini 3 Pro Image", "gemini-3-pro-image", cost="$0.134/img"),
    Option("gpt2", "GPT Image 2", "gpt-image-2", cost="$0.063/img"),
]

VOICES = [
    Option("inw", "Inworld TTS-2 · Ashley", "inworld-tts-2", ("Ashley",), "≈$0.03/1k chars"),
    Option("inwm", "Inworld TTS-2 · Dennis", "inworld-tts-2", ("Dennis",), "≈$0.03/1k chars"),
    Option("inwf", "Inworld TTS-2 Flash · Ashley", "inworld-tts-2-flash", ("Ashley",), "≈$0.015/1k chars"),
    Option("inwfm", "Inworld TTS-2 Flash · Dennis", "inworld-tts-2-flash", ("Dennis",), "≈$0.015/1k chars"),
    Option("inmx", "Inworld 1.5 Max · Ashley", "inworld-tts-1.5-max", ("Ashley",)),
    Option("mmt", "MiniMax 2.8 Turbo · Narrator (slow today)", "minimax-tts-speech-2.8-turbo", ("English_expressive_narrator",), "$0.06/1k chars"),
    Option("mmh", "MiniMax 2.8 HD · Narrator (slow today)", "minimax-tts-speech-2.8-hd", ("English_expressive_narrator",), "$0.10/1k chars"),
    Option("edge", "Edge TTS · Andrew (free)", "edge-tts", ("en-US-AndrewMultilingualNeural",), "free"),
    Option("edgew", "Edge TTS · Ava (free)", "edge-tts", ("en-US-AvaMultilingualNeural",), "free"),
]

MOTIONS = [
    Option("none", "No AI motion (local camera moves)", "", cost="free"),
    Option("ltx", "LTX-2 Fast (16:9 only)", "ltx-2-fast-image-to-video", cost="$0.04/s"),
    Option("kling", "Kling 3.0 Turbo", "kling-3.0-turbo-i2v", cost="$0.112/s"),
    Option("wan", "Wan 2.7", "wan2.7-i2v", cost="≈$0.10/s"),
]

LOOKS = [
    Option("ed", "Editorial (warm paper, bold type, highlighter, line-art)", "editorial"),
    Option("cine", "Cinematic (full-screen AI imagery)", "cinematic"),
]

MUSICS = [
    Option("none", "No music", ""),
    Option("builtin", "Built-in instrumental (free, made on your computer)", "builtin", cost="free"),
]

CATALOG = {"llm": LLMS, "image": IMAGES, "voice": VOICES, "motion": MOTIONS, "look": LOOKS, "music": MUSICS}
CATALOG_TITLES = {"llm": "🧠 Script LLM", "image": "🖼 Image model", "voice": "🎙 Voice",
                  "motion": "🎞 Motion (image→video)", "look": "🎨 Look", "music": "🎵 Music"}

PRESETS = {
    "fast": ("⚡ Fast & cheap", dict(llm="ds4f", image="gfl", voice="inwf", motion="none", look="ed")),
    "balanced": ("⚖️ Balanced (recommended)", dict(llm="gem38", image="gfl", voice="inw", motion="none", look="ed")),
    "premium": ("💎 Premium", dict(llm="gpt6", image="gpro", voice="inwm", motion="kling", look="ed")),
    "cinematic": ("🎬 Cinematic", dict(llm="gem38", image="gfl", voice="inwm", motion="none", look="cine")),
    "free": ("🆓 Almost free", dict(llm="ds4f", image="none", voice="edge", motion="none", look="ed")),
}
DEFAULT_PICK = PRESETS["balanced"][1]
# Asked separately for every video (not part of the model packs)
EXTRA_DEFAULTS = {"music": "none", "captions": False}


def option(kind: str, key: str) -> Option:
    for o in CATALOG[kind]:
        if o.key == key:
            return o
    default = DEFAULT_PICK.get(kind, EXTRA_DEFAULTS.get(kind))
    return next(o for o in CATALOG[kind] if o.key == default)


def describe_pick(pick: dict) -> str:
    lines = [f"{CATALOG_TITLES[k]}: {option(k, pick[k]).label}" for k in ("llm", "image", "voice", "motion", "look")]
    if "music" in pick:
        lines.append(f"{CATALOG_TITLES['music']}: {option('music', pick['music']).label}")
    if "captions" in pick:
        lines.append(f"💬 Captions: {'on' if pick['captions'] else 'off'}")
    return "\n".join(lines)
