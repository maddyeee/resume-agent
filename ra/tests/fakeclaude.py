"""A stand-in for the `claude` command, for tests. Works on Mac, Linux and Windows.

It is one Python script (this file, run as a program) plus a tiny launcher named `claude` (`claude.cmd` on
Windows) that starts it with the same Python the tests run on, so the app finds and runs it exactly like
the real CLI. No shell is involved, which is what lets it run on Windows.

    fake = fakeclaude.install(tmp_path / "bin", auth=fakeclaude.PRO, runs=[...])
    monkeypatch.setenv("PATH", fake.on_path())     # now ra.tools.find("claude") returns the stand-in
    ...
    fake.calls()         # every invocation: argv, cwd and the environment it saw

What it answers:
    claude --version      the scenario's version line
    claude auth status    the scenario's `auth` object as JSON; exit 0 when loggedIn, else 1
    claude -p ...         plays back one scripted run as stream-json lines

Which run is played: the first `-p` call plays runs[0], the second runs[1], and so on (the last one repeats).
A run is {"lines": [...], "exit": 0, "sleep": 0, "stderr": [...], "spawn": false}. A line that is a dict is
printed as JSON, a string as is. `sleep` seconds are waited after the lines, before exiting (for cancel tests).
`spawn` starts a child process first and writes its id to child.pid (to check that a whole tree is stopped).
"""
from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path

SCENARIO = "scenario.json"
CALLS = "calls.jsonl"
CHILD_PID = "child.pid"

MAX = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
PRO = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "pro"}
API_KEY = {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty"}
SIGNED_OUT = {"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"}

INIT = {"type": "system", "subtype": "init", "apiKeySource": "none", "session_id": "sid-1"}
OK = {"type": "result", "subtype": "success", "is_error": False, "result": "finished"}
SUCCESS = {"lines": [INIT, OK], "exit": 0}
SEEN_ENV = ("PATH", "CLAUDE_CODE_USE_POWERSHELL_TOOL", "PYTHONUTF8", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_PROFILE")


class Fake:
    def __init__(self, folder: Path):
        self.dir = folder
        self.path = folder / ("claude.cmd" if os.name == "nt" else "claude")

    def set(self, **changes) -> None:
        """Change the scenario: auth=..., version=..., runs=[...]."""
        file = self.dir / SCENARIO
        data = json.loads(file.read_text(encoding="utf-8"))
        data.update(changes)
        file.write_text(json.dumps(data), encoding="utf-8")

    def calls(self) -> list[dict]:
        file = self.dir / CALLS
        if not file.exists():
            return []
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]

    def runs(self) -> list[dict]:
        """Only the `-p` invocations, in order."""
        return [c for c in self.calls() if "-p" in c["argv"]]

    def on_path(self, rest: str | None = None) -> str:
        """A PATH value with the stand-in first."""
        rest = os.environ.get("PATH", "") if rest is None else rest
        return str(self.dir) + (os.pathsep + rest if rest else "")


def install(folder: Path, auth: dict | None = None, version: str = "2.1.332 (Claude Code)",
            runs: list[dict] | None = None) -> Fake:
    """Create the stand-in in `folder` and return a handle to it."""
    folder.mkdir(parents=True, exist_ok=True)
    fake = Fake(folder)
    (folder / SCENARIO).write_text(json.dumps({"auth": MAX if auth is None else auth, "version": version,
                                               "runs": [SUCCESS] if runs is None else runs}), encoding="utf-8")
    script = Path(__file__).resolve()
    if os.name == "nt":
        fake.path.write_text(f'@"{sys.executable}" "{script}" "{folder}" %*\r\n', encoding="utf-8")
        return fake
    python = sys.executable
    if " " in python or len(python) > 120:
        # A "#!" line cannot hold a space or a very long path; this is the same detour pip takes.
        launcher = f'#!/bin/sh\nexec "{python}" "{script}" "{folder}" "$@"\n'
    else:
        launcher = (f"#!{python}\nimport runpy, sys\nsys.argv = [{str(script)!r}, {str(folder)!r}] + sys.argv[1:]\n"
                    f"runpy.run_path({str(script)!r}, run_name='__main__')\n")
    fake.path.write_text(launcher, encoding="utf-8")
    fake.path.chmod(fake.path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return fake


# ---------------------------------------------------------------- the program itself
def _out(line) -> None:
    text = json.dumps(line, ensure_ascii=False) if isinstance(line, dict) else str(line)
    sys.stdout.buffer.write(text.encode("utf-8") + b"\n")       # UTF-8 bytes, as the real CLI writes
    sys.stdout.buffer.flush()


def main(argv: list[str]) -> int:
    folder, args = Path(argv[0]), argv[1:]
    scenario = json.loads((folder / SCENARIO).read_text(encoding="utf-8"))
    calls = folder / CALLS
    earlier = 0
    if calls.exists():
        earlier = sum(1 for line in calls.read_text(encoding="utf-8").splitlines() if '"-p"' in line)
    with open(calls, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": args, "cwd": os.getcwd(),
                            "env": {k: os.environ[k] for k in SEEN_ENV if k in os.environ}}) + "\n")
    if args[:1] == ["--version"]:
        print(scenario["version"])
        return 0
    if args[:2] == ["auth", "status"]:
        print(json.dumps(scenario["auth"], indent=2))
        return 0 if scenario["auth"].get("loggedIn") else 1
    if "-p" in args:
        runs = scenario["runs"]
        run = runs[min(earlier, len(runs) - 1)]
        if run.get("spawn"):                    # a child of its own, as the real CLI has (a shell, python, pdflatex)
            import subprocess
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            (folder / CHILD_PID).write_text(str(child.pid), encoding="utf-8")
        for line in run.get("stderr", []):
            sys.stderr.write(str(line) + "\n")
            sys.stderr.flush()
        for line in run.get("lines", []):
            _out(line)
        if run.get("sleep"):
            time.sleep(float(run["sleep"]))
        return int(run.get("exit", 0))
    sys.stderr.write(f"fake claude: no answer scripted for {args}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
