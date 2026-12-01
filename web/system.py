"""What this computer needs before the app can work, and who is signed in to Claude Code.

- account():    what `claude auth status` says (free and instant; it uses no model)
- preflight():  one line per requirement, each with a plain-words fix
- open_folder(): show a folder in Finder / Explorer / the Linux file manager
- default_tailor_model(): which model the tailor stage should ask for on this account
- pdf_check(), smoke_run(): two real trials, only when asked for: build a test PDF; one small Claude Code run

From a terminal: `python -m web.system` (add --failed, --json, --check ID, --pdf or --smoke).

Standard library plus ra.tools only, so `python -m web.system` can still report "packages are missing"
on a half-installed computer. Nothing here raises.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from ra import tools

ROOT = tools.ROOT
MIN_CLAUDE = (2, 1, 318)          # oldest Claude Code this app supports; install/manifest.toml says the same
SUBSCRIPTION_METHODS = ("claude.ai",)   # `authMethod` values that are a Claude subscription sign-in
ACCOUNT_TTL = 20.0                # seconds one `claude auth status` answer is reused
PACKAGES = (("flask", "flask"), ("pymupdf", "pymupdf"), ("jinja2", "jinja2"), ("yaml", "pyyaml"),
            ("pydantic", "pydantic"), ("ruamel.yaml", "ruamel.yaml"))      # (import name, package name)

# Never passed on to Claude Code: with one of these set it would bill an API key or another provider, or use
# some other credential, instead of the person's own stored subscription sign-in. (The last two outrank a
# stored sign-in: https://code.claude.com/docs/en/authentication#authentication-precedence)
STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
             "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
             "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_PROFILE")

SIGN_IN = "Sign in to Claude first: run `claude auth login`"

_lock = threading.Lock()
_cached: tuple[float, str | None, dict] | None = None          # (when, which claude, answer)


# ---------------------------------------------------------------- environment for Claude Code
def child_env() -> dict:
    """Environment for every `claude` process this app starts (a run, or a status question)."""
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    env["PATH"] = tools.child_path()              # this app's .venv first: `ra` must resolve inside Claude Code's shell
    env["CLAUDE_CODE_USE_POWERSHELL_TOOL"] = "0"  # Windows: commands go through Git Bash, where the `Bash(ra *)` rule applies
    env["PYTHONUTF8"] = "1"                       # Windows: `ra` reads and prints UTF-8 whatever the console code page is
    # A `cd` inside a command must not move the run: path rules and `ra <folder>` arguments are written for the project folder.
    env["CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"] = "1"
    return env


def claude_path() -> str | None:
    return tools.find("claude")


# ---------------------------------------------------------------- who is signed in
def account(refresh: bool = False) -> dict:
    """`claude auth status` as a dict. Always has `loggedIn` (bool) and `cli` (path or None); `error` says
    why when the question could not be asked. The answer is reused for a few seconds."""
    global _cached
    cli = claude_path()
    with _lock:
        if not refresh and _cached and _cached[1] == cli and time.time() - _cached[0] < ACCOUNT_TTL:
            return dict(_cached[2])
    out = _ask_account(cli)
    with _lock:
        _cached = (time.time(), cli, out)
    return dict(out)


def _ask_account(cli: str | None) -> dict:
    if not cli:
        return {"loggedIn": False, "cli": None, "error": "Claude Code is not installed"}
    try:
        proc = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30, env=child_env(), stdin=subprocess.DEVNULL, cwd=ROOT)
    except (OSError, subprocess.SubprocessError) as e:
        return {"loggedIn": False, "cli": cli, "error": f"`claude auth status` did not answer ({type(e).__name__})"}
    data = None
    text = (proc.stdout or "").strip()
    start = text.find("{")
    if start >= 0:
        try:
            data = json.loads(text[start:])
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict) or "loggedIn" not in data:
        said = " ".join((text or proc.stderr or "").split())[:160]
        return {"loggedIn": False, "cli": cli,
                "error": "`claude auth status` gave no answer this app understands" + (f": {said}" if said else "")}
    data["loggedIn"] = bool(data.get("loggedIn"))
    data["cli"] = cli
    return data


def forget_account() -> None:
    """Drop the remembered answer (after a sign-in, or in tests)."""
    global _cached
    with _lock:
        _cached = None


def plan_name(acct: dict) -> str:
    """'Max', 'Pro', ... for the screen; "" when unknown."""
    return str(acct.get("subscriptionType") or "").replace("_", " ").title()


def account_problem(acct: dict) -> str:
    """"" when this sign-in can run the app; otherwise one plain sentence saying what to do."""
    if not acct.get("cli"):
        return f"Claude Code is not installed on this computer. {tools.INSTALL_HINT}"
    if not acct.get("loggedIn"):
        if acct.get("error"):
            return (f"Could not check your Claude sign-in ({acct['error']}). Run `claude auth login` in a terminal; "
                    "if this message comes back, update Claude Code with `claude update`.")
        return f"{SIGN_IN} in a terminal, finish in the browser page it opens, then start this again."
    method = acct.get("authMethod")
    if method not in SUBSCRIPTION_METHODS:
        what = {"api_key": "an API key", "api_key_helper": "an API key helper", "oauth_token": "a long-lived token",
                "third_party": "another provider (not Anthropic)"}.get(str(method), f"'{method}'")
        return (f"Claude Code is signed in with {what}, not a Claude subscription, so runs could be billed per use. "
                "Run `claude auth logout`, then `claude auth login`, and sign in with your Claude account (Pro or Max).")
    return ""


def default_tailor_model(acct: dict | None) -> str | None:
    """Model for the tailor stage when config says `auto`. None = pass no --model and let the account's own
    default decide. A Pro plan gets Sonnet: one Opus tailor run can use up a whole Pro session."""
    if str((acct or {}).get("subscriptionType") or "").lower() == "pro":
        return "sonnet"
    return None


# ---------------------------------------------------------------- is this folder trusted by Claude Code
def trust_key(root: Path | None = None) -> Path:
    """The folder Claude Code records trust for: the git repository root, or the folder itself outside one
    (https://code.claude.com/docs/en/permissions#project-allow-rules-and-workspace-trust)."""
    root = (root or ROOT).resolve()
    for folder in (root, *root.parents):
        if (folder / ".git").exists():
            return folder
    return root


def _same_path(a: str, b: str) -> bool:
    def norm(p: str) -> str:
        p = p.replace("\\", "/").rstrip("/")
        return p.casefold() if tools.WINDOWS or re.match(r"^[A-Za-z]:/", p) else p
    return norm(a) == norm(b)


def _claude_json() -> Path:
    told = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(told) if told else Path.home()) / ".claude.json"


