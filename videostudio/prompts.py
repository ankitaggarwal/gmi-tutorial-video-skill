"""Versioned prompts for the plugin's own code, managed in Braintrust, with the git copy in prompts/ as fallback.

Only prompt templates are read from Braintrust; nothing a user types or generates is sent there.

Edit a prompt in the Braintrust UI (or in prompts/*.json + `python scripts/push_prompts.py`) and the
plugin picks up the newest version within a few minutes. Pin a version with PLANNER_PROMPT_VERSION."""
from __future__ import annotations

import json
import logging
import threading
import time

import chevron
import httpx

from . import config

log = logging.getLogger(__name__)
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()
TTL = 300  # seconds between Braintrust refreshes


def local_spec(slug: str) -> dict:
    return json.loads((config.ROOT / "prompts" / f"{slug.replace('-', '_')}.json").read_text(encoding="utf-8"))


def _from_braintrust(slug: str, version: str | None) -> dict:
    params = {"project_name": config.BT_PROJECT, "slug": slug}
    if version:
        params["version"] = version
    r = httpx.get("https://api.braintrust.dev/v1/prompt", params=params, timeout=20,
                  headers={"Authorization": f"Bearer {config.BRAINTRUST_API_KEY}"})
    r.raise_for_status()
    objs = r.json().get("objects") or []
    if not objs:
        raise LookupError(f"prompt {slug!r} not found in Braintrust project {config.BT_PROJECT!r}")
    obj = objs[0]
    msgs = obj["prompt_data"]["prompt"]["messages"]
    return {"slug": slug, "messages": [{"role": m["role"], "content": m["content"]} for m in msgs],
            "version": str(obj.get("_xact_id")), "source": "braintrust"}


def get(slug: str, version: str | None = None) -> dict:
    """Return {'messages': [...templates...], 'version': ..., 'source': 'braintrust'|'local'}."""
    key = f"{slug}@{version}"
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < TTL:
            return hit[1]
    spec = None
    if config.BRAINTRUST_API_KEY:
        try:
            spec = _from_braintrust(slug, version)
        except Exception as e:
            log.warning("Braintrust prompt %s unavailable (%s); using git copy", slug, e)
    if spec is None:
        loc = local_spec(slug)
        spec = {"slug": slug, "messages": loc["messages"], "version": "local", "source": "local"}
    with _lock:
        _cache[key] = (time.time(), spec)
    return spec


def render(spec: dict, **variables) -> list[dict]:
    return [{"role": m["role"], "content": chevron.render(m["content"], variables)} for m in spec["messages"]]
