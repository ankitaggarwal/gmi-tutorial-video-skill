"""Turns a one-line idea into a scene-by-scene video plan using a GMI LLM."""
from __future__ import annotations

import html
import logging
import re
import time
from datetime import date

import httpx

from . import config, gmi, prompts

log = logging.getLogger(__name__)

LAYOUTS = {"hook", "cover", "statement", "big_number", "list", "quote", "illustration", "chart",
           "compare", "steps", "question", "outro"}

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
HOOK_STYLES = {"question", "stat", "bold_claim", "myth", "story", "countdown"}
MOODS = {"calm", "upbeat", "serious", "playful", "dramatic"}


def _hook_scene(hook) -> dict | None:
    """Turn the planner's hook into the opening kinetic scene (style chosen per topic)."""
    if not isinstance(hook, dict):
        return None
    text = re.sub(r"\s+", " ", str(hook.get("text", ""))).strip()
    if not text:
        return None
    style = str(hook.get("style", "")).strip().lower().replace(" ", "_")
    style = style if style in HOOK_STYLES else "bold_claim"
    number = str(hook.get("number", "") or "").strip()
    if style in ("stat", "countdown") and not number:
        style = "bold_claim"
    words = text.split()
    if len(words) > 14:
        text = " ".join(words[:14])
    scene = {"layout": "hook", "hook_style": style, "headline": text, "narration": text}
    emph = str(hook.get("emphasis", "") or "").strip()
    if emph and emph.lower() in text.lower():
        scene["highlight"] = emph
    if number:
        scene["number"] = number[:16]
    if style == "story" and hook.get("kicker"):
        scene["kicker"] = str(hook["kicker"]).upper()[:40]
    return scene


def fetch_sources(idea: str, max_chars: int = 9000) -> str:
    """Download any links in the idea and return their readable text."""
    out = []
    for url in URL_RE.findall(idea)[:4]:
        try:
            r = httpx.get(url, timeout=25, follow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 (VideoStudio)"})
            r.raise_for_status()
            text = r.text
            if "html" in r.headers.get("content-type", ""):
                text = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav).*?</\1>", " ", text)
                title = re.search(r"(?is)<title>(.*?)</title>", text)
                text = re.sub(r"(?s)<[^>]+>", " ", text)
                text = html.unescape(text)
                if title:
                    text = html.unescape(title.group(1)).strip() + "\n" + text
            text = re.sub(r"\s+", " ", text).strip()
            out.append(f"--- SOURCE: {url}\n{text[:max_chars]}")
        except Exception as e:  # a dead link shouldn't stop the video
            log.warning("could not fetch %s: %s", url, e)
            out.append(f"--- SOURCE: {url} (could not be fetched: {e.__class__.__name__})")
    return "\n\n".join(out)


def _clean_scene(s: dict) -> dict | None:
    if not isinstance(s, dict) or not str(s.get("narration", "")).strip():
        return None
    s = {k: v for k, v in s.items() if v not in (None, "", [], {})}
    layout = str(s.get("layout", "statement")).strip().lower()
    s["layout"] = layout if layout in LAYOUTS else "statement"
    for k in ("narration", "headline", "highlight", "subtext", "kicker", "quote", "number", "number_caption",
              "section", "image_prompt"):
        if k in s:
            s[k] = re.sub(r"\s+", " ", str(s[k])).strip()
    for k in ("kicker", "section"):
        if k in s:
            s[k] = s[k].upper()
    target = s.get("quote") if s["layout"] == "quote" else s.get("headline", "")
    if s.get("highlight") and target and s["highlight"].lower() not in target.lower():
        s.pop("highlight")
    if isinstance(s.get("items"), list):
        s["items"] = [str(i).strip() for i in s["items"] if str(i).strip()][:6]
    lay = s["layout"]
    # Degrade gracefully when the LLM forgot what a layout needs.
    if lay == "big_number" and not s.get("number"):
        s["layout"] = "statement"
    if lay in ("list", "steps") and len(s.get("items", [])) < 2:
        s["layout"] = "statement"
    if lay == "chart":
        bars = (s.get("chart") or {}).get("bars") or []
        ok = []
        for b in bars[:7]:
            try:
                ok.append({"label": str(b["label"])[:18], "value": float(str(b["value"]).replace(",", ""))})
            except (KeyError, ValueError, TypeError):
                pass
        if len(ok) < 2:
            s["layout"] = "statement"
        else:
            s["chart"] = {"unit": str((s.get("chart") or {}).get("unit", ""))[:8], "bars": ok}
    if lay == "compare" and not (isinstance(s.get("left"), dict) and isinstance(s.get("right"), dict)):
        s["layout"] = "statement"
    if lay == "quote" and not s.get("quote"):
        s["layout"] = "statement"
    if s["layout"] in ("statement", "cover", "question", "illustration") and not s.get("headline"):
        s["headline"] = s.get("quote") or s.get("number") or s["narration"].split(".")[0][:90]
    return s


def plan_video(idea: str, fmt_key: str, llm_model: str, *, fallback_model: str = "deepseek-ai/DeepSeek-V4-Flash") -> dict:
    """Plan a video. The prompt comes from Braintrust (versioned) with prompts/video_planner.json as fallback.

    Braintrust is used only to version the plugin's own prompts; users' ideas and plans are never logged there."""
    fmt = config.FORMATS[fmt_key]
    sources = fetch_sources(idea)
    spec = prompts.get("video-planner", config.PLANNER_PROMPT_VERSION)
    variables = dict(brand=config.BRAND_NAME, today=f"{date.today():%d %B %Y}", idea=idea, sources=sources,
                     secs=fmt.target_seconds, min=fmt.min_scenes, max=fmt.max_scenes,
                     words=int(fmt.target_seconds * 2.45), **{f"is_{fmt_key}": True})
    messages = prompts.render(spec, **variables)

    last_err: Exception | None = None
    for attempt, model in enumerate((llm_model, llm_model, fallback_model)):
        started = time.time()
        raw = ""
        try:
            # DeepSeek's JSON mode tends to echo the empty schema, so it goes without; others retry without it
            json_mode = attempt != 1 and "deepseek" not in model.lower()
            raw = gmi.chat(model, messages, json_mode=json_mode)
            plan = gmi.parse_json(raw)
            scenes = [c for c in (_clean_scene(s) for s in plan.get("scenes", [])) if c]
            if len(scenes) < 3:
                raise ValueError(f"only {len(scenes)} usable scenes")
            scenes = [s for s in scenes if s["layout"] != "hook"][: fmt.max_scenes + 2]
            hook = _hook_scene(plan.get("hook"))
            plan["scenes"] = ([hook] if hook else []) + scenes
            mood = str(plan.get("mood", "")).strip().lower()
            plan["mood"] = mood if mood in MOODS else "calm"
            plan["title"] = str(plan.get("title") or scenes[0].get("headline", "Untitled"))[:200]
            plan["planner_model"] = model
            plan["prompt_version"] = f"{spec['source']}:{spec['version']}"
            plan["had_sources"] = bool(sources)
            plan["planning_seconds"] = round(time.time() - started, 1)
            return plan
        except Exception as e:
            log.warning("planning with %s failed: %s", model, e)
            last_err = e
    raise RuntimeError(f"Could not plan the video: {last_err}")


def narration_words(plan: dict) -> int:
    return sum(len(s["narration"].split()) for s in plan["scenes"])


def estimate_seconds(plan: dict) -> int:
    return int(narration_words(plan) / 2.5 + len(plan["scenes"]) * 0.9)
