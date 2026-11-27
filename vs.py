"""Launcher used by the Claude Code plugin: `python vs.py <command> ...`

Standard library only. On first use (or when requirements change) it creates a private virtualenv in
~/.video-studio/venv and installs the engine's dependencies, then runs vstudio.py inside it."""
import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path(os.getenv("VSTUDIO_HOME") or Path.home() / ".video-studio")
VENV = HOME / "venv"
REQS = ROOT / "requirements.txt"


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def ensure_venv() -> Path:
    if sys.version_info < (3, 10):
        sys.exit(f"Video Studio needs Python 3.10+, found {sys.version.split()[0]}. Install it from python.org.")
    py = venv_python()
    stamp = VENV / "requirements.sha256"
    want = hashlib.sha256(REQS.read_bytes()).hexdigest()
    if py.exists() and stamp.exists() and stamp.read_text().strip() == want:
        return py
    HOME.mkdir(parents=True, exist_ok=True)
    if not py.exists():
        print("[video-studio] first run: creating a private Python environment (~1-3 min)...", file=sys.stderr, flush=True)
        venv.EnvBuilder(with_pip=True, clear=False).create(VENV)
    print("[video-studio] installing dependencies...", file=sys.stderr, flush=True)
    r = subprocess.run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q",
                        "--default-timeout", "120", "-r", str(REQS)])
    if r.returncode != 0:
        sys.exit("[video-studio] dependency install failed; check your internet connection and retry.")
    stamp.write_text(want)
    return py


def main():
    py = ensure_venv()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    sys.exit(subprocess.run([str(py), str(ROOT / "vstudio.py"), *sys.argv[1:]], env=env).returncode)


if __name__ == "__main__":
    main()
