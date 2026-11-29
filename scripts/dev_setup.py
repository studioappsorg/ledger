"""Development setup, run by scripts/dev.mjs (F5) and the "setup: if needed" task.

Does only what's missing or out of date, so it takes a second once everything is in place:
  1. makes .venv at the top of the project, with the Python running this script;
  2. installs the server with its dev tools, again whenever server/pyproject.toml changes;
  3. installs the web packages, again whenever web/package-lock.json changes, and builds the
     web app if it has never been built.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
WINDOWS = os.name == "nt"
VENV_PYTHON = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
WEB = ROOT / "web"


def say(text: str) -> None:
    print(f"[setup] {text}", flush=True)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(cmd: list[str], cwd: Path) -> None:
    done = subprocess.run(cmd, cwd=cwd)
    if done.returncode:
        say(f"failed: {' '.join(cmd)}")
        sys.exit(done.returncode)


def python_env() -> None:
    if sys.version_info < (3, 12):  # noqa: UP036 (run by whatever python3 the Mac has)
        say(f"LedgerStudio needs Python 3.12 or newer; this is {sys.version.split()[0]}.")
        sys.exit(1)
    if not VENV_PYTHON.exists():
        say("making .venv (first run only) …")
        run([sys.executable, "-m", "venv", str(VENV)], ROOT)
    stamp = VENV / ".ledgerstudio-installed"
    want = digest(ROOT / "server" / "pyproject.toml")
    if stamp.exists() and stamp.read_text().strip() == want:
        return
    say("installing the server and its dev tools (a minute or so) …")
    run([str(VENV_PYTHON), "-m", "pip", "install", "--upgrade", "--quiet", "pip"], ROOT)
    run([str(VENV_PYTHON), "-m", "pip", "install", "--quiet", "-e", "./server[dev]"], ROOT)
    stamp.write_text(want + "\n")


def web_app() -> None:
    npm = shutil.which("npm")
    if not npm or not shutil.which("node"):
        say("Node.js 20 or newer is needed for the web app, and npm isn't on the PATH.")
        say("Install it from nodejs.org (or brew install node), then restart VS Code.")
        sys.exit(1)
    stamp = WEB / "node_modules" / ".ledgerstudio-installed"
    want = digest(WEB / "package-lock.json")
    if not (stamp.exists() and stamp.read_text().strip() == want):
        say("installing the web packages …")
        run([npm, "ci", "--no-audit", "--no-fund"], WEB)
        stamp.write_text(want + "\n")
    if not (WEB / "dist" / "index.html").exists():
        say("building the web app …")
        run([npm, "run", "build"], WEB)


def main() -> None:
    python_env()
    web_app()
    say("ready")


if __name__ == "__main__":
    main()
