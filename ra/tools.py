"""Where the outside programs live on this computer: pdflatex, claude, Git Bash, and this app's own .venv.

The installer puts each tool in its usual per-user folder, and that folder is often NOT on PATH for an app
started from a Desktop shortcut. So every lookup tries PATH first and then the known folders.

Standard library only, on purpose: the launcher and the installer's last check import this before they know
that the app's packages are installed.
"""
from __future__ import annotations

import functools
import glob
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
PREFIX_ENV = "RESUME_AGENT_PREFIX"      # set to the folder given to the installer's --prefix (throwaway test installs)

INSTALL_HINT = "Run the installer again: double-click install.command on a Mac, or install.bat on Windows."
MISSING_LATEX = f"! pdflatex not found. The resume is typeset with LaTeX, which is not installed yet. {INSTALL_HINT}"


def venv_bin(root: Path | None = None) -> Path:
    """The folder holding this app's `python` and `ra`: .venv/bin, or .venv\\Scripts on Windows."""
    return (root or ROOT) / ".venv" / ("Scripts" if WINDOWS else "bin")


def venv_python(root: Path | None = None) -> Path:
    return venv_bin(root) / ("python.exe" if WINDOWS else "python")


def ra_command(root: Path | None = None) -> Path:
    return venv_bin(root) / ("ra.exe" if WINDOWS else "ra")


def _env_dir(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def _tex_places(exe: str) -> list[str]:
    """Glob patterns for a TeX program, TinyTeX's own default folders first."""
    home = Path.home()
    if WINDOWS:
        # TinyTeX goes to %APPDATA%, or to %ProgramData% when the user's folder name has a space or an
        # accent in it (https://tinytex.yihui.org/install-bin-windows.ps1).
        roots = [d / "TinyTeX" for d in (_env_dir("APPDATA"), _env_dir("ProgramData")) if d]
        out = [str(r / "bin" / "windows" / exe) for r in roots] + [str(r / "bin" / "*" / exe) for r in roots]
        local, programs = _env_dir("LOCALAPPDATA"), _env_dir("ProgramFiles")
        if local:
            out.append(str(local / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64" / exe))
        if programs:
            out.append(str(programs / "MiKTeX" / "miktex" / "bin" / "x64" / exe))
        return out + [rf"C:\texlive\*\bin\windows\{exe}"]
    return [str(home / "Library" / "TinyTeX" / "bin" / "*" / exe),      # TinyTeX on a Mac
            str(home / ".TinyTeX" / "bin" / "*" / exe),                  # TinyTeX on Linux
            f"/Library/TeX/texbin/{exe}",                                # MacTeX / BasicTeX
            f"/usr/local/texlive/*/bin/*/{exe}",
            f"/opt/homebrew/bin/{exe}", f"/usr/local/bin/{exe}"]


def _claude_places(exe: str) -> list[str]:
    home = Path.home()
    out = [str(home / ".local" / "bin" / exe)]                           # the native installer, every system
    if WINDOWS:
        local, appdata = _env_dir("LOCALAPPDATA"), _env_dir("APPDATA")
        if local:
            out.append(str(local / "Microsoft" / "WinGet" / "Links" / exe))
        if appdata:
            out.append(str(appdata / "npm" / "claude.cmd"))
        return out
    return out + [f"/opt/homebrew/bin/{exe}", f"/usr/local/bin/{exe}"]


def places(name: str) -> list[str]:
    """Every folder pattern `find` looks in after PATH, in order."""
    exe = f"{name}.exe" if WINDOWS else name
    out: list[str] = []
    prefix = _env_dir(PREFIX_ENV)
    if prefix:
        out += [str(prefix / "bin" / exe), str(prefix / "TinyTeX" / "bin" / "*" / exe),
                str(prefix / ".TinyTeX" / "bin" / "*" / exe)]
    if name == "claude":
        out += _claude_places(exe)
    elif name in ("pdflatex", "tlmgr", "kpsewhich"):
        out += _tex_places("tlmgr.bat" if WINDOWS and name == "tlmgr" else exe)
    elif name == "uv":
        out.append(str(Path.home() / ".local" / "bin" / exe))
    return out


def _runnable(path: str) -> bool:
    return os.path.isfile(path) and (WINDOWS or os.access(path, os.X_OK))


def find(name: str) -> str | None:
    """Full path of a program, or None. A --prefix test install wins, then PATH, then the usual folders."""
    prefix = _env_dir(PREFIX_ENV)
    patterns = places(name)
    first = [p for p in patterns if prefix and p.startswith(str(prefix))]
    for pattern in first:
        for hit in sorted(glob.glob(pattern)):
            if _runnable(hit):
                return hit
    on_path = shutil.which(name)
    if on_path:
        return on_path
    for pattern in patterns:
        for hit in sorted(glob.glob(pattern), reverse=True):             # newest TeX Live year first
            if _runnable(hit):
                return hit
    return None


@functools.lru_cache(maxsize=32)
def _version_of(path: str, stamp: float) -> str:
    try:
        proc = subprocess.run([path, "--version"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = (proc.stdout or proc.stderr or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def version(name: str) -> str:
    """First line of `<program> --version`, or "" when the program is missing or will not start.
    Remembered per file, so a program that is updated or installed later is asked again."""
    path = find(name)
    if not path:
        return ""
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        stamp = 0.0
    return _version_of(path, stamp)


def git_bash() -> str | None:
    """Git for Windows' bash.exe, which Claude Code needs for its Bash tool on Windows. None elsewhere."""
    if not WINDOWS:
        return None
    candidates: list[Path] = []
    told = _env_dir("CLAUDE_CODE_GIT_BASH_PATH")
    if told:
        candidates.append(told)
    git = shutil.which("git")
    if git:                                              # ...\Git\cmd\git.exe -> ...\Git\bin\bash.exe
        candidates.append(Path(git).resolve().parent.parent / "bin" / "bash.exe")
    for base in (_env_dir("ProgramFiles"), _env_dir("ProgramFiles(x86)"), _env_dir("ProgramW6432")):
        if base:
            candidates.append(base / "Git" / "bin" / "bash.exe")
    local = _env_dir("LOCALAPPDATA")
    if local:                                            # a per-user install (winget --scope user)
        candidates.append(local / "Programs" / "Git" / "bin" / "bash.exe")
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def env_beside(exe: str) -> dict:
    """The current environment with a program's own folder first on PATH. LaTeX starts helper programs
    that live next to it, and TinyTeX's folder is usually not on PATH."""
    env = dict(os.environ)
    here = os.path.dirname(exe)
    if here:
        env["PATH"] = here + (os.pathsep + env["PATH"] if env.get("PATH") else "")
    return env


def child_path(root: Path | None = None) -> str:
    """PATH for a program this app starts: this app's .venv first, so `ra` and `python` mean ours, then the
    folder Claude Code's own installer uses, then whatever PATH this app was started with."""
    parts = [str(venv_bin(root)), str(Path.home() / ".local" / "bin")]
    current = os.environ.get("PATH", "")
    return os.pathsep.join(parts + ([current] if current else []))