def trusted(root: Path | None = None) -> bool:
    """Has the person accepted Claude Code's "trust this folder" prompt here? Read-only: this app never
    accepts it for anyone. Until it is accepted, a background run ignores the allow-list and can do nothing."""
    key = str(trust_key(root))
    try:
        projects = json.loads(_claude_json().read_text(encoding="utf-8")).get("projects", {})
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(projects, dict):
        return False
    return any(_same_path(k, key) and isinstance(v, dict) and v.get("hasTrustDialogAccepted") is True
               for k, v in projects.items())


def trust_command(root: Path | None = None) -> str:
    folder = trust_key(root)
    return f'cd "{folder}"; claude' if tools.WINDOWS else f'cd "{folder}" && claude'


def trust_fix(root: Path | None = None) -> str:
    where = "PowerShell" if tools.WINDOWS else "a terminal"
    return (f"This folder isn't trusted by Claude Code yet, so its permission allow-list is ignored and every tool "
            f"call would be refused. Fix once: open {where}, run `claude` in {trust_key(root)}, choose "
            f'"Yes, I trust this folder", then type /exit.')


# ---------------------------------------------------------------- the checks
def _parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def _installer_command() -> str:
    if tools.WINDOWS:
        return f'"{ROOT / "install.bat"}"'
    return f'bash "{ROOT / "install.sh"}"'


