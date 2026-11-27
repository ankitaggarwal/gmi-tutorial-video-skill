"""Drawing primitives for the Editorial look: fonts, rich text with reveal + highlighter, studio mark, icons."""
from __future__ import annotations

import functools
import math
from dataclasses import dataclass

from PIL import ImageDraw, ImageFont

from .config import FONT_DIR

# --------------------------------------------------------------------------- palette
CREAM = (251, 248, 241)
INK = (20, 20, 20)
GHOST = (200, 196, 187)
MUTED = (120, 116, 108)
HIGHLIGHT = (246, 206, 90)
LINE = (214, 209, 199)
LAVENDER = (221, 217, 245)
PEACH = (247, 217, 196)
BUTTER = (250, 229, 160)
CARD = (255, 253, 248)
PASTELS = [BUTTER, LAVENDER, PEACH, (210, 233, 222)]


@dataclass
class Theme:
    bg: tuple = CREAM
    ink: tuple = INK
    ghost: tuple = GHOST
    muted: tuple = MUTED
    line: tuple = LINE
    card: tuple = CARD
    card_line: tuple = (40, 40, 40)
    hl: tuple = HIGHLIGHT
    hl_ink: tuple = INK
    cinematic: bool = False


LIGHT = Theme()
DARK = Theme(bg=(12, 12, 14), ink=(250, 248, 242), ghost=(150, 148, 142), muted=(205, 202, 195),
             line=(110, 108, 104), card=(24, 24, 28), card_line=(235, 232, 225), cinematic=True)


# --------------------------------------------------------------------------- fonts
@functools.lru_cache(maxsize=256)
def font(kind: str, size: int, weight: int = 0) -> ImageFont.FreeTypeFont:
    size = max(8, int(size))
    if kind == "display":  # wide heavy grotesk for headlines
        f = ImageFont.truetype(str(FONT_DIR / "Archivo[wdth,wght].ttf"), size)
        f.set_variation_by_axes([weight or 780, 112])
    elif kind == "body":
        f = ImageFont.truetype(str(FONT_DIR / "Inter[opsz,wght].ttf"), size)
        f.set_variation_by_axes([min(32, max(14, size / 2)), weight or 560])
    elif kind == "mono":
        f = ImageFont.truetype(str(FONT_DIR / ("SpaceMono-Bold.ttf" if weight >= 600 else "SpaceMono-Regular.ttf")), size)
    else:
        raise ValueError(kind)
    return f


def rgba(c: tuple, a: float = 1.0) -> tuple:
    return (c[0], c[1], c[2], max(0, min(255, int(255 * a))))


def lerp(a: tuple, b: tuple, t: float) -> tuple:
    t = max(0.0, min(1.0, t))
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def ease_back(t: float) -> float:
    t = max(0.0, min(1.0, t))
    c = 1.4
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2


# --------------------------------------------------------------------------- text
@dataclass
class _Word:
    text: str
    line: int
    x: float
    w: float
    start: int  # char offset in the source text
    hl: bool = False


