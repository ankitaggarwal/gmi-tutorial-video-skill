"""Push prompts/*.json to Braintrust. Each push that changes a prompt creates a new version there.

Usage:  python scripts/push_prompts.py            (all prompts)
        python scripts/push_prompts.py video_planner
"""
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from videostudio import config  # noqa: E402

API = "https://api.braintrust.dev/v1"


def main():
    if not config.BRAINTRUST_API_KEY:
        sys.exit("BRAINTRUST_API_KEY is not set in .env")
    h = {"Authorization": f"Bearer {config.BRAINTRUST_API_KEY}"}
    r = httpx.get(f"{API}/project", params={"project_name": config.BT_PROJECT}, headers=h, timeout=30)
    r.raise_for_status()
    projects = r.json()["objects"]
    if projects:
        project_id = projects[0]["id"]
    else:
        project_id = httpx.post(f"{API}/project", json={"name": config.BT_PROJECT}, headers=h, timeout=30).json()["id"]
    only = set(sys.argv[1:])
    for path in sorted((config.ROOT / "prompts").glob("*.json")):
        if only and path.stem not in only:
            continue
        spec = json.loads(path.read_text(encoding="utf-8"))
        body = {
            "project_id": project_id, "name": spec["name"], "slug": spec["slug"],
            "description": spec.get("description", ""),
            "prompt_data": {"prompt": {"type": "chat", "messages": spec["messages"]},
                            "options": {"model": spec.get("model"), "params": spec.get("params", {})}},
        }
        r = httpx.put(f"{API}/prompt", json=body, headers=h, timeout=60)
        r.raise_for_status()
        out = r.json()
        print(f"pushed {spec['slug']}: version {out.get('_xact_id')} ({out.get('id')})")


if __name__ == "__main__":
    main()
