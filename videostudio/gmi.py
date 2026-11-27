"""GMI Cloud client: OpenAI-compatible chat + the async media request queue."""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Callable

import httpx
from openai import OpenAI

from . import config

log = logging.getLogger(__name__)


class GMIError(RuntimeError):
    pass


class Cancelled(Exception):
    """Raised inside a render when the user cancels the job."""


_llm = OpenAI(base_url=config.GMI_LLM_BASE, api_key=config.GMI_API_KEY, timeout=240, max_retries=2)
_http = httpx.Client(timeout=httpx.Timeout(60, read=180), follow_redirects=True,
                     headers={"Authorization": f"Bearer {config.GMI_API_KEY}"})


def chat(model: str, messages: list[dict], *, json_mode: bool = False, max_tokens: int = 12000,
         temperature: float = 0.7) -> str:
    kwargs = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature)
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    resp = _llm.chat.completions.create(**kwargs)
    text = resp.choices[0].message.content or ""
    if not text.strip():
        raise GMIError(f"{model} returned an empty reply")
    return text


def parse_json(text: str) -> dict:
    """Parse a JSON object out of an LLM reply (tolerates code fences / chatter)."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


# --------------------------------------------------------------------------- media queue
def _request(method: str, url: str, **kw) -> dict:
    for attempt in range(5):
        try:
            r = _http.request(method, url, **kw)
        except httpx.HTTPError as e:
            if attempt == 4:
                raise GMIError(f"network error: {e}") from e
            time.sleep(2 + attempt * 3)
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 4:
            time.sleep(3 + attempt * 5)
            continue
        if r.status_code >= 400:
            raise GMIError(f"HTTP {r.status_code}: {r.text[:300]}")
        return r.json()
    raise GMIError("unreachable")


def submit(model: str, payload: dict) -> dict:
    return _request("POST", f"{config.GMI_MEDIA_BASE}/requests", json={"model": model, "payload": payload})


def status(request_id: str) -> dict:
    return _request("GET", f"{config.GMI_MEDIA_BASE}/requests/{request_id}")


def _urls_in(obj) -> list[str]:
    found: list[str] = []
    if isinstance(obj, str):
        if obj.startswith("http"):
            found.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if "thumbnail" in k:
                continue
            found += _urls_in(v)
    elif isinstance(obj, list):
        for v in obj:
            found += _urls_in(v)
    return found


def outcome_url(outcome: dict) -> str:
    """Different models put their result in different fields; find the media URL."""
    if not outcome:
        raise GMIError("request succeeded but has no outcome")
    for key in ("media_urls", "medias", "media"):
        items = outcome.get(key)
        if items and isinstance(items, list) and isinstance(items[0], dict) and items[0].get("url"):
            return items[0]["url"]
    for key in ("video_url", "audio_url", "image_url", "url"):
        if isinstance(outcome.get(key), str) and outcome[key].startswith("http"):
            return outcome[key]
    urls = _urls_in(outcome)
    if not urls:
        raise GMIError(f"no media url in outcome: {json.dumps(outcome)[:300]}")
    return urls[0]


def run(model: str, payload: dict, *, timeout: float = 600, poll: float = 3.0,
        cancel: Callable[[], bool] | None = None) -> str:
    """Submit a media request and wait for it. Returns the result URL."""
    req = submit(model, payload)
    rid = req.get("request_id")
    st = req
    started = time.time()
    while st.get("status") not in ("success", "failed", "cancelled"):
        if cancel and cancel():
            raise Cancelled()
        if time.time() - started > timeout:
            raise GMIError(f"{model} timed out after {int(timeout)}s (request {rid})")
        time.sleep(poll)
        st = status(rid)
    if st.get("status") != "success":
        err = st.get("outcome") or st.get("error") or st
        raise GMIError(f"{model} {st.get('status')}: {json.dumps(err)[:300]}")
    if not st.get("outcome"):  # some sync replies omit the outcome; fetch the full record
        st = status(rid)
    return outcome_url(st.get("outcome") or {})


def download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(4):
        try:
            with httpx.stream("GET", url, timeout=httpx.Timeout(30, read=120), follow_redirects=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes(1 << 16):
                        f.write(chunk)
            tmp.replace(dest)
            return dest
        except httpx.HTTPError as e:
            if attempt == 3:
                raise GMIError(f"download failed: {e}") from e
            time.sleep(2 + attempt * 3)
    return dest
