"""Background music: a built-in instrumental generator (free, made locally), mixed under the narration
with automatic ducking."""
from __future__ import annotations


import numpy as np


SR = 48000
MOODS = ("calm", "upbeat", "serious", "playful", "dramatic")

# mood -> (bpm, chord progression as MIDI notes, plucked arpeggio?, pad brightness)
_STYLES = {
    "calm": (72, [[48, 55, 64, 71], [45, 52, 60, 67], [41, 48, 57, 64], [43, 50, 59, 62]], True, 0.35),
    "upbeat": (104, [[48, 55, 64, 67], [43, 50, 59, 62], [45, 52, 60, 64], [41, 48, 57, 60]], True, 0.55),
    "serious": (66, [[45, 52, 57, 60], [41, 48, 53, 57], [43, 50, 55, 59], [40, 47, 52, 55]], False, 0.25),
    "playful": (112, [[48, 55, 60, 64], [41, 48, 57, 60], [43, 50, 55, 59], [48, 55, 60, 64]], True, 0.6),
    "dramatic": (60, [[38, 45, 50, 53], [34, 41, 46, 50], [36, 43, 48, 52], [33, 40, 45, 48]], False, 0.3),
}


def _hz(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def builtin(mood: str, seconds: float) -> np.ndarray:
    """Soft pad chords (+ gentle plucked arpeggio for brighter moods). Mono float32 in [-1, 1]."""
    bpm, chords, pluck, bright = _STYLES.get(mood, _STYLES["calm"])
    beat = 60 / bpm
    bar = beat * 4
    n = int((seconds + 1) * SR)
    out = np.zeros(n, dtype=np.float32)
    t_bar = np.arange(int(bar * SR)) / SR
    env = np.minimum(1, t_bar / 0.8) * np.minimum(1, (bar - t_bar) / 0.8)  # slow swell per chord
    rng = np.random.default_rng(7)
    k = 0
    while k * bar < seconds + 1:
        chord = chords[k % len(chords)]
        start = int(k * bar * SR)
        seg = np.zeros_like(t_bar)
        for note in chord:
            f = _hz(note)
            for det in (-0.12, 0.12):  # slight detune = warmth
                ph = rng.uniform(0, 6.28)
                seg += np.sin(2 * np.pi * f * (1 + det / 100) * t_bar + ph)
                seg += bright * 0.3 * np.sin(2 * np.pi * 2 * f * t_bar + ph)
        seg *= env / (len(chord) * 2.6)
        # bass note an octave down
        seg += 0.35 * np.sin(2 * np.pi * _hz(chord[0] - 12) * t_bar) * env
        if pluck:
            arp = chord[1:] + [chord[1] + 12]
            for i in range(8):
                t0 = i * beat / 2
                if t0 >= bar:
                    break
                note = arp[i % len(arp)] + 12
                tt = t_bar[int(t0 * SR):] - t0
                p = np.sin(2 * np.pi * _hz(note) * tt) * np.exp(-tt * 5.5) * 0.22
                seg[int(t0 * SR):] += p[: len(seg) - int(t0 * SR)]
        end = min(n, start + len(seg))
        out[start:end] += seg[: end - start].astype(np.float32)
        k += 1
    # gentle smoothing (cheap low-pass) and normalize
    kernel = np.ones(24, dtype=np.float32) / 24
    out = np.convolve(out, kernel, mode="same")
    out /= max(1e-6, float(np.max(np.abs(out))))
    return out[: int(seconds * SR)]


def mix_under(voice: np.ndarray, music: np.ndarray, level_db: float = -21, duck_db: float = -9) -> np.ndarray:
    """Return voice + music, with music ducked while someone is speaking and faded in/out."""
    n = len(voice)
    m = np.zeros(n, dtype=np.float32)
    m[: min(n, len(music))] = music[:n]
    # speech envelope: rectify, smooth over ~120 ms
    win = int(0.12 * SR)
    env = np.convolve(np.abs(voice), np.ones(win, dtype=np.float32) / win, mode="same")
    speaking = np.clip(env / 0.02, 0, 1)
    # smooth the gain changes (~300 ms) so ducking breathes instead of pumping
    gwin = int(0.3 * SR)
    speaking = np.convolve(speaking, np.ones(gwin, dtype=np.float32) / gwin, mode="same")
    gain = 10 ** (level_db / 20) * 10 ** (duck_db * speaking / 20)
    fi, fo = int(1.0 * SR), int(2.5 * SR)
    gain[:fi] *= np.linspace(0, 1, min(fi, n), dtype=np.float32)
    gain[-fo:] *= np.linspace(1, 0, min(fo, n), dtype=np.float32)
    return voice + m * gain.astype(np.float32)