def _check(id_: str, label: str, ok: bool, detail: str = "", fix: str = "", fix_cmd: str = "") -> dict:
    return {"id": id_, "label": label, "ok": bool(ok), "detail": detail,
            "fix": "" if ok else fix, "fix_cmd": "" if ok else fix_cmd}


def _check_packages() -> dict:
    missing = []
    for mod, package in PACKAGES:
        try:
            importlib.import_module(mod)
        except Exception:                      # ImportError, or a broken binary wheel raising something else
            missing.append(package)
    has_ra = tools.ra_command().exists()
    if missing:
        detail = "missing: " + ", ".join(missing)
    elif not has_ra:
        detail = "the `ra` command is missing from this app's .venv"
    else:
        detail = "all here, and the `ra` command is installed"
    return _check("packages", "Python packages", not missing and has_ra, detail,
                  "Run the installer again; it adds what is missing and leaves your data alone.", _installer_command())


def _check_latex() -> dict:
    path = tools.find("pdflatex")
    if not path:
        return _check("latex", "LaTeX (pdflatex)", False, "not found",
                      "Run the installer again; it adds LaTeX (TinyTeX, about 100 MB).", _installer_command())
    first = tools.version("pdflatex")
    m = re.search(r"pdfTeX [\d.]+-[\d.]+-([\d.]+) \((.+?)\)", first)
    shown = f"pdfTeX {m.group(1)} ({m.group(2)})" if m else first
    if not shown:
        return _check("latex", "LaTeX (pdflatex)", False, f"found at {path}, but it does not start",
                      "Run the installer again; it repairs LaTeX.", _installer_command())
    return _check("latex", "LaTeX (pdflatex)", True, shown)


def _check_claude() -> dict:
    need = ".".join(map(str, MIN_CLAUDE))
    path = claude_path()
    if not path:
        return _check("claude", "Claude Code", False, "not found",
                      "Run the installer again; it adds Claude Code.", _installer_command())
    first = tools.version("claude")
    have = _parse_version(first)
    if have is None:
        return _check("claude", "Claude Code", False, f"found at {path}, but it does not report a version",
                      "Run the installer again; it repairs Claude Code.", _installer_command())
    shown = ".".join(map(str, have))
    if have < MIN_CLAUDE:
        return _check("claude", "Claude Code", False, f"version {shown} is older than {need}",
                      "Update Claude Code: paste this into a terminal.", "claude update")
    return _check("claude", "Claude Code", True, f"version {shown}")


def _check_signed_in(acct: dict) -> dict:
    if acct.get("loggedIn"):
        return _check("signed_in", "Signed in to Claude", True, "yes")
    if not acct.get("cli"):
        return _check("signed_in", "Signed in to Claude", False, "Claude Code is not installed yet",
                      "Install Claude Code first (the check above), then sign in.", "claude auth login")
    return _check("signed_in", "Signed in to Claude", False, acct.get("error") or "not signed in",
                  "Paste this into a terminal and finish signing in on the browser page it opens.", "claude auth login")


def _check_subscription(acct: dict) -> dict:
    label = "Claude subscription sign-in"
    if not acct.get("loggedIn"):
        return _check("subscription", label, False, "not signed in yet",
                      "Sign in with your own Claude account (a Pro or Max plan), not an API key.", "claude auth login")
    if acct.get("authMethod") in SUBSCRIPTION_METHODS:
        plan = plan_name(acct)
        return _check("subscription", label, True, f"{plan} plan" if plan else "yes")
    return _check("subscription", label, False, f"signed in another way ({acct.get('authMethod')})",
                  account_problem(acct), "claude auth logout")


def _check_trusted() -> dict:
    folder = trust_key()
    if trusted():
        return _check("trusted", "This folder is trusted by Claude Code", True, str(folder))
    where = "PowerShell" if tools.WINDOWS else "a terminal"
    return _check("trusted", "This folder is trusted by Claude Code", False, f"not yet: {folder}",
                  f'Open {where}, paste the line below, choose "Yes, I trust this folder", then type /exit. '
                  "Only you can do this; the app will not accept it for you.", trust_command())