class RichText:
    """Word-wrapped text that can be revealed word by word and highlighted with a marker sweep."""

    def __init__(self, text: str, fnt: ImageFont.FreeTypeFont, max_w: float, *, line_gap: float = 1.16,
                 highlight: str | None = None, align: str = "left"):
        self.font, self.align = fnt, align
        self.ascent, self.descent = fnt.getmetrics()
        self.lh = fnt.size * line_gap
        words, pos = [], 0
        for raw in text.split():
            pos = text.find(raw, pos)
            words.append((raw, pos))
            pos += len(raw)
        lines: list[list[tuple[str, int]]] = []
        cur: list[tuple[str, int]] = []
        for w in words:
            trial = " ".join(x[0] for x in cur + [w])
            if cur and fnt.getlength(trial) > max_w:
                lines.append(cur)
                cur = [w]
            else:
                cur.append(w)
        if cur:
            lines.append(cur)
        self.words: list[_Word] = []
        self.line_w: list[float] = []
        for li, line in enumerate(lines):
            for i, (wt, st) in enumerate(line):
                x = fnt.getlength(" ".join(x[0] for x in line[:i]) + " ") if i else 0.0
                self.words.append(_Word(wt, li, x, fnt.getlength(wt), st))
            self.line_w.append(fnt.getlength(" ".join(x[0] for x in line)))
        self.w = max(self.line_w) if self.line_w else 0
        self.h = len(lines) * self.lh if lines else 0
        self.n_lines = len(lines)
        if highlight:
            hs = text.lower().find(highlight.lower())
            if hs >= 0:
                he = hs + len(highlight)
                for wd in self.words:
                    if wd.start < he and wd.start + len(wd.text) > hs:
                        wd.hl = True

    def _ox(self, line: int) -> float:
        if self.align == "center":
            return (self.w - self.line_w[line]) / 2
        return 0.0

    def draw(self, d: ImageDraw.ImageDraw, x: float, y: float, theme: Theme, *, reveal: float = 1.0,
             hl: float = 1.0, alpha: float = 1.0, color: tuple | None = None, ghost: bool = True) -> None:
        """reveal: 0..1 share of words shown in ink (the rest are ghosted, or hidden if ghost=False)."""
        ink = color or theme.ink
        n = len(self.words)
        shown = reveal * n
        # highlighter rectangles (per line, contiguous runs), swept left to right
        if hl > 0:
            runs: list[tuple[float, float, int]] = []
            for wd in self.words:
                if not wd.hl:
                    continue
                x0, x1 = wd.x + self._ox(wd.line), wd.x + wd.w + self._ox(wd.line)
                if runs and runs[-1][2] == wd.line:
                    runs[-1] = (runs[-1][0], x1, wd.line)
                else:
                    runs.append((x0, x1, wd.line))
            total = sum(r[1] - r[0] for r in runs) or 1
            budget = total * ease(hl)
            pad = self.font.size * 0.12
            for x0, x1, li in runs:
                if budget <= 0:
                    break
                seg = min(x1 - x0, budget)
                budget -= seg
                base = y + li * self.lh + self.ascent
                d.rectangle([x + x0 - pad, base - self.ascent * 0.80, x + x0 + seg + pad, base + self.descent * 0.55],
                            fill=rgba(theme.hl, alpha))
        for i, wd in enumerate(self.words):
            k = shown - i
            if k >= 1:
                c, a = (theme.hl_ink if (wd.hl and hl > 0.5) else ink), alpha
            elif k > 0:
                c, a = lerp(theme.ghost, ink, k), alpha if ghost else alpha * k
            else:
                if not ghost:
                    continue
                c, a = theme.ghost, alpha
            d.text((x + wd.x + self._ox(wd.line), y + wd.line * self.lh + self.ascent), wd.text,
                   font=self.font, fill=rgba(c, a), anchor="ls")


def tracked(d: ImageDraw.ImageDraw, xy: tuple, text: str, fnt, fill, tracking: float = 0.14,
            anchor_right: bool = False) -> float:
    """Letter-spaced small caps label. Returns its width."""
    sp = fnt.size * tracking
    width = sum(fnt.getlength(ch) + sp for ch in text) - sp
    x, y = xy
    if anchor_right:
        x -= width
    for ch in text:
        d.text((x, y), ch, font=fnt, fill=fill, anchor="lm")
        x += fnt.getlength(ch) + sp
    return width


def fit_font(kind: str, text: str, max_w: float, max_lines: int, start: int, weight: int = 0, min_size: int = 26):
    size = start
    while size > min_size:
        rt = RichText(text, font(kind, size, weight), max_w)
        if rt.n_lines <= max_lines:
            return font(kind, size, weight)
        size = int(size * 0.92)
    return font(kind, min_size, weight)


# --------------------------------------------------------------------------- marks
def logo(d: ImageDraw.ImageDraw, x: float, cy: float, s: float, fill) -> float:
    """Neutral studio mark: a rounded square with a play triangle. Returns width drawn."""
    lw = max(2, int(s * 0.09))
    h = s * 0.95
    d.rounded_rectangle([x, cy - h / 2, x + h, cy + h / 2], radius=h * 0.26, outline=fill, width=lw)
    tw = h * 0.36
    tx = x + h / 2 - tw * 0.38
    d.polygon([(tx, cy - tw * 0.58), (tx, cy + tw * 0.58), (tx + tw, cy)], fill=fill)
    return h + s * 0.15


def shape(d: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, s: float, fill=BUTTER, line=(40, 40, 40),
          a: float = 1.0):
    """Simple outlined pastel shape (circle / square / diamond) for placeholder art."""
    lw = max(2, int(s * 0.03))
    r = s / 2
    if kind == "circle":
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=rgba(fill, a), outline=rgba(line, a), width=lw)
    elif kind == "square":
        d.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=s * 0.18, fill=rgba(fill, a),
                            outline=rgba(line, a), width=lw)
    else:
        d.polygon([(cx, cy - r * 1.15), (cx + r * 1.15, cy), (cx, cy + r * 1.15), (cx - r * 1.15, cy)],
                  fill=rgba(fill, a), outline=rgba(line, a), width=lw)


def arrow(d: ImageDraw.ImageDraw, p0: tuple, p1: tuple, fill, width: int = 3, head: float = 14):
    d.line([p0, p1], fill=fill, width=width)
    ang = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    for da in (2.6, -2.6):
        d.line([p1, (p1[0] + head * math.cos(ang + da), p1[1] + head * math.sin(ang + da))], fill=fill, width=width)
