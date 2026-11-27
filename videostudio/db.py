"""Local render queue (SQLite in ~/.video-studio). Oldest first, one video at a time.

Job lifecycle: queued -> working (voice/images via GMI, then rendering on this computer) -> done | failed | cancelled"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from .config import DB_PATH

_lock = threading.RLock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None, timeout=30)
_conn.row_factory = sqlite3.Row
_conn.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idea TEXT NOT NULL,
    fmt TEXT NOT NULL,
    pick TEXT NOT NULL,
    plan TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    stage TEXT,
    progress REAL DEFAULT 0,
    detail TEXT,
    updated_at REAL,
    cancel INTEGER DEFAULT 0,
    output TEXT,
    error TEXT,
    est_cost REAL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at);
CREATE TABLE IF NOT EXISTS prefs (k TEXT PRIMARY KEY, v TEXT NOT NULL);
""")


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d["pick"] = json.loads(d["pick"])
    d["plan"] = json.loads(d["plan"])
    return d


def add_job(idea: str, fmt: str, pick: dict, plan: dict, est_cost: float) -> int:
    with _lock:
        return _conn.execute(
            "INSERT INTO jobs (idea,fmt,pick,plan,status,created_at,est_cost) VALUES (?,?,?,?,'queued',?,?)",
            (idea, fmt, json.dumps(pick), json.dumps(plan, ensure_ascii=False), time.time(), est_cost)).lastrowid


def get(job_id: int) -> dict | None:
    with _lock:
        return _row(_conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())


def update(job_id: int, **fields: Any) -> None:
    if fields:
        with _lock:
            _conn.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
                          (*fields.values(), job_id))


def take_next() -> dict | None:
    """Atomically start the oldest queued job."""
    with _lock:
        r = _conn.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at, id LIMIT 1").fetchone()
        if not r:
            return None
        now = time.time()
        _conn.execute("UPDATE jobs SET status='working', started_at=?, updated_at=?, progress=0 WHERE id=?",
                      (now, now, r[0]))
        return get(r[0])


def set_progress(job_id: int, stage: str, p: float, detail: str = "") -> None:
    update(job_id, stage=stage, progress=round(p, 4), detail=detail, updated_at=time.time())


def cancel_requested(job_id: int) -> bool:
    with _lock:
        r = _conn.execute("SELECT cancel FROM jobs WHERE id=?", (job_id,)).fetchone()
    return bool(r and r[0])


def position(job_id: int) -> int:
    with _lock:
        j = _conn.execute("SELECT created_at FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not j:
            return 0
        return _conn.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND (created_at<? OR "
                             "(created_at=? AND id<=?))", (j[0], j[0], job_id)).fetchone()[0]


def jobs(statuses: tuple[str, ...] | None = None, limit: int = 20) -> list[dict]:
    q, args = "SELECT * FROM jobs", ()
    if statuses:
        q += f" WHERE status IN ({','.join('?' * len(statuses))})"
        args = statuses
    with _lock:
        return [_row(r) for r in _conn.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit))]


def recover_after_crash() -> int:
    """A job left 'working' by a crashed/closed worker goes back to the front of the line."""
    with _lock:
        return _conn.execute("UPDATE jobs SET status='queued' WHERE status='working'").rowcount


def get_pref(key: str, default=None):
    with _lock:
        r = _conn.execute("SELECT v FROM prefs WHERE k=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def set_pref(key: str, value) -> None:
    with _lock:
        _conn.execute("INSERT INTO prefs (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                      (key, json.dumps(value)))