def _check_git_bash() -> dict:
    path = tools.git_bash()
    if path:
        return _check("git_bash", "Git for Windows (Git Bash)", True, path)
    return _check("git_bash", "Git for Windows (Git Bash)", False, "not found",
                  "Run the installer again; it adds Git for Windows, which Claude Code uses to run commands.",
                  "winget install --id Git.Git -e --source winget")


def preflight(refresh: bool = True) -> list[dict]:
    """One dict per requirement: {id, label, ok, detail, fix, fix_cmd}. `fix` is a sentence a person can
    follow; `fix_cmd` is something to paste, or "". Never raises: a check that breaks reports itself failed."""
    acct: dict = {}

    def get_account() -> dict:
        if not acct:
            acct.update(account(refresh=refresh))
        return acct

    steps = [("packages", "Python packages", _check_packages),
             ("latex", "LaTeX (pdflatex)", _check_latex),
             ("claude", "Claude Code", _check_claude),
             ("signed_in", "Signed in to Claude", lambda: _check_signed_in(get_account())),
             ("subscription", "Claude subscription sign-in", lambda: _check_subscription(get_account())),
             ("trusted", "This folder is trusted by Claude Code", _check_trusted)]
    if tools.WINDOWS:
        steps.append(("git_bash", "Git for Windows (Git Bash)", _check_git_bash))
    out = []
    for id_, label, fn in steps:
        try:
            out.append(fn())
        except Exception as e:                 # a broken check must not take the page (or the launcher) down
            out.append(_check(id_, label, False, f"could not check ({type(e).__name__}: {e})",
                              "Run the installer again.", _installer_command()))
    return out


# ---------------------------------------------------------------- open a folder
def open_folder(path: str | os.PathLike) -> bool:
    """Show a folder in the system's file manager. True when the request was handed over."""
    target = str(Path(path))
    try:
        if tools.WINDOWS:
            os.startfile(target)               # Explorer; this function exists on Windows only
        elif sys.platform == "darwin":
            subprocess.run(["open", target], check=False, timeout=15)
        else:
            subprocess.Popen(["xdg-open", target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError, AttributeError):
        return False


# ---------------------------------------------------------------- two real trials (asked for, never automatic)
PROBE_BODY = ("\\begin{document}\n\\section*{Resume Agent}\nThis computer can build a PDF: \\textbf{bold}, "
              "\\textit{italic}, \\href{https://example.com}{a link}, 100\\% \\& more.\n"
              "\\begin{itemize}\\item one \\item two\\end{itemize}\n\\end{document}\n")
PROBE_PREAMBLE = ("\\documentclass[10pt,letterpaper]{article}\n\\usepackage[T1]{fontenc}\n\\usepackage[utf8]{inputenc}\n"
                  "\\usepackage{lmodern}\n\\usepackage{geometry}\n\\usepackage[none]{hyphenat}\n\\usepackage{enumitem}\n"
                  "\\usepackage[hidelinks]{hyperref}\n\\input{glyphtounicode}\n\\pdfgentounicode=1\n")


def _probe_tex() -> str:
    """A one-paragraph document with the resume template's own preamble, so it needs exactly the LaTeX
    packages a real resume needs. Lines the template fills in per person are left out."""
    try:
        lines = (ROOT / "templates" / "resume.tex.j2").read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines) if line.lstrip().startswith("\\documentclass"))
        end = next(i for i, line in enumerate(lines) if line.lstrip().startswith("\\begin{document}"))
        keep = [line for line in lines[start:end]
                if "\\VAR{" not in line and "\\BLOCK{" not in line and not line.lstrip().startswith("%#")]
        preamble = "\n".join(keep) + "\n"
    except (OSError, StopIteration):
        preamble = PROBE_PREAMBLE
    return preamble + PROBE_BODY


