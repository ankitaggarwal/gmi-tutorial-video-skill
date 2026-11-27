"""Per-scene frame renderers. Each scene draws itself at local time t (seconds)."""
from __future__ import annotations

import re

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import design as D
from .design import RichText, ease, ease_back, font, rgba



def header_label(ctx: dict) -> str:
    brand = (ctx.get("brand") or "Video Studio").upper()
    series = {"question": "QUESTION BRIEF", "explainer": "EXPLAINER", "short": "SHORTS"}.get(ctx["fmt"], "")
    return f"{brand} · {series}" if series else brand


class Scene:
    def __init__(self, data: dict, ctx: dict, timing: dict, assets: dict):
        self.s, self.ctx, self.assets = data, ctx, assets
        self.W, self.H = ctx["W"], ctx["H"]
        self.vertical = self.H > self.W
        self.fps = ctx["fps"]
        self.dur, self.lead, self.speech = timing["dur"], timing["lead"], timing["speech"]
        self.cine = ctx["look"] == "cinematic"
        self.theme = D.DARK if self.cine else D.LIGHT
        self.u = self.W / 1920 if not self.vertical else 1.0  # scale unit
        self.M = int(160 * self.u) if not self.vertical else 90
        self.cw = self.W - 2 * self.M
        self.layout = data["layout"]
        self.narr = data["narration"].lower()
        self._bg_img: Image.Image | None = None
        self._clip = None
        self._prepare_background()
        self._base = self._make_base()
        getattr(self, f"_build_{self.layout}", self._build_statement)()
        self._captions = self._build_captions() if ctx.get("captions") and self.layout != "hook" else None

    # ------------------------------------------------------------------ timing helpers
    def spoken_at(self, phrase: str, default: float) -> float:
        """Approximate time (s) the narration reaches `phrase`."""
        if not phrase or not self.narr:
            return default
        for w in re.findall(r"[a-z0-9$%][a-z0-9$%.,'-]*", phrase.lower()):
            w = w.strip(".,'")
            if len(w) < 3 and not w.isdigit():
                continue
            pos = self.narr.find(w)
            if pos >= 0:
                return self.lead + self.speech * pos / max(1, len(self.narr))
        return default

    def reveal_window(self, share: float = 0.5, min_len: float = 0.8, max_len: float = 3.2):
        start = max(0.05, self.lead * 0.4)
        return start, start + max(min_len, min(max_len, self.speech * share))

    @staticmethod
    def prog(t: float, a: float, b: float) -> float:
        return 0.0 if t <= a else 1.0 if t >= b else (t - a) / (b - a)

    # ------------------------------------------------------------------ background
    def _prepare_background(self):
        img_path = self.assets.get("image")
        clip_path = self.assets.get("clip")
        if self.cine:
            if clip_path:
                from .media import ClipReader
                self._clip = ClipReader(clip_path, self.W, self.H, self.fps, self.dur)
                yy = np.linspace(0, 1, self.H, dtype=np.float32)[:, None, None]
                self._scrim = 0.62 - 0.30 * yy  # darker towards the bottom where text sits
            elif img_path:
                im = Image.open(img_path).convert("RGB")
                self._bg_img = self._cover(im, int(self.W * 1.12), int(self.H * 1.12))
                self._bg_img = self._darken(self._bg_img)
        else:
            if img_path:
                self._illus = Image.open(img_path).convert("RGB")
            if clip_path:
                self._illus_clip_path = clip_path

    @staticmethod
    def _cover(im: Image.Image, w: int, h: int) -> Image.Image:
        s = max(w / im.width, h / im.height)
        im = im.resize((max(w, int(im.width * s + 0.5)), max(h, int(im.height * s + 0.5))), Image.LANCZOS)
        x, y = (im.width - w) // 2, (im.height - h) // 2
        return im.crop((x, y, x + w, y + h))

    def _darken(self, im: Image.Image) -> Image.Image:
        a = np.asarray(im).astype(np.float32)
        yy = np.linspace(0, 1, im.height, dtype=np.float32)[:, None, None]
        a *= (0.62 - 0.30 * yy)  # darker towards the bottom where text sits
        return Image.fromarray(a.clip(0, 255).astype(np.uint8))

    def _kenburns(self, src: Image.Image, w: int, h: int, t: float, zoom: float = 0.08) -> Image.Image:
        p = t / max(self.dur, 0.1)
        z = 1 + zoom * p if self.ctx["index"] % 2 == 0 else 1 + zoom * (1 - p)
        cw, ch = src.width / z / 1.0, src.height / z / 1.0
        cw, ch = min(src.width, cw), min(src.height, ch)
        drift = (p - 0.5) * 0.04 * (1 if self.ctx["index"] % 3 else -1)
        # keep the crop window inside the picture (drift must never push it past an edge)
        cx = min(max(src.width / 2 + drift * src.width, cw / 2), src.width - cw / 2)
        cy = src.height / 2
        box = (max(0.0, cx - cw / 2), max(0.0, cy - ch / 2), min(src.width, cx + cw / 2), min(src.height, cy + ch / 2))
        return src.resize((w, h), Image.BILINEAR, box=box)

    def _make_base(self) -> Image.Image | None:
        if self.cine:
            return None
        base = Image.new("RGB", (self.W, self.H), self.theme.bg)
        self._draw_chrome(ImageDraw.Draw(base, "RGBA"))
        return base

    def _draw_chrome(self, d: ImageDraw.ImageDraw):
        if self.layout == "hook":  # full-bleed opening, no header
            return
        th = self.theme
        hy = 72 * self.u if not self.vertical else 110
        x0 = 63 * self.u if not self.vertical else 60
        lw = D.logo(d, x0, hy, 26 * (self.u if not self.vertical else 1.1), rgba(th.ink, 0.9))
        mono = font("mono", int(20 * (self.u if not self.vertical else 1.15)), 700)
        label = header_label(self.ctx)
        if self.ctx.get("episode"):
            label += f" · {self.ctx['episode']}"
        D.tracked(d, (x0 + lw + 14, hy), label, mono, rgba(th.ink, 0.85))
        domain = self.ctx.get("domain") or ""
        right = self.s.get("section") or domain.lower()
        D.tracked(d, (self.W - x0, hy), right,
                  font("mono", mono.size, 400), rgba(th.muted, 1), anchor_right=True)
        if self.s.get("section") and domain:
            D.tracked(d, (self.W - x0, self.H - 32 * (self.u if not self.vertical else 1.3)), domain,
                      font("mono", int(mono.size * 0.85), 400), rgba(th.muted, 0.8), anchor_right=True)

    def _progress(self, d: ImageDraw.ImageDraw, t: float):
        th = self.theme
        y = self.H - (61 * self.u if not self.vertical else 150)
        x0, x1 = 63 * self.u if not self.vertical else 60, self.W - (63 * self.u if not self.vertical else 60)
        p = (self.ctx["start"] + t) / max(self.ctx["total"], 0.1)
        xp = x0 + (x1 - x0) * min(1, p)
        d.line([x0, y, x1, y], fill=rgba(th.line, 0.9), width=2)
        d.line([x0, y, xp, y], fill=rgba(th.ink, 0.9), width=3)
        r = 6 * (self.u if not self.vertical else 1.2)
        d.ellipse([xp - r, y - r, xp + r, y + r], fill=rgba(th.ink, 1))

    # ------------------------------------------------------------------ frame
    def frame(self, i: int) -> bytes:
        t = i / self.fps
        if self.cine:
            if self._clip is not None:
                arr = self._clip.frame(i).astype(np.float32) * self._scrim
                img = Image.fromarray(arr.astype(np.uint8))
            elif self._bg_img is not None:
                img = self._kenburns(self._bg_img, self.W, self.H, t, zoom=0.10)
            else:
                img = Image.new("RGB", (self.W, self.H), self.theme.bg)
            d = ImageDraw.Draw(img, "RGBA")
            self._draw_chrome(d)
        else:
            img = self._base.copy()
            d = ImageDraw.Draw(img, "RGBA")
        getattr(self, f"_draw_{self.layout}", self._draw_statement)(img, d, t)
        if self._captions:
            self._draw_captions(d, t)
        self._progress(d, t)
        return img.tobytes()

    def close(self):
        if self._clip is not None:
            self._clip.close()
        if getattr(self, "_illus_reader", None) is not None:
            self._illus_reader.close()

    # ------------------------------------------------------------------ shared pieces
    def _kicker(self, d, x, y, text, a=1.0):
        if text:
            D.tracked(d, (x, y), text, font("mono", int(24 * self.su), 700), rgba(self.theme.ink, 0.88 * a))

    @property
    def su(self) -> float:  # text scale
        return self.u if not self.vertical else 1.0

    def _col_top(self, content_h: float) -> float:
        if self.vertical:
            return max(300, (self.H - content_h) / 2 - 60)
        if self.cine:
            return max(240 * self.u, self.H - 190 * self.u - content_h)
        return 240 * self.u

    def _side_note(self):
        sn = self.s.get("side_note")
        if not isinstance(sn, dict) or not (sn.get("text") or sn.get("label")):
            return None
        w = 400 * self.su if not self.vertical else self.cw
        body = RichText(str(sn.get("text", "")), font("body", int(32 * self.su), 500), w - 60 * self.su)
        return dict(label=str(sn.get("label", "")).upper()[:28], body=body, w=w,
                    h=body.h + 110 * self.su, t=self.spoken_at(str(sn.get("text", "")), self.lead + self.speech * 0.55))

    def _draw_side_note(self, d, sn, x, y, t):
        if not sn:
            return
        a = ease(self.prog(t, sn["t"], sn["t"] + 0.5))
        if a <= 0:
            return
        th = self.theme
        y += (1 - a) * 20
        d.rounded_rectangle([x, y, x + sn["w"], y + sn["h"]], radius=14 * self.su, fill=rgba(th.card, 0.96 * a),
                            outline=rgba(th.card_line, a), width=2)
        D.tracked(d, (x + 30 * self.su, y + 42 * self.su), sn["label"], font("mono", int(20 * self.su), 700),
                  rgba(th.ink, a))
        sn["body"].draw(d, x + 30 * self.su, y + 72 * self.su, th, alpha=a)

    # ------------------------------------------------------------------ cover / statement / question / quote
    def _build_statement(self, big: bool = False):
        s = self.s
        sn = self._side_note()
        self.sn = sn
        max_w = self.cw * (0.78 if big else 0.82) if not self.vertical else self.cw
        if sn and not self.vertical:
            max_w = self.cw - sn["w"] - 90 * self.su
        size = (96 if big else 80) * self.su
        if self.vertical:
            size = 84 if big else 74
        f = D.fit_font("display", s.get("headline", ""), max_w, 5 if big else 4, int(size))
        self.head = RichText(s.get("headline", ""), f, max_w, highlight=s.get("highlight"), line_gap=1.12)
        sub = s.get("subtext", "")
        if self.layout == "cover" and not sub:
            sub = ""
        self.sub = RichText(sub, font("body", int(38 * self.su), 500), max_w) if sub else None
        self.kick = s.get("kicker") or (header_label(self.ctx).split(" · ")[-1] if self.layout == "cover" else "")
        h = 60 * self.su + self.head.h + ((self.sub.h + 40 * self.su) if self.sub else 0)
        if self.layout == "cover":
            h += 70 * self.su
        if sn and self.vertical:
            h += sn["h"] + 60
        self.top = self._col_top(h)
        share = 0.75 if self.layout == "cover" else 0.5
        self.r0, self.r1 = self.reveal_window(share, max_len=5.5 if self.layout == "cover" else 3.4)
        hl_phrase = s.get("highlight", "")
        self.h0 = max(self.r1, self.spoken_at(hl_phrase, self.r1)) if hl_phrase else self.r1
        self.sub_t = self.spoken_at(sub, self.r1 + 0.3) if sub else 0

    _build_cover = lambda self: self._build_statement(big=True)
    _build_question = lambda self: self._build_statement(big=True)

    def _draw_statement(self, img, d, t):
        th = self.theme
        x, y = self.M, self.top
        self._kicker(d, x, y, self.kick, ease(self.prog(t, 0, 0.4)))
        y += 60 * self.su
        self.head.draw(d, x, y, th, reveal=self.prog(t, self.r0, self.r1), hl=self.prog(t, self.h0, self.h0 + 0.5))
        y += self.head.h
        if self.sub:
            a = ease(self.prog(t, self.sub_t, self.sub_t + 0.5))
            y += 40 * self.su
            self.sub.draw(d, x, y + (1 - a) * 14, th, alpha=a, color=th.muted)
            y += self.sub.h
        if self.layout == "cover":
            when = self.ctx.get("date_line", "")
            D.tracked(d, (x, y + 70 * self.su), when, font("mono", int(22 * self.su), 400),
                      rgba(th.muted, ease(self.prog(t, 0.3, 0.9))))
        if self.sn:
            if self.vertical:
                self._draw_side_note(d, self.sn, x, y + 60, t)
            else:
                self._draw_side_note(d, self.sn, self.W - self.M - self.sn["w"], self.top + 40 * self.su, t)

    _draw_cover = _draw_statement
    _draw_question = _draw_statement

    def _build_quote(self):
        s = dict(self.s)
        self.s = s
        s["headline"] = f"“{s['quote'].strip(chr(34) + chr(8220) + chr(8221))}”"
        self._build_statement()

    _draw_quote = _draw_statement

    # ------------------------------------------------------------------ big number
    def _build_big_number(self):
        s = self.s
        self.sn = self._side_note()
        size = int((250 if not self.vertical else 230) * self.su)
        self.num_txt = s["number"]
        f = font("display", size, 820)
        while f.getlength(self.num_txt) > (self.cw * 0.62 if not self.vertical else self.cw) and size > 90:
            size = int(size * 0.9)
            f = font("display", size, 820)
        self.num_font = f
        m = re.match(r"^([^\d]*)([\d][\d,]*\.?\d*)(.*)$", self.num_txt)
        self.num_parts = m.groups() if m else None
        cap_w = self.cw * 0.55 if not self.vertical else self.cw
        cap = s.get("number_caption") or s.get("subtext") or ""
        self.cap = RichText(cap, font("body", int(42 * self.su), 560), cap_w) if cap else None
        self.kick = s.get("kicker", "")
        h = 60 * self.su + size * 1.05 + (self.cap.h + 30 * self.su if self.cap else 0)
        if self.sn and self.vertical:
            h += self.sn["h"] + 60
        self.top = self._col_top(h)
        self.n0 = max(0.1, min(self.spoken_at(self.num_txt, self.lead), self.lead + self.speech * 0.6))
        self.cap_t = self.n0 + 0.6

    def _num_at(self, p: float) -> str:
        if not self.num_parts or p >= 1:
            return self.num_txt
        pre, digits, post = self.num_parts
        dec = len(digits.split(".")[1]) if "." in digits else 0
        val = float(digits.replace(",", "")) * ease(p)
        s = f"{val:,.{dec}f}" if "," in digits else f"{val:.{dec}f}"
        return f"{pre}{s}{post}"

    def _draw_big_number(self, img, d, t):
        th = self.theme
        x, y = self.M, self.top
        self._kicker(d, x, y, self.kick, ease(self.prog(t, 0, 0.4)))
        y += 60 * self.su
        p = self.prog(t, self.n0, self.n0 + 0.9)
        if p > 0:
            f = self.num_font
            full_w = f.getlength(self.num_txt)
            asc, desc = f.getmetrics()
            hl = ease(self.prog(t, self.n0 + 0.5, self.n0 + 1.0))
            if hl > 0:
                pad = f.size * 0.05
                d.rectangle([x - pad, y + asc * 0.22, x - pad + (full_w + 2 * pad) * hl, y + asc + desc * 0.2],
                            fill=rgba(th.hl, 1))
            col = th.hl_ink if hl > 0.6 else th.ink
            d.text((x, y + asc), self._num_at(p), font=f, fill=rgba(col, ease(p * 3)), anchor="ls")
        y += self.num_font.size * 1.05
        if self.cap:
            a = ease(self.prog(t, self.cap_t, self.cap_t + 0.5))
            self.cap.draw(d, x, y + 30 * self.su + (1 - a) * 12, th, alpha=a)
            y += self.cap.h + 30 * self.su
        if self.sn:
            if self.vertical:
                self._draw_side_note(d, self.sn, x, y + 60, t)
            else:
                self._draw_side_note(d, self.sn, self.W - self.M - self.sn["w"], self.top + 40 * self.su, t)

    # ------------------------------------------------------------------ list
    def _build_list(self):
        items = self.s["items"][:6]
        size = int((54 if len(items) <= 4 else 46) * self.su)
        w = self.cw * 0.85 if not self.vertical else self.cw
        self.items = [RichText(it, font("body", size, 620), w) for it in items]
        self.gap = size * 0.42
        self.kick = self.s.get("kicker") or self.s.get("headline", "").upper()[:40]
        h = 60 * self.su + sum(i.h + self.gap for i in self.items)
        self.top = self._col_top(h)
        times, last = [], 0.0
        n = len(items)
        for k, it in enumerate(items):
            default = self.lead + self.speech * (0.08 + 0.8 * k / max(1, n))
            tt = self.spoken_at(it, default) if k else min(default, self.spoken_at(it, default))
            tt = max(tt, last + 0.35)
            times.append(tt)
            last = tt
        self.item_t = times

    def _draw_list(self, img, d, t):
        th = self.theme
        x, y = self.M, self.top
        self._kicker(d, x, y, self.kick, ease(self.prog(t, 0, 0.4)))
        y += 60 * self.su
        for it, tt in zip(self.items, self.item_t):
            a = ease(self.prog(t, tt, tt + 0.45))
            if a > 0:
                it.draw(d, x - (1 - a) * 30, y, th, alpha=a)
            y += it.h + self.gap

    # ------------------------------------------------------------------ illustration
    def _build_illustration(self):
        s = self.s
        size = int((60 if not self.vertical else 64) * self.su)
        tw = self.cw * 0.9
        self.title = RichText(s.get("headline", ""), D.fit_font("display", s.get("headline", ""), tw, 2, size),
                              tw, highlight=s.get("highlight"), align="center")
        self.title_y = (150 * self.u) if not self.vertical else 330
        if self.cine:
            self.title_y = self.H - (230 * self.u if not self.vertical else 420) - self.title.h
        self.r0, self.r1 = self.reveal_window(0.3, max_len=2.0)
        top = self.title_y + self.title.h + 50 * self.su
        bottom = self.H - (130 * self.u if not self.vertical else 280)
        box_w, box_h = self.cw, bottom - top
        illus = getattr(self, "_illus", None)
        aspect = (illus.width / illus.height) if illus is not None else (16 / 9 if not self.vertical else 4 / 5)
        w = min(box_w, box_h * aspect)
        h = w / aspect
        self.ibox = (int((self.W - w) / 2), int(top + (box_h - h) / 2), int(w), int(h))
        self._illus_reader = None
        if getattr(self, "_illus_clip_path", None):
            from .media import ClipReader
            self._illus_reader = ClipReader(self._illus_clip_path, self.ibox[2], self.ibox[3], self.fps, self.dur)
        elif illus is not None:
            self._illus_src = self._cover(illus, int(self.ibox[2] * 1.1), int(self.ibox[3] * 1.1))
        self._mask = Image.new("L", self.ibox[2:], 0)
        ImageDraw.Draw(self._mask).rounded_rectangle([0, 0, self.ibox[2] - 1, self.ibox[3] - 1],
                                                     radius=int(18 * self.su), fill=255)

    def _draw_illustration(self, img, d, t):
        th = self.theme
        if not self.cine:
            a = ease(self.prog(t, 0.15, 0.75))
            x, y, w, h = self.ibox
            pic = None
            if self._illus_reader is not None:
                pic = Image.fromarray(self._illus_reader.frame(int(t * self.fps)))
            elif getattr(self, "_illus_src", None) is not None:
                pic = self._kenburns(self._illus_src, w, h, t, zoom=0.06)
            if pic is not None and a > 0:
                mask = self._mask if a >= 1 else self._mask.point(lambda v: int(v * a))
                img.paste(pic, (x, int(y + (1 - a) * 24)), mask)
                d.rounded_rectangle([x, y + (1 - a) * 24, x + w, y + h + (1 - a) * 24], radius=int(18 * self.su),
                                    outline=rgba(th.line, a), width=2)
            elif pic is None:
                self._fallback_art(d, t)
        self.title.draw(d, (self.W - self.title.w) / 2, self.title_y, th, reveal=self.prog(t, self.r0, self.r1),
                        hl=self.prog(t, self.r1 + 0.1, self.r1 + 0.6))

    def _fallback_art(self, d, t):
        """Topic-neutral composition used when no AI illustration is available."""
        x, y, w, h = self.ibox
        cy = y + h / 2
        s = min(w, h) * 0.26
        for k, kind in enumerate(("circle", "square", "diamond")):
            a = ease(self.prog(t, 0.2 + k * 0.3, 0.7 + k * 0.3))
            cx = x + w * (k + 1) / 4
            bob = np.sin(t * 1.8 + k) * s * 0.05
            D.shape(d, kind, cx, cy + bob, s, fill=D.PASTELS[k % 4], a=a)

    # ------------------------------------------------------------------ chart
    def _build_chart(self):
        c = self.s["chart"]
        self.bars = c["bars"]
        self.unit = c.get("unit", "")
        size = int(58 * self.su) if not self.vertical else 62
        tw = self.cw * 0.9
        head = self.s.get("headline", "")
        self.title = RichText(head, D.fit_font("display", head, tw, 2, size), tw,
                              highlight=self.s.get("highlight"), align="center")
        self.title_y = 150 * self.u if not self.vertical else 330
        self.r0, self.r1 = self.reveal_window(0.3, max_len=2.0)
        self.base_y = self.H - (190 * self.u if not self.vertical else 420)
        self.max_h = self.base_y - (self.title_y + self.title.h + 150 * self.su)
        self.vmax = max(b["value"] for b in self.bars) or 1
        self.bar_t = [self.lead * 0.6 + k * min(0.5, self.speech * 0.5 / len(self.bars)) for k in range(len(self.bars))]

    def _fmt_val(self, v: float) -> str:
        s = f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.1f}"
        u = self.unit
        if u in ("$", "₹", "€", "£"):
            return u + s
        return s + (u if len(u) <= 2 else f" {u}")

    def _draw_chart(self, img, d, t):
        th = self.theme
        self.title.draw(d, (self.W - self.title.w) / 2, self.title_y, th, reveal=self.prog(t, self.r0, self.r1),
                        hl=self.prog(t, self.r1 + 0.1, self.r1 + 0.6))
        n = len(self.bars)
        area_w = self.cw * (0.8 if not self.vertical else 1.0)
        x0 = (self.W - area_w) / 2
        slot = area_w / n
        bw = min(200 * self.su, slot * 0.58)
        d.line([x0, self.base_y, x0 + area_w, self.base_y], fill=rgba(th.ink, 0.8), width=2)
        vf = font("display", int(44 * self.su), 760)
        lf = font("mono", int(22 * self.su), 700)
        imax = max(range(n), key=lambda k: self.bars[k]["value"])
        for k, b in enumerate(self.bars):
            p = ease(self.prog(t, self.bar_t[k], self.bar_t[k] + 0.8))
            cx = x0 + slot * (k + 0.5)
            h = self.max_h * max(0.0, b["value"]) / self.vmax * p
            fill = th.hl if k == imax else (D.LAVENDER if not self.cine else (120, 116, 160))
            if h > 1:
                d.rectangle([cx - bw / 2, self.base_y - h, cx + bw / 2, self.base_y], fill=rgba(fill, 1),
                            outline=rgba(th.card_line, 0.9), width=2)
            if p > 0:
                d.text((cx, self.base_y - h - 18 * self.su), self._fmt_val(b["value"] * p), font=vf,
                       fill=rgba(th.ink, min(1, p * 2)), anchor="ms")
            D.tracked(d, (cx - lf.getlength(b["label"].upper()) * 0.57, self.base_y + 34 * self.su),
                      b["label"].upper(), lf, rgba(th.muted, ease(self.prog(t, 0.1, 0.6))))

    # ------------------------------------------------------------------ compare
    def _build_compare(self):
        head = self.s.get("headline", "")
        size = int(58 * self.su) if not self.vertical else 62
        tw = self.cw * 0.9
        self.title = RichText(head, D.fit_font("display", head, tw, 2, size), tw,
                              highlight=self.s.get("highlight"), align="center")
        self.title_y = 150 * self.u if not self.vertical else 300
        self.r0, self.r1 = self.reveal_window(0.25, max_len=1.8)
        gap = 60 * self.su
        if self.vertical:
            cw, top = self.cw, self.title_y + self.title.h + 70
        else:
            cw, top = (self.cw - gap) / 2, self.title_y + self.title.h + 70 * self.su
        self.cards = []
        for k, side in enumerate(("left", "right")):
            data = self.s[side]
            ttl = RichText(str(data.get("title", "")), font("display", int(44 * self.su), 760), cw - 80 * self.su)
            pts = [RichText("— " + str(p), font("body", int(34 * self.su), 520), cw - 80 * self.su)
                   for p in (data.get("points") or [])[:4]]
            h = 70 * self.su + ttl.h + sum(p.h + 18 * self.su for p in pts) + 40 * self.su
            self.cards.append(dict(ttl=ttl, pts=pts, w=cw, h=h))
        if self.vertical:
            self.cards[0]["xy"] = (self.M, top)
            self.cards[1]["xy"] = (self.M, top + self.cards[0]["h"] + gap)
        else:
            hh = max(c["h"] for c in self.cards)
            for c in self.cards:
                c["h"] = hh
            self.cards[0]["xy"] = (self.M, top)
            self.cards[1]["xy"] = (self.M + cw + gap, top)
        self.cards[0]["t"] = self.r1 * 0.6
        rt = self.spoken_at(str(self.s["right"].get("title", "")), self.lead + self.speech * 0.5)
        self.cards[1]["t"] = max(self.cards[0]["t"] + 0.8, rt)

    def _draw_compare(self, img, d, t):
        th = self.theme
        self.title.draw(d, (self.W - self.title.w) / 2, self.title_y, th, reveal=self.prog(t, self.r0, self.r1),
                        hl=self.prog(t, self.r1 + 0.1, self.r1 + 0.6))
        for k, c in enumerate(self.cards):
            a = ease(self.prog(t, c["t"], c["t"] + 0.5))
            if a <= 0:
                continue
            x, y = c["xy"]
            y += (1 - a) * 24
            fill = D.BUTTER if k == 1 else th.card
            if self.cine:
                fill = (30, 30, 34)
            d.rounded_rectangle([x, y, x + c["w"], y + c["h"]], radius=16 * self.su, fill=rgba(fill, 0.97 * a),
                                outline=rgba(th.card_line, a), width=2)
            yy = y + 40 * self.su
            c["ttl"].draw(d, x + 40 * self.su, yy, th, alpha=a)
            yy += c["ttl"].h + 24 * self.su
            for p in c["pts"]:
                p.draw(d, x + 40 * self.su, yy, th, alpha=a, color=th.ink)
                yy += p.h + 18 * self.su

    # ------------------------------------------------------------------ steps
    def _build_steps(self):
        items = self.s["items"][:5]
        head = self.s.get("headline", "")
        size = int(58 * self.su) if not self.vertical else 62
        tw = self.cw * 0.9
        self.title = RichText(head, D.fit_font("display", head, tw, 2, size), tw,
                              highlight=self.s.get("highlight"), align="center")
        self.title_y = 150 * self.u if not self.vertical else 300
        self.r0, self.r1 = self.reveal_window(0.25, max_len=1.8)
        n = len(items)
        gap = 90 * self.su
        if self.vertical:
            bw = self.cw
            texts = [RichText(it, font("body", 40, 600), bw - 170) for it in items]
            bh = max(tx.h for tx in texts) + 70
            total = n * bh + (n - 1) * 70
            top = max(self.title_y + self.title.h + 80, (self.H - total) / 2 + 60)
            self.boxes = [(self.M, top + k * (bh + 70), bw, bh) for k in range(n)]
        else:
            bw = (self.cw - (n - 1) * gap) / n
            texts = [RichText(it, font("body", int((36 if n <= 3 else 30) * self.su), 600), bw - 50 * self.su,
                              align="center") for it in items]
            bh = max(tx.h for tx in texts) + 150 * self.su
            cy = (self.title_y + self.title.h + self.H - 120 * self.u) / 2
            self.boxes = [(self.M + k * (bw + gap), cy - bh / 2, bw, bh) for k in range(n)]
        self.texts = texts
        times, last = [], 0.0
        for k, it in enumerate(items):
            default = self.lead + self.speech * (0.1 + 0.75 * k / max(1, n))
            tt = max(self.spoken_at(it, default), last + 0.4)
            times.append(tt)
            last = tt
        self.step_t = times

    def _draw_steps(self, img, d, t):
        th = self.theme
        self.title.draw(d, (self.W - self.title.w) / 2, self.title_y, th, reveal=self.prog(t, self.r0, self.r1),
                        hl=self.prog(t, self.r1 + 0.1, self.r1 + 0.6))
        nf = font("mono", int(24 * self.su), 700)
        for k, ((x, y, w, h), tx, tt) in enumerate(zip(self.boxes, self.texts, self.step_t)):
            a = ease(self.prog(t, tt, tt + 0.45))
            if a <= 0:
                continue
            fill = D.PASTELS[k % 4] if not self.cine else (30, 30, 34)
            d.rounded_rectangle([x, y + (1 - a) * 20, x + w, y + h + (1 - a) * 20], radius=16 * self.su,
                                fill=rgba(fill, a), outline=rgba(th.card_line, a), width=2)
            yy = y + (1 - a) * 20
            r = 22 * self.su
            if self.vertical:
                cx, cyy = x + 60, yy + h / 2
                tx_x, tx_y = x + 120, yy + (h - tx.h) / 2
            else:
                cx, cyy = x + w / 2, yy + 50 * self.su
                tx_x, tx_y = x + (w - tx.w) / 2, yy + 95 * self.su
            d.ellipse([cx - r, cyy - r, cx + r, cyy + r], fill=rgba(th.card, a), outline=rgba(th.card_line, a), width=2)
            d.text((cx, cyy), str(k + 1), font=nf, fill=rgba(th.ink, a), anchor="mm")
            tx.draw(d, tx_x, tx_y, th, alpha=a, color=D.INK if not self.cine else th.ink)
            if k > 0:
                pa = ease(self.prog(t, tt - 0.2, tt + 0.2))
                px, py, pw, ph = self.boxes[k - 1]
                if self.vertical:
                    D.arrow(d, (x + w / 2, py + ph + 10), (x + w / 2, y - 10), rgba(th.ink, pa), 3, 14 * self.su)
                else:
                    D.arrow(d, (px + pw + 12, y + h / 2), (x - 12, y + h / 2), rgba(th.ink, pa), 3, 14 * self.su)

    # ------------------------------------------------------------------ outro
    def _build_outro(self):
        # End card text follows the video's own closing line; no fixed slogans.
        narr = re.split(r"(?<=[.!?])\s+", self.s.get("narration", "").strip())
        closing = narr[-1] if narr and len(narr[-1]) <= 110 else ""
        l2 = self.s.get("headline") or closing or (self.ctx.get("brand") or "Video Studio")
        l1 = self.s.get("subtext") or ""
        if not l1 and closing and l2 == closing and len(narr) > 1:
            l1 = narr[-2] if len(narr[-2]) <= 110 else ""
        w = self.cw
        self.l1 = RichText(l1, font("body", int(40 * self.su), 500), w, align="center") if l1 else None
        self.l2 = RichText(l2, font("body", int(50 * self.su), 680), w, align="center")
        src = self.ctx.get("sources") or []
        self.src = ("SOURCES: " + " · ".join(src)).upper()[:160] if src else ""
        self.t2 = self.spoken_at(l2, self.lead + self.speech * 0.45)

    def _draw_outro(self, img, d, t):
        th = self.theme
        cy = self.H * (0.36 if not self.vertical else 0.38)
        a = ease_back(self.prog(t, 0.0, 0.6))
        s = 70 * self.su * max(0.01, a)
        wlogo = s * 1.1  # width of the studio mark
        D.logo(d, self.W / 2 - wlogo / 2, cy, s, rgba(th.ink, min(1, a)))
        y = cy + 120 * self.su
        if self.l1:
            a1 = ease(self.prog(t, 0.3, 0.8))
            self.l1.draw(d, (self.W - self.l1.w) / 2, y, th, alpha=a1, color=th.muted)
            y += self.l1.h + 22 * self.su
        a2 = ease(self.prog(t, self.t2, self.t2 + 0.5))
        self.l2.draw(d, (self.W - self.l2.w) / 2, y, th, alpha=a2)
        if self.src:
            f = font("mono", int(18 * self.su), 400)
            lines = RichText(self.src, f, self.cw * 0.8, align="center")
            lines.draw(d, (self.W - lines.w) / 2, y + self.l2.h + 70 * self.su, th, alpha=a2 * 0.9, color=th.muted)

    # ------------------------------------------------------------------ hook (kinetic opening)
    def _build_hook(self):
        s = self.s
        self.style = s.get("hook_style", "bold_claim")
        text = s.get("headline", "")
        has_num = self.style in ("stat", "countdown") and bool(s.get("number"))
        max_w = self.cw * (0.9 if not self.vertical else 1.0)
        size = (78 if has_num else 116) * self.su if not self.vertical else (72 if has_num else 100)
        f = D.fit_font("display", text, max_w, 3 if not has_num else 2, int(size), weight=820)
        self.rt = RichText(text, f, max_w, highlight=s.get("highlight"), align="center", line_gap=1.08)
        self.num_txt = s.get("number", "") if has_num else ""
        num_size = 0
        if self.num_txt:
            num_size = int((300 if not self.vertical else 250) * self.su)
            nf = font("display", num_size, 840)
            while nf.getlength(self.num_txt) > self.cw and num_size > 100:
                num_size = int(num_size * 0.9)
                nf = font("display", num_size, 840)
            self.num_font = nf
            m = re.match(r"^([^\d]*)([\d][\d,]*\.?\d*)(.*)$", self.num_txt)
            self.num_parts = m.groups() if m else None
        self.kick = s.get("kicker", "") if self.style == "story" else ""
        gap = 40 * self.su
        total = (num_size * 1.05 + gap if self.num_txt else 0) + (60 * self.su if self.kick else 0) + self.rt.h
        self.top = (self.H - total) / 2 - 20 * self.su
        # when each word lands: proportional to its position in the (short) spoken hook line
        n_chars = max(1, len(text))
        start = self.lead + (0.55 if self.num_txt else 0.0) + (0.5 if self.kick else 0.0)
        span = max(0.6, self.speech - (start - self.lead)) * (1.15 if self.style == "story" else 0.92)
        self.word_t = [start + span * wd.start / n_chars for wd in self.rt.words]
        self.words_done = (self.word_t[-1] if self.word_t else start) + 0.35
        self.strike_t = self.words_done + 0.25

    def _word_xy(self, wd, x, y):
        rt = self.rt
        cx = x + wd.x + rt._ox(wd.line) + wd.w / 2
        cy = y + wd.line * rt.lh + rt.ascent - rt.font.size * 0.36
        return cx, cy

    def _draw_hook(self, img, d, t):
        th = self.theme
        style = self.style
        y = self.top
        # topic-dependent accents
        if style == "question":
            grow = 1 + 0.04 * t / max(self.dur, 0.1)
            d.text((self.W * (0.80 if not self.vertical else 0.72), self.H * 0.5), "?",
                   font=font("display", int(self.H * 0.95 * grow), 820), fill=rgba(th.hl, 0.30), anchor="mm")
        if self.kick:
            n = int(len(self.kick) * self.prog(t, 0.1, 0.9))
            mono = font("mono", int(30 * self.su), 700)
            D.tracked(d, (self.W / 2 - mono.getlength(self.kick) * 0.57, y + 20 * self.su), self.kick[:n], mono,
                      rgba(th.muted, 1))
            y += 60 * self.su
        if self.num_txt:
            p = self.prog(t, self.lead, self.lead + (0.9 if style == "stat" else 0.45))
            if p > 0:
                if style == "countdown":
                    f = font("display", max(10, int(self.num_font.size * max(0.05, ease_back(p)))), 840)
                    txt = self.num_txt
                else:
                    f, txt = self.num_font, self._num_at(p)
                w_full = self.num_font.getlength(self.num_txt)
                cy = y + self.num_font.size * 0.52
                hl = ease(self.prog(t, self.lead + 0.6, self.lead + 1.1))
                if hl > 0:
                    pad = self.num_font.size * 0.05
                    x0 = self.W / 2 - w_full / 2 - pad
                    d.rectangle([x0, cy - self.num_font.size * 0.33, x0 + (w_full + 2 * pad) * hl,
                                 cy + self.num_font.size * 0.42], fill=rgba(th.hl, 1))
                d.text((self.W / 2, cy), txt, font=f, fill=rgba(th.hl_ink if hl > 0.6 else th.ink, min(1, p * 3)),
                       anchor="mm")
            y += self.num_font.size * 1.05 + 40 * self.su
        rt = self.rt
        x = (self.W - rt.w) / 2
        base = rt.font.size
        # highlighter behind emphasised words, swept once they've landed
        for wd, wt in zip(rt.words, self.word_t):
            if not wd.hl:
                continue
            p = ease(self.prog(t, wt + 0.15, wt + 0.45))
            if p > 0:
                cx, cy = self._word_xy(wd, x, y)
                pad = base * 0.1
                d.rectangle([cx - wd.w / 2 - pad, cy - base * 0.42, cx - wd.w / 2 - pad + (wd.w + 2 * pad) * p,
                             cy + base * 0.46], fill=rgba(th.hl, 1))
        for wd, wt in zip(rt.words, self.word_t):
            p = self.prog(t, wt, wt + (0.6 if style == "story" else 0.3))
            if p <= 0:
                continue
            if style == "story":
                sc, a, dy = 1.0, ease(p), (1 - ease(p)) * 14 * self.su
            elif style in ("bold_claim", "myth"):
                sc, a, dy = 1 + 0.7 * (1 - ease(p)), min(1.0, p * 3), 0
            else:
                sc, a, dy = 1 + 0.35 * (1 - ease_back(p)), min(1.0, p * 2.5), 0
            sc = round(sc * 20) / 20  # quantise so font objects get reused
            f = font("display", max(10, int(base * sc)), 820) if sc != 1 else rt.font
            cx, cy = self._word_xy(wd, x, y)
            col = th.hl_ink if wd.hl and t > wt + 0.3 else th.ink
            d.text((cx, cy + dy), wd.text, font=f, fill=rgba(col, a), anchor="mm")
        if style == "myth" and t > self.strike_t:
            p = ease(self.prog(t, self.strike_t, self.strike_t + 0.45))
            for li in range(rt.n_lines):
                lw = rt.line_w[li]
                lx = x + (rt.w - lw) / 2
                ly = y + li * rt.lh + rt.ascent - base * 0.32
                d.line([lx - 10, ly, lx - 10 + (lw + 20) * p, ly], fill=rgba(th.ink, 1), width=max(4, int(base * 0.07)))
            sp = ease_back(self.prog(t, self.strike_t + 0.3, self.strike_t + 0.7))
            if sp > 0:
                mf = font("mono", max(10, int(34 * self.su * sp)), 700)
                w = mf.getlength("MYTH") * 1.6 + 40 * self.su
                cx, cy = self.W / 2, y - 70 * self.su
                d.rounded_rectangle([cx - w / 2, cy - 34 * self.su * sp, cx + w / 2, cy + 34 * self.su * sp],
                                    radius=8, fill=rgba(th.hl, 1), outline=rgba(th.ink, 1), width=3)
                D.tracked(d, (cx - mf.getlength("MYTH") * 0.62, cy), "MYTH", mf, rgba(th.ink, 1), tracking=0.25)

    # ------------------------------------------------------------------ captions (optional)
    def _build_captions(self):
        words = self.s.get("narration", "").split()
        if not words:
            return None
        total = max(1, sum(len(w) + 1 for w in words))
        times, pos = [], 0
        for w in words:
            times.append(self.lead + self.speech * pos / total)
            pos += len(w) + 1
        chunks, cur = [], []
        for i, w in enumerate(words):
            cur.append(i)
            text = " ".join(words[j] for j in cur)
            if len(cur) >= 6 or len(text) > 34 or w.endswith((".", "?", "!", ":", ";")):
                chunks.append(cur)
                cur = []
        if cur:
            chunks.append(cur)
        size = int(40 * self.su) if not self.vertical else 54
        return dict(words=words, times=times, chunks=chunks, font=font("body", size, 640),
                    end=self.lead + self.speech + 0.3)

    def _draw_captions(self, d, t):
        c = self._captions
        if t < c["times"][0] or t > c["end"]:
            return
        chunk = c["chunks"][0]
        for ch in c["chunks"]:
            if c["times"][ch[0]] <= t:
                chunk = ch
        f = c["font"]
        words = [c["words"][i] for i in chunk]
        space = f.getlength(" ")
        widths = [f.getlength(w) for w in words]
        total = sum(widths) + space * (len(words) - 1)
        pad_x, pad_y = f.size * 0.55, f.size * 0.38
        cy = self.H - 128 * self.u if not self.vertical else self.H * 0.74
        x0 = (self.W - total) / 2
        d.rounded_rectangle([x0 - pad_x, cy - f.size * 0.5 - pad_y, x0 + total + pad_x, cy + f.size * 0.5 + pad_y],
                            radius=f.size * 0.4, fill=(20, 20, 20, 215))
        x = x0
        for i, w, wd in zip(chunk, words, widths):
            nxt = c["times"][i + 1] if i + 1 < len(c["times"]) else c["end"]
            col = D.HIGHLIGHT if c["times"][i] <= t < nxt else (250, 248, 242)
            d.text((x, cy), w, font=f, fill=rgba(col, 1), anchor="lm")
            x += wd + space
