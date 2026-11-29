"""Development only: build and watch the web app alongside the server.

`ledgerstudio serve` calls `start_watch()` when LEDGERSTUDIO_WEB_WATCH=1 (F5's
scripts/dev.mjs and the "Server (Python breakpoints)" launch set it). It installs the web
packages if they're missing, then runs `node scripts/build.mjs --watch` in the background,
printing its output with a `[web]` prefix, and stops it when the server stops. Nothing here
runs in a normal install.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import threading
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def wanted() -> bool:
    return os.environ.get("LEDGERSTUDIO_WEB_WATCH", "").strip().lower() in {"1", "true", "yes", "on"}


def _say(line: str) -> None:
    print(f"[web] {line}", flush=True)


def _pump(stream: object) -> None:
    for raw in iter(stream.readline, ""):  # type: ignore[attr-defined]
        line = raw.rstrip()
        if line:
            _say(line)


def start_watch() -> subprocess.Popen[str] | None:
    """Start the web watcher; returns the process, or None when it can't run."""
    if not (WEB / "package.json").exists():
        _say(f"no web app at {WEB}; skipping the watcher")
        return None
    npm, node = shutil.which("npm"), shutil.which("node")
    if not node or not npm:
        _say("Node.js isn't on the PATH, so the web app won't be built. Install Node 20+ and restart.")
        return None
    if not (WEB / "node_modules").exists():
        _say("installing the web packages (first run only)...")
        done = subprocess.run([npm, "ci"], cwd=WEB, text=True, capture_output=True)
        for line in (done.stdout + done.stderr).splitlines():
            if line.strip():
                _say(line)
        if done.returncode:
            _say("npm ci failed; fix the error above and restart")
            return None
    flags: int = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [node, "scripts/build.mjs", "--watch", "--with-parent"],
        stdin=subprocess.PIPE,
        cwd=WEB,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        creationflags=flags,
    )
    threading.Thread(target=_pump, args=(proc.stdout,), daemon=True).start()
    atexit.register(stop, proc)
    _say("watching web/src; save a file and refresh the browser")
    return proc


def stop(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