def pdf_check() -> dict:
    """Typeset a tiny document with the installed LaTeX: {ok, detail}. Nothing is left behind."""
    import tempfile
    exe = tools.find("pdflatex")
    if not exe:
        return {"ok": False, "detail": f"pdflatex not found. {tools.INSTALL_HINT}"}
    try:
        with tempfile.TemporaryDirectory(prefix="resume-agent-pdf-") as folder:
            (Path(folder) / "probe.tex").write_text(_probe_tex(), encoding="utf-8")
            proc = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                                   "-no-shell-escape", "probe.tex"], cwd=folder, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=180, stdin=subprocess.DEVNULL,
                                  env=tools.env_beside(exe))
            pdf = Path(folder) / "probe.pdf"
            if proc.returncode == 0 and pdf.exists() and pdf.stat().st_size > 1000:
                return {"ok": True, "detail": f"a test PDF was built ({pdf.stat().st_size // 1024} KB) with {exe}"}
            wrong = [line for line in (proc.stdout or "").splitlines() if line.startswith("!") or ".tex:" in line]
            return {"ok": False, "detail": "LaTeX could not build a test PDF: "
                                           + (" | ".join(wrong[:3]) or (proc.stdout or proc.stderr or "no output")[-300:])}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "detail": f"LaTeX could not be started ({type(e).__name__}: {e})"}


SMOKE_PROMPT = ("Use the Bash tool exactly once to run exactly this command: ra --help   "
                "Do not run anything else, and do not try again if it is refused. "
                "Then answer in one short line: did the command run?")


def smoke_run(seconds: int = 300) -> dict:
    """One small real run through the background runner: can Claude Code start this app's `ra` command when
    nobody is there to approve it? {ok, status, error, denials, log}. This is a real run on the person's
    own subscription (the smallest model, one command), so it only happens when asked for."""
    from . import runner as R                   # here, not at the top: the runner imports this module
    r = R.Runner()
    r.models = {"selftest": "haiku"}
    job = r.submit("selftest", SMOKE_PROMPT)
    end = time.time() + seconds
    while job.active and time.time() < end:
        time.sleep(0.25)
    if job.active:
        r.cancel(job.id)
        job.error = job.error or f"no answer within {seconds} seconds"
    ran = any("$ ra --help" in line and "REFUSED" not in line for line in job.log)
    return {"ok": job.status == "done" and ran and not job.denials, "status": job.status, "error": job.error,
            "denials": list(job.denials), "log": list(job.log)}


# ---------------------------------------------------------------- `python -m web.system`
def render(checks: list[dict], only_failed: bool = False) -> str:
    lines = []
    for c in checks:
        if only_failed and c["ok"]:
            continue
        lines.append(f"{'OK ' if c['ok'] else 'FIX'}  {c['label']}: {c['detail']}")
        if not c["ok"]:
            if c["fix"]:
                lines.append(f"     {c['fix']}")
            if c["fix_cmd"]:
                lines.append(f"       {c['fix_cmd']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Print the checks. --failed: only what needs fixing. --json: the raw list. --check ID: one check, exit 0/1.
    --pdf: build a test PDF. --smoke: one small real Claude Code run that starts `ra --help`."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:                                       # a Windows console may not be able to print every folder name
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    if "--pdf" in args:
        result = pdf_check()
        print(f"{'OK ' if result['ok'] else 'FIX'}  Test PDF: {result['detail']}")
        return 0 if result["ok"] else 1
    if "--smoke" in args:
        result = smoke_run()
        print("\n".join(result["log"]))
        print(f"\n{'OK ' if result['ok'] else 'FIX'}  Background run: " + (
            "Claude Code started `ra --help` by itself" if result["ok"] else
            result["error"] or ("refused: " + "; ".join(result["denials"]) if result["denials"] else "`ra --help` did not run")))
        return 0 if result["ok"] else 1
    checks = preflight()
    if "--check" in args:
        wanted = args[args.index("--check") + 1] if args.index("--check") + 1 < len(args) else ""
        return 0 if any(c["id"] == wanted and c["ok"] for c in checks) else 1
    if "--json" in args:
        print(json.dumps(checks, indent=2))
    else:
        text = render(checks, only_failed="--failed" in args)
        if text:
            print(text)
    return 0 if all(c["ok"] for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
