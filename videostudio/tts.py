"""Voice-over generation (GMI TTS models or free Edge TTS) -> normalized WAV files."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import wave
from pathlib import Path

from . import gmi
from .config import Option
from .media import FFMPEG

SAMPLE_RATE = 48000
log = logging.getLogger(__name__)

# Used for the whole video if the chosen voice keeps failing (one voice per video, never mixed).
FALLBACK_VOICE = Option("inwf", "Inworld TTS-2 Flash · Ashley (fallback)", "inworld-tts-2-flash", ("Ashley",))
LAST_RESORT_VOICE = Option("edge", "Edge TTS · Andrew (fallback)", "edge-tts", ("en-US-AndrewMultilingualNeural",))


def _gmi_payload(opt: Option, text: str) -> dict:
    voice = opt.extra[0] if opt.extra else None
    if opt.model.startswith("minimax-tts"):
        return {"text": text, "voice_id": voice, "speed": 1.0, "emotion": "auto", "language_boost": "auto",
                "format": "mp3", "audio_sample_rate": "44100", "bitrate": "128000", "channel": "1"}
    if opt.model.startswith("elevenlabs"):
        return {"text": text, "voice_id": voice, "stability": 0.5, "similarity_boost": 0.75,
                "output_format": "mp3_44100_128"}
    if opt.model.startswith("inworld"):
        return {"text": text, "voice_id": voice, "audio_encoding": "MP3", "sample_rate_hertz": 44100}
    return {"text": text}


async def _edge(text: str, voice: str, dest: Path) -> None:
    import edge_tts
    await edge_tts.Communicate(text, voice, rate="+4%").save(str(dest))


def synthesize(text: str, opt: Option, dest_wav: Path, cancel=None) -> Path:
    """Create dest_wav (mono 48 kHz) speaking `text`. Cached: skips if it already exists."""
    if dest_wav.exists() and dest_wav.stat().st_size > 1000:
        return dest_wav
    raw = dest_wav.with_suffix(".mp3")
    if opt.model == "edge-tts":
        for attempt in range(3):
            try:
                asyncio.run(_edge(text, opt.extra[0], raw))
                break
            except Exception:
                if attempt == 2:
                    raise
    else:
        # GMI's TTS providers occasionally stall upstream; resubmit a couple of times before giving up.
        for attempt in range(2):
            try:
                url = gmi.run(opt.model, _gmi_payload(opt, text), timeout=200, poll=2, cancel=cancel)
                gmi.download(url, raw)
                break
            except gmi.Cancelled:
                raise
            except gmi.GMIError as e:
                if attempt == 1:
                    raise
                log.warning("%s attempt %d failed: %s", opt.model, attempt + 1, e)
    to_wav(raw, dest_wav)
    return dest_wav


def to_wav(src: Path, dest: Path) -> None:
    # Trim leading/trailing silence so scene timing is driven by speech.
    af = ("silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05,"
          "areverse,silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.08,areverse")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-af", af, "-ac", "1", "-ar", str(SAMPLE_RATE),
                    "-c:a", "pcm_s16le", str(dest)], check=True)


def wav_duration(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()
