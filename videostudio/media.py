"""ffmpeg helpers: encoder choice, narration track assembly, clip frame reading."""
from __future__ import annotations

import functools
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # pragma: no cover - fall back to a system ffmpeg
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@functools.lru_cache(maxsize=1)
def has_nvenc() -> bool:
    try:
        r = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=256x256:d=0.2",
                            "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True, timeout=60,
                           creationflags=NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


def video_encoder_args(kbps: int) -> list[str]:
    if has_nvenc():
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "23",
                "-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * 1.6)}k", "-bufsize", f"{kbps * 2}k"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-maxrate", f"{int(kbps * 1.6)}k", "-bufsize", f"{kbps * 2}k"]


def build_track(parts: list[tuple[float, Path]], total: float, dest: Path, rate: int = 48000,
                music: np.ndarray | None = None) -> Path:
    """Place each WAV at its start time (seconds) on a silent track of `total` seconds, optionally over music."""
    track = np.zeros(int(total * rate) + rate, dtype=np.float32)
    for start, path in parts:
        with wave.open(str(path)) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        i = int(start * rate)
        n = min(len(pcm), len(track) - i)
        if n > 0:
            track[i:i + n] += pcm[:n]
    if music is not None:
        from .music import mix_under
        track = mix_under(track, music)
    peak = float(np.max(np.abs(track))) or 1.0
    track *= min(1.0, 0.95 / peak)
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((track * 32767).astype(np.int16).tobytes())
    return dest


def probe_duration(path: Path) -> float:
    r = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True, creationflags=NO_WINDOW)
    for line in r.stderr.splitlines():
        line = line.strip()
        if line.startswith("Duration:"):
            h, m, s = line.split(",")[0].split()[1].split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
    return 0.0


class ClipReader:
    """Streams an AI-generated clip frame by frame, resized to cover (w, h).

    The clip is slowed down (up to 2.5x) to fill `duration`; after that the last frame holds."""

    def __init__(self, path: Path, w: int, h: int, fps: int, duration: float):
        self.w, self.h = w, h
        clip_len = probe_duration(path) or duration
        stretch = max(1.0, min(2.5, duration / clip_len))
        vf = (f"setpts={stretch:.3f}*PTS,fps={fps},"
              f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}")
        self.proc = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(path), "-vf", vf, "-an", "-f", "rawvideo",
                                      "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, creationflags=NO_WINDOW)
        self.size = w * h * 3
        self.last: np.ndarray | None = None
        self.read = 0

    def frame(self, i: int) -> np.ndarray:
        while self.read <= i and self.proc.stdout is not None:
            buf = self.proc.stdout.read(self.size)
            if len(buf) < self.size:
                self.close()
                break
            self.last = np.frombuffer(buf, dtype=np.uint8).reshape(self.h, self.w, 3)
            self.read += 1
        if self.last is None:
            raise RuntimeError("clip produced no frames")
        return self.last

    def close(self) -> None:
        if self.proc.stdout:
            self.proc.stdout.close()
            self.proc.stdout = None
        try:
            self.proc.kill()
        except Exception:
            pass
