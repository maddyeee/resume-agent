#!/usr/bin/env python3
"""Start Resume Agent: check the computer, open the browser, run the web app.

Double-click start.command (Mac) or start.bat (Windows), or use the Desktop shortcut the installer made.
Any Python can run this file; the web app itself always runs with the Python inside this folder's .venv.
Standard library only, so it still explains itself when nothing is installed yet.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
VENV_PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
INSTALLER = "install.bat" if WINDOWS else "install.command"
DEFAULT_ADDRESS = ("127.0.0.1", 5057)


def say(text: str = "") -> None:
    try:
        print(text, flush=True)
    except UnicodeEncodeError:                 # an old Windows console that cannot show a character
        print(text.encode("ascii", "replace").decode(), flush=True)


def ask_venv(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run([str(VENV_PYTHON), *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)


def address() -> tuple[str, int]:
    """Host and port from the app's own settings (asked through the .venv, which has the YAML reader)."""
    try:
        out = ask_venv("-c", "from ra.util import config; s = config()['server']; print(s['host'], s['port'])").stdout.split()
        return out[0], int(out[1])
    except Exception:
        return DEFAULT_ADDRESS


def listening(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def is_this_app(url: str) -> bool:
    """True when the program answering at `url` is Resume Agent (its status page says so)."""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/status.json", timeout=3) as r:
            return json.loads(r.read().decode("utf-8", "replace")).get("app") == "resume-agent"
    except Exception:
        return False


def free_port(host: str, start: int) -> int | None:
    """The next port after `start` that nothing is using (another program may already hold the usual one)."""
    return next((p for p in range(start + 1, start + 30) if not listening(host, p)), None)


def open_when_ready(host: str, port: int, url: str, seconds: float = 40.0) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if listening(host, port):
            webbrowser.open(url)
            return
        time.sleep(0.25)
    say(f"The app is taking a long time to start. When it is ready, open {url} in your browser.")


def main() -> int:
    os.chdir(ROOT)
    if not VENV_PYTHON.exists():
        say("Resume Agent is not set up on this computer yet.")
        say(f"Double-click {INSTALLER} in this folder first:")
        say(f"  {ROOT}")
        return 1

    # What still needs fixing, in plain words. The setup screen in the browser shows the same list with buttons.
    try:
        checks = ask_venv("-m", "web.system", "--failed", timeout=90)
        problems = (checks.stdout or "").strip() or (checks.stderr or "").strip()[-600:]
    except Exception as e:
        problems = f"Could not check this computer ({type(e).__name__}). Run {INSTALLER} again."
    if problems:
        say("Before everything works, this still needs fixing:\n")
        say(problems)
        say()
    if any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")):
        say("Note: an Anthropic API key is set in this window. The app ignores it, so runs use your Claude subscription.\n")

    host, port = address()
    url = f"http://{host}:{port}"
    env = dict(os.environ)
    if listening(host, port):
        if is_this_app(url):                # a second double-click: show the one that is running
            say(f"Resume Agent is already running at {url}. Opening it.")
            webbrowser.open(url)
            return 0
        other = free_port(host, port)       # another program has the usual port: use the next free one this time
        if other is None:
            say(f"Another program is using {url} and no nearby port is free. Close it and start again.")
            return 1
        say(f"Another program is using port {port}, so Resume Agent uses {other} this time.")
        port, url = other, f"http://{host}:{other}"
        env["RA_PORT"] = str(other)

    say(f"Starting Resume Agent at {url}")
    say("Keep this window open while you use it. To stop: press Ctrl+C here, or close this window.\n")
    threading.Thread(target=open_when_ready, args=(host, port, url), daemon=True).start()
    try:
        return subprocess.call([str(VENV_PYTHON), "-m", "web"], cwd=ROOT, env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
