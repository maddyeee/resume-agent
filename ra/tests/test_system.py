"""This computer's checks (web/system.py), finding programs (ra/tools.py), and the installer's fixed parts.

No bank, no real Claude login, no shared fixtures: programs are stand-ins and every path is under tmp_path.
The install scripts are only ever run here with --dry-run.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import fakeclaude
from ra import tools
from web import system

ROOT = tools.ROOT
MANIFEST = tomllib.loads((ROOT / "install" / "manifest.toml").read_text(encoding="utf-8"))
KEYS = {"id", "label", "ok", "detail", "fix", "fix_cmd"}


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A stand-in `claude`, first on PATH, signed in with a Max subscription."""
    fake = fakeclaude.install(tmp_path / "fakebin")
    monkeypatch.setenv("PATH", fake.on_path())
    monkeypatch.delenv(tools.PREFIX_ENV, raising=False)
    system.forget_account()
    yield fake
    system.forget_account()


@pytest.fixture
def healthy(cli, tmp_path, monkeypatch):
    """Everything a working computer has, as stand-ins: LaTeX, the `ra` command, a trusted folder."""
    found = {"claude": str(cli.path), "pdflatex": str(tmp_path / "tex" / "pdflatex")}
    versions = {"claude": "2.1.332 (Claude Code)", "pdflatex": "pdfTeX 3.141592653-2.6-1.40.27 (TeX Live 2026)"}
    monkeypatch.setattr(tools, "find", lambda name: found.get(name))
    monkeypatch.setattr(tools, "version", lambda name: versions.get(name, "") if found.get(name) else "")
    ra = tmp_path / "ra-command"
    ra.write_text("")
    monkeypatch.setattr(tools, "ra_command", lambda root=None: ra)
    state = tmp_path / "claude.json"
    state.write_text(json.dumps({"projects": {str(system.trust_key()): {"hasTrustDialogAccepted": True}}}))
    monkeypatch.setattr(system, "_claude_json", lambda: state)
    monkeypatch.setattr(tools, "git_bash", lambda: r"C:\Program Files\Git\bin\bash.exe" if tools.WINDOWS else None)
    return {"found": found, "versions": versions, "ra": ra, "state": state, "cli": cli}


def _by_id(checks):
    return {c["id"]: c for c in checks}


# ---------------------------------------------------------------- who is signed in
def test_account_is_what_claude_auth_status_says(cli):
    acct = system.account()
    assert acct["loggedIn"] is True and acct["authMethod"] == "claude.ai" and acct["subscriptionType"] == "max"
    assert os.path.samefile(acct["cli"], cli.path)
    assert system.account_problem(acct) == "" and system.plan_name(acct) == "Max"
    assert cli.calls()[0]["argv"] == ["auth", "status"]


def test_account_is_remembered_briefly_and_can_be_asked_again(cli):
    system.account(), system.account(), system.account()
    assert len(cli.calls()) == 1                                    # one question, then the remembered answer
    cli.set(auth=fakeclaude.SIGNED_OUT)
    assert system.account()["loggedIn"] is True                     # still the remembered one
    assert system.account(refresh=True)["loggedIn"] is False
    assert len(cli.calls()) == 2


def test_account_is_asked_without_api_keys_in_the_way(cli, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    system.account()
    env = cli.calls()[0]["env"]
    assert "ANTHROPIC_API_KEY" not in env and "CLAUDE_CODE_USE_BEDROCK" not in env


def test_account_never_raises(cli, monkeypatch):
    cli.set(auth={})                                                # an answer without `loggedIn`
    acct = system.account(refresh=True)
    assert acct["loggedIn"] is False and "error" in acct and "claude update" in system.account_problem(acct)

    monkeypatch.setattr(tools, "find", lambda name: str(cli.dir / "not-there"))      # a path that cannot be started
    acct = system.account(refresh=True)
    assert acct["loggedIn"] is False and acct["error"]

    monkeypatch.setattr(tools, "find", lambda name: None)           # Claude Code is not installed at all
    acct = system.account(refresh=True)
    assert acct == {"loggedIn": False, "cli": None, "error": "Claude Code is not installed"}
    assert "not installed" in system.account_problem(acct) and "installer" in system.account_problem(acct)


@pytest.mark.parametrize("acct, want", [
    ({"subscriptionType": "pro"}, "sonnet"), ({"subscriptionType": "Pro"}, "sonnet"),
    ({"subscriptionType": "max"}, None), ({"subscriptionType": "team"}, None),
    ({"subscriptionType": None}, None), ({}, None), (None, None),
])
def test_default_tailor_model(acct, want):
    assert system.default_tailor_model(acct) == want


def test_account_problem_in_plain_words():
    ok = {"cli": "/x/claude", "loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"}
    assert system.account_problem(ok) == ""
    out = system.account_problem({"cli": "/x/claude", "loggedIn": False, "authMethod": "none"})
    assert out.startswith("Sign in to Claude first: run `claude auth login`")
    key = system.account_problem(dict(ok, authMethod="api_key"))
    assert "an API key" in key and "not a Claude subscription" in key and "claude auth logout" in key


# ---------------------------------------------------------------- the checks
def test_preflight_on_a_working_computer(healthy):
    checks = system.preflight()
    assert [c["id"] for c in checks] == (["packages", "latex", "claude", "signed_in", "subscription", "trusted"]
                                         + (["git_bash"] if tools.WINDOWS else []))
    for c in checks:
        assert set(c) == KEYS and c["ok"] is True, c
        assert c["fix"] == "" and c["fix_cmd"] == "" and c["label"] and c["detail"]
    by = _by_id(checks)
    assert by["latex"]["detail"] == "pdfTeX 1.40.27 (TeX Live 2026)"
    assert by["claude"]["detail"] == "version 2.1.332" and by["subscription"]["detail"] == "Max plan"
    assert system.render(checks, only_failed=True) == "" and system.main([]) == 0


def test_preflight_says_how_to_fix_each_missing_thing(healthy, monkeypatch):
    healthy["found"].clear()                                        # no Claude Code, no LaTeX
    healthy["ra"].unlink()                                          # no `ra` command
    healthy["state"].write_text("{}")                               # folder never trusted
    monkeypatch.setattr(tools, "git_bash", lambda: None)            # (only looked at on Windows)
    system.forget_account()
    by = _by_id(system.preflight())
    assert not any(c["ok"] for c in by.values())
    for c in by.values():
        assert set(c) == KEYS and c["fix"].strip().endswith((".", "!")), c      # one plain sentence (or two)
    installer = "install.bat" if tools.WINDOWS else "install.sh"
    for name in ("packages", "latex", "claude"):
        assert "installer" in by[name]["fix"] and installer in by[name]["fix_cmd"]
        assert str(ROOT) in by[name]["fix_cmd"]                     # can be pasted from any folder
    assert "`ra` command is missing" in by["packages"]["detail"]
    assert by["signed_in"]["fix_cmd"] == "claude auth login" and by["subscription"]["fix_cmd"] == "claude auth login"
    assert str(system.trust_key()) in by["trusted"]["fix_cmd"] and by["trusted"]["fix_cmd"].endswith("claude")
    assert "Yes, I trust this folder" in by["trusted"]["fix"] and "will not accept it for you" in by["trusted"]["fix"]
    text = system.render(list(by.values()), only_failed=True)
    assert text.count("FIX") == len(by) and "claude auth login" in text and system.main(["--failed"]) == 1
    assert system.main(["--check", "trusted"]) == 1 and system.main(["--check", "no-such-check"]) == 1


def test_preflight_wants_a_recent_claude_code(healthy):
    assert tuple(int(x) for x in MANIFEST["claude_code"]["min_version"].split(".")) == system.MIN_CLAUDE
    healthy["versions"]["claude"] = "2.1.100 (Claude Code)"
    old = _by_id(system.preflight())["claude"]
    assert not old["ok"] and "2.1.100" in old["detail"] and old["fix_cmd"] == "claude update"
    healthy["versions"]["claude"] = ".".join(map(str, system.MIN_CLAUDE)) + " (Claude Code)"
    assert _by_id(system.preflight())["claude"]["ok"]
    healthy["versions"]["claude"] = "no version here"
    assert not _by_id(system.preflight())["claude"]["ok"]


def test_preflight_tells_a_subscription_from_an_api_key(healthy):
    healthy["cli"].set(auth=fakeclaude.API_KEY)
    by = _by_id(system.preflight())
    assert by["signed_in"]["ok"] and not by["subscription"]["ok"]
    assert "API key" in by["subscription"]["fix"] and by["subscription"]["fix_cmd"] == "claude auth logout"
    healthy["cli"].set(auth=fakeclaude.PRO)
    assert _by_id(system.preflight())["subscription"]["detail"] == "Pro plan"


def test_preflight_checks_git_bash_only_on_windows(healthy, monkeypatch):
    assert "git_bash" not in _by_id(system.preflight()) or tools.WINDOWS
    monkeypatch.setattr(tools, "WINDOWS", True)
    monkeypatch.setattr(tools, "git_bash", lambda: None)
    missing = _by_id(system.preflight())["git_bash"]
    assert not missing["ok"] and "Git for Windows" in missing["fix"] and "winget install --id Git.Git" in missing["fix_cmd"]
    monkeypatch.setattr(tools, "git_bash", lambda: r"C:\Program Files\Git\bin\bash.exe")
    assert _by_id(system.preflight())["git_bash"]["ok"]


def test_a_check_that_breaks_reports_itself_instead_of_raising(healthy, monkeypatch):
    def boom():
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(system, "_check_latex", boom)
    latex = _by_id(system.preflight())["latex"]
    assert not latex["ok"] and "disk on fire" in latex["detail"] and set(latex) == KEYS


def test_packages_check_names_what_is_missing(healthy, monkeypatch):
    monkeypatch.setattr(system, "PACKAGES", (("json", "json"), ("no_such_module_zz", "made-up-package")))
    packages = _by_id(system.preflight())["packages"]
    assert not packages["ok"] and packages["detail"] == "missing: made-up-package"


# ---------------------------------------------------------------- is this folder trusted
def test_trust_is_read_for_the_repository_root_and_only_an_exact_yes_counts(tmp_path, monkeypatch):
    repo = tmp_path / "Some Folder" / "resume-agent"
    (repo / ".git").mkdir(parents=True)
    (repo / "web").mkdir()
    assert system.trust_key(repo / "web") == repo.resolve() and system.trust_key(repo) == repo.resolve()
    state = tmp_path / "claude.json"
    monkeypatch.setattr(system, "_claude_json", lambda: state)
    assert system.trusted(repo) is False                            # no file at all
    for content in ("not json", "[]", '{"projects": []}',
                    json.dumps({"projects": {str(repo.resolve()): {"hasTrustDialogAccepted": False}}}),
                    json.dumps({"projects": {str(repo.resolve().parent): {"hasTrustDialogAccepted": True}}})):   # a parent is not enough
        state.write_text(content)
        assert system.trusted(repo) is False, content
    state.write_text(json.dumps({"projects": {str(repo.resolve()): {"hasTrustDialogAccepted": True}}}))
    assert system.trusted(repo) is True and system.trusted(repo / "web") is True
    assert str(repo.resolve()) in system.trust_fix(repo) and str(repo.resolve()) in system.trust_command(repo)


def test_windows_paths_match_whatever_their_slashes_and_case():
    assert system._same_path(r"C:\Users\Sam\Desktop\resume-agent", "c:/users/sam/desktop/resume-agent/")
    assert not system._same_path(r"C:\Users\Sam\Desktop\resume-agent", "C:/Users/Sam/Desktop")
    if not tools.WINDOWS:
        assert not system._same_path("/Users/sam/App", "/users/sam/app")       # elsewhere, case counts


def test_the_trust_file_follows_claude_config_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert system._claude_json() == Path.home() / ".claude.json"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert system._claude_json() == tmp_path / ".claude.json"


# ---------------------------------------------------------------- open a folder, on each system
def test_open_folder_uses_each_systems_own_way_and_never_raises(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(tools, "WINDOWS", False)
    monkeypatch.setattr(system.subprocess, "run", lambda cmd, **kw: seen.append(("run", cmd)))
    monkeypatch.setattr(system.subprocess, "Popen", lambda cmd, **kw: seen.append(("popen", cmd)))
    monkeypatch.setattr(system.sys, "platform", "darwin")
    assert system.open_folder(tmp_path) is True and seen[-1] == ("run", ["open", str(tmp_path)])
    monkeypatch.setattr(system.sys, "platform", "linux")
    assert system.open_folder(tmp_path) is True and seen[-1] == ("popen", ["xdg-open", str(tmp_path)])
    monkeypatch.setattr(tools, "WINDOWS", True)
    monkeypatch.setattr(system.os, "startfile", lambda target: seen.append(("startfile", target)), raising=False)
    assert system.open_folder(tmp_path) is True and seen[-1] == ("startfile", str(tmp_path))

    def missing(*a, **kw):
        raise FileNotFoundError("no file manager")
    monkeypatch.setattr(system.os, "startfile", missing, raising=False)
    assert system.open_folder(tmp_path) is False
    monkeypatch.setattr(tools, "WINDOWS", False)
    monkeypatch.setattr(system.subprocess, "Popen", missing)
    assert system.open_folder(tmp_path) is False


# ---------------------------------------------------------------- finding programs (ra/tools.py)
def test_the_venv_folder_is_named_per_system(monkeypatch):
    monkeypatch.setattr(tools, "WINDOWS", False)
    assert tools.venv_bin() == ROOT / ".venv" / "bin" and tools.venv_python().name == "python"
    assert tools.ra_command().name == "ra"
    monkeypatch.setattr(tools, "WINDOWS", True)
    assert tools.venv_bin() == ROOT / ".venv" / "Scripts" and tools.venv_python().name == "python.exe"
    assert tools.ra_command().name == "ra.exe"


def test_child_path_puts_this_apps_venv_first_and_keeps_the_rest(monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join(["first", "second"]))
    parts = tools.child_path().split(os.pathsep)
    assert parts[0] == str(tools.venv_bin()) and parts[-2:] == ["first", "second"]
    assert str(Path.home() / ".local" / "bin") in parts


def _program(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    path.chmod(0o755)
    return path


def test_programs_are_found_in_their_usual_folders_when_path_is_short(tmp_path, monkeypatch):
    """A Desktop shortcut starts the app with a short PATH: TinyTeX and Claude Code are not on it."""
    home, empty = tmp_path / "home", tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv(tools.PREFIX_ENV, raising=False)
    exe = ".exe" if tools.WINDOWS else ""
    if tools.WINDOWS:
        monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
        tex = _program(home / "AppData" / "Roaming" / "TinyTeX" / "bin" / "windows" / "pdflatex.exe")
    else:
        tex = _program(home / "Library" / "TinyTeX" / "bin" / "universal-darwin" / "pdflatex")
    claude = _program(home / ".local" / "bin" / f"claude{exe}")
    assert tools.find("pdflatex") == str(tex) and tools.find("claude") == str(claude)

    on_path = _program(empty / f"claude{exe}")                      # PATH wins over the usual folders
    assert tools.find("claude") == shutil.which("claude") and os.path.samefile(tools.find("claude"), on_path)

    prefix = tmp_path / "throwaway"                                 # ... and a test install wins over PATH
    in_prefix = _program(prefix / ("TinyTeX" if tools.WINDOWS else ".TinyTeX") / "bin" / "any-arch" / f"pdflatex{exe}")
    monkeypatch.setenv(tools.PREFIX_ENV, str(prefix))
    assert tools.find("pdflatex") == str(in_prefix)


def test_version_is_the_first_line_and_is_empty_for_a_missing_program(cli, monkeypatch):
    assert tools.version("claude") == "2.1.332 (Claude Code)"
    monkeypatch.setattr(tools, "find", lambda name: None)
    assert tools.version("claude") == "" and tools.version("pdflatex") == ""


def test_git_bash_is_looked_for_only_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WINDOWS", False)
    assert tools.git_bash() is None
    monkeypatch.setattr(tools, "WINDOWS", True)
    bash = tmp_path / "Git" / "bin" / "bash.exe"
    monkeypatch.setenv("CLAUDE_CODE_GIT_BASH_PATH", str(bash))
    monkeypatch.setattr(shutil, "which", lambda name, *a, **kw: None)
    for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / "nothing"))
    assert tools.git_bash() is None                                  # named, but not there
    _program(bash)
    assert tools.git_bash() == str(bash)
    monkeypatch.delenv("CLAUDE_CODE_GIT_BASH_PATH")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))      # a per-user install
    per_user = _program(tmp_path / "Local" / "Programs" / "Git" / "bin" / "bash.exe")
    assert tools.git_bash() == str(per_user)


def test_a_missing_latex_points_at_the_installer(tmp_path, monkeypatch):
    from ra import build
    monkeypatch.setattr(tools, "find", lambda name: None)
    tex = tmp_path / "x.tex"
    tex.write_text(r"\documentclass{article}\begin{document}x\end{document}")
    ok, log = build._pdflatex(tex)
    assert ok is False and log.startswith("! pdflatex not found")
    assert "installer" in log and "install.command" in log and "install.bat" in log and "MacTeX" not in log
    assert build.engine() == ""


# ---------------------------------------------------------------- packaging and settings
def test_ra_is_an_installed_command_and_the_only_shell_rule():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["name"] == "resume-agent" and project["project"]["scripts"] == {"ra": "ra.__main__:main"}
    assert set(project["tool"]["setuptools"]["packages"]) == {"ra", "web"}
    wanted = {re.split(r"[<>=!~ ]", line.strip())[0].lower() for line in
              (ROOT / "requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")}
    listed = project["project"]["dependencies"] + project["project"]["optional-dependencies"]["dev"]
    assert wanted <= {re.split(r"[<>=!~ ]", dep)[0].lower() for dep in listed}

    allow = json.loads((ROOT / ".claude" / "settings.json").read_text())["permissions"]["allow"]
    assert [rule for rule in allow if rule.startswith("Bash(")] == ["Bash(ra *)"]


def test_data_and_local_files_are_ignored_by_git():
    ignored = (ROOT / ".gitignore").read_text().split()
    for entry in (".venv/", "/bank/", "/applications/", "/config.local.yaml", "install.log", "__pycache__/",
                  ".pytest_cache/", "*.egg-info/", ".DS_Store"):
        assert entry in ignored, entry


def test_git_leaves_out_this_persons_data_but_not_the_made_up_people(tmp_path):
    """Written as "bank/" (no leading slash) the rule also hid examples/<person>/bank/: an upload silently left the
    made-up people out, and a fresh copy could not run its own tests. This asks git itself, in an empty repository
    that has only this ignore file, so it also runs in a copy that was downloaded as a ZIP."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    shutil.copy(ROOT / ".gitignore", tmp_path / ".gitignore")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    def left_out(path: str) -> bool:
        return subprocess.run(["git", "check-ignore", "-q", path], cwd=tmp_path).returncode == 0

    for mine in ("bank/profile.yaml", "applications/Acme/Analyst/jd.md", "config.local.yaml", ".venv/bin/python",
                 ".claude/settings.local.json"):
        assert left_out(mine), f"{mine} would be uploaded"
    for shared in ("examples/alex/bank/profile.yaml", "examples/sam/bank/projects/spending-survey.yaml",
                   "examples/jordan/app/jd.md", "ra/bank.py", ".claude/settings.json"):
        assert not left_out(shared), f"{shared} would be missing from an upload"


def test_line_endings_are_right_for_each_kind_of_script():
    attributes = (ROOT / ".gitattributes").read_text()
    for pattern, eol in (("*.sh", "lf"), ("*.command", "lf"), ("*.py", "lf"), ("*.bat", "crlf"), ("*.ps1", "crlf")):
        assert re.search(rf"^{re.escape(pattern)}\s+text eol={eol}$", attributes, re.M), pattern
    for name in ("install.bat", "start.bat", "install.ps1"):
        raw = (ROOT / name).read_bytes()
        assert raw.isascii(), f"{name}: Windows PowerShell 5.1 and cmd read these as ANSI"
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), f"{name} must use CRLF"
    for name in ("install.sh", "install.command", "start.command", "start.py"):
        raw = (ROOT / name).read_bytes()
        assert b"\r" not in raw, f"{name} must use LF"
        if not tools.WINDOWS:
            assert os.access(ROOT / name, os.X_OK), f"{name} must be executable (double-click)"


# ---------------------------------------------------------------- the installer
def test_the_manifest_covers_every_latex_package_the_templates_load():
    tex = MANIFEST["tinytex"]
    used = set()
    for template in (ROOT / "templates").glob("*.tex.j2"):
        used |= set(re.findall(r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]+)\}", template.read_text()))
        used |= set(re.findall(r"\\input\{([^}]+)\}", template.read_text()))
    used = {name.strip() for group in used for name in group.split(",")}
    assert used, "no \\usepackage lines found: has the template folder moved?"
    missing = used - set(tex["provides"])
    assert not missing, f"templates use {sorted(missing)}: add them to [tinytex.provides] and packages in install/manifest.toml"
    assert {tex["provides"][name] for name in used} <= set(tex["packages"])
    assert {"enumitem.sty", "hyphenat.sty"} <= set(tex["files"])     # the two that the bundle does not bring


def test_the_manifest_pins_every_version_and_the_scripts_hold_none():
    for section, key in (("uv", "version"), ("python", "version"), ("claude_code", "version"),
                         ("claude_code", "min_version"), ("tinytex", "version"), ("tinytex", "bundle"), ("git", "winget_id")):
        assert re.fullmatch(r"[A-Za-z0-9.\-]+", MANIFEST[section][key]), (section, key)
    pinned, floor = (tuple(int(x) for x in MANIFEST["claude_code"][k].split(".")) for k in ("version", "min_version"))
    assert pinned >= floor
    for name in ("install.sh", "install.ps1"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for section in ("uv", "claude_code", "tinytex"):
            assert MANIFEST[section]["version"] not in text, f"{name} repeats a version that belongs in the manifest"


@pytest.mark.parametrize("name, sources", [
    ("install.sh", ["https://astral.sh/uv/", "https://docs.astral.sh/uv/", "https://claude.ai/install.sh",
                    "https://code.claude.com/docs/en/setup", "https://tinytex.yihui.org/install-bin-unix.sh",
                    "https://yihui.org/tinytex/"]),
    ("install.ps1", ["https://astral.sh/uv/", "https://docs.astral.sh/uv/", "https://claude.ai/install.ps1",
                     "https://code.claude.com/docs/en/setup", "https://tinytex.yihui.org/install-bin-windows.ps1",
                     "https://yihui.org/tinytex/", "https://git-scm.com/install/windows", "winget"]),
])
def test_each_installer_uses_the_official_sources_and_leaves_your_data_alone(name, sources):
    text = (ROOT / name).read_text(encoding="utf-8")
    for source in sources:
        assert source in text, f"{name}: {source}"
    assert "--dry-run" in text and "--prefix" in text and "--yes" in text and "install.log" in text
    for word in ("bank", "applications"):                            # the two data folders are never named, so never touched
        assert word not in text.lower(), f"{name} mentions {word}"
    for line in text.splitlines():
        code = line.split("#", 1)[0]
        assert not re.search(r"\brm\s+-rf?\b|Remove-Item\b.*-Recurse|\brd\b\s+/s", code), f"{name}: {line.strip()}"


def test_the_windows_wrapper_relaxes_the_policy_for_one_process_only():
    bat = (ROOT / "install.bat").read_text()
    assert re.search(r"powershell(\.exe)? .*-ExecutionPolicy Bypass .*-File \"%~dp0install\.ps1\" %\*", bat)
    assert "Set-ExecutionPolicy" not in bat and "Set-ExecutionPolicy" not in (ROOT / "install.ps1").read_text()


@pytest.mark.skipif(tools.WINDOWS or shutil.which("bash") is None, reason="needs bash (Mac or Linux)")
def test_a_dry_run_prints_the_commands_and_changes_nothing(tmp_path):
    prefix = tmp_path / "throw away"                                 # a space, as in many real folder names
    log = ROOT / "install.log"
    before = (log.stat().st_mtime_ns, log.stat().st_size) if log.exists() else None
    out = subprocess.run(["bash", str(ROOT / "install.sh"), "--dry-run", "--prefix", str(prefix)],
                         capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, cwd=tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    text = out.stdout
    uv, tex = MANIFEST["uv"]["version"], MANIFEST["tinytex"]
    assert f"would run: curl -LsSf https://astral.sh/uv/{uv}/install.sh | env UV_UNMANAGED_INSTALL=" in text \
        or f"would run: wget -qO- https://astral.sh/uv/{uv}/install.sh | env UV_UNMANAGED_INSTALL=" in text
    assert f"uv venv --python {MANIFEST['python']['version']} " in text and "uv pip install --python " in text and " -e ." in text
    assert f"TINYTEX_VERSION={tex['version']} TINYTEX_INSTALLER={tex['bundle']} TINYTEX_DIR=" in text
    assert '"https://tinytex.yihui.org/install-bin-unix.sh" | env ' in text
    assert "tlmgr install " + " ".join(tex["packages"]) in text
    assert "throw\\ away" in text                                    # paths with spaces are quoted in what would run
    assert "Dry run finished. Nothing was changed." in text and "PROBLEM" not in text
    assert not prefix.exists(), "a dry run created the test folder"
    assert ((log.stat().st_mtime_ns, log.stat().st_size) if log.exists() else None) == before, "a dry run wrote install.log"


@pytest.mark.skipif(tools.WINDOWS or shutil.which("bash") is None, reason="needs bash (Mac or Linux)")
def test_the_shell_reader_and_python_agree_on_the_manifest(tmp_path):
    script = ('eval "$(sed -n \'/^manifest() {/,/^}/p\' "$1")"; MANIFEST="$2"; '
              'for pair in "uv version" "python version" "claude_code version" "claude_code min_version" '
              '"git winget_id" "tinytex version" "tinytex bundle" "tinytex packages" "tinytex files"; do '
              'set -- "$1" "$2" $pair; printf "%s.%s=%s\\n" "$3" "$4" "$(manifest "$3" "$4")"; done')
    out = subprocess.run(["bash", "-c", script, "bash", str(ROOT / "install.sh"), str(ROOT / "install" / "manifest.toml")],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    read = dict(line.split("=", 1) for line in out.stdout.splitlines())
    for dotted, value in read.items():
        section, key = dotted.split(".")
        want = MANIFEST[section][key]
        assert value == (" ".join(want) if isinstance(want, list) else want), dotted
    assert len(read) == 9


# ---------------------------------------------------------------- the launcher
def test_the_launcher_explains_itself_when_nothing_is_installed(tmp_path):
    shutil.copy(ROOT / "start.py", tmp_path / "start.py")            # a folder with no .venv
    out = subprocess.run([sys.executable, str(tmp_path / "start.py")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 1 and "not set up" in out.stdout
    assert ("install.bat" if tools.WINDOWS else "install.command") in out.stdout


def _launcher(monkeypatch, listening, ours=True):
    """start.py as a module, with the browser, the .venv questions and the web app replaced by recorders."""
    import importlib.util
    monkeypatch.setattr(sys, "dont_write_bytecode", True)           # leave no __pycache__ beside start.py
    spec = importlib.util.spec_from_file_location("start_launcher", ROOT / "start.py")
    start = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(start)
    seen = {"opened": [], "started": [], "asked": []}
    answers = iter(listening)

    def ask_venv(*args, timeout=60):
        seen["asked"].append(args)
        said = "FIX  LaTeX (pdflatex): not found\n" if args[:2] == ("-m", "web.system") else "127.0.0.1 5999\n"
        return subprocess.CompletedProcess(args, 1, stdout=said, stderr="")

    def call(cmd, cwd=None, env=None):
        seen["started"].append((cmd, cwd))
        seen["port"] = int((env or {}).get("RA_PORT", 5999))
        start.open_when_ready("127.0.0.1", seen["port"], f"http://127.0.0.1:{seen['port']}", seconds=2)   # what the helper thread does
        return 0
    monkeypatch.setattr(start, "is_this_app", lambda url: ours)
    monkeypatch.setattr(start, "ask_venv", ask_venv)
    monkeypatch.setattr(start, "listening", lambda host, port: next(answers, True))
    monkeypatch.setattr(start.webbrowser, "open", lambda url: seen["opened"].append(url))
    monkeypatch.setattr(start.subprocess, "call", call)
    monkeypatch.setattr(start.threading, "Thread", lambda **kw: type("NoThread", (), {"start": lambda self: None})())
    monkeypatch.setattr(start, "VENV_PYTHON", Path(sys.executable))                      # "the .venv exists"
    monkeypatch.chdir(ROOT)
    return start, seen


def test_the_launcher_starts_the_app_with_the_venv_python_and_opens_the_browser(monkeypatch, capsys):
    start, seen = _launcher(monkeypatch, listening=[False, False, True])       # free port, then the app comes up
    assert start.main() == 0
    assert seen["started"] == [([sys.executable, "-m", "web"], ROOT)]
    assert seen["opened"] == ["http://127.0.0.1:5999"]                         # the port comes from the app's settings
    out = capsys.readouterr().out
    assert "still needs fixing" in out and "LaTeX (pdflatex): not found" in out and "Keep this window open" in out


def test_the_launcher_does_not_start_a_second_copy(monkeypatch, capsys):
    start, seen = _launcher(monkeypatch, listening=[True])
    assert start.main() == 0
    assert seen["started"] == [] and seen["opened"] == ["http://127.0.0.1:5999"]
    assert "already running" in capsys.readouterr().out


def test_the_launcher_moves_to_a_free_port_when_another_program_holds_the_usual_one(monkeypatch, capsys):
    start, seen = _launcher(monkeypatch, listening=[True, False, True], ours=False)   # 5999 taken, 6000 free, then the app is up
    assert start.main() == 0
    assert len(seen["started"]) == 1 and seen["port"] == 6000 and seen["opened"] == ["http://127.0.0.1:6000"]
    out = capsys.readouterr().out
    assert "Another program is using port 5999" in out and "already running" not in out


def test_the_status_page_says_which_app_is_answering(monkeypatch):
    import web.app as A
    data = A.app.test_client().get("/status.json", base_url=f"http://127.0.0.1:{A.PORT}").get_json()
    assert data["app"] == "resume-agent"                                     # what start.py looks for


# ---------------------------------------------------------------- the two trials: a test PDF, one small real run
def test_the_test_pdf_uses_the_resume_templates_own_preamble():
    tex = system._probe_tex()
    assert "\\VAR{" not in tex and "\\BLOCK{" not in tex and "%#" not in tex       # nothing left for Jinja to fill in
    assert tex.lstrip().startswith("\\documentclass") and tex.rstrip().endswith("\\end{document}")
    template = (ROOT / "templates" / "resume.tex.j2").read_text(encoding="utf-8")
    for package in re.findall(r"\\usepackage(?:\[[^\]]*\])?\{([^}]+)\}", template):
        assert f"{{{package}}}" in tex, f"the test PDF would not notice a missing {package}"


def test_the_test_pdf_reports_a_missing_latex_and_a_broken_one(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "find", lambda name: None)
    missing = system.pdf_check()
    assert missing["ok"] is False and "installer" in missing["detail"]
    monkeypatch.setattr(tools, "find", lambda name: sys.executable)       # a program that is not LaTeX at all
    assert system.pdf_check()["ok"] is False
    monkeypatch.setattr(tools, "find", lambda name: str(tmp_path / "gone"))
    assert system.pdf_check()["ok"] is False                              # cannot even be started: still no exception


@pytest.mark.skipif(tools.find("pdflatex") is None, reason="LaTeX is not installed here")
def test_the_test_pdf_builds_with_the_installed_latex(capsys):
    result = system.pdf_check()
    assert result["ok"] is True and "test PDF was built" in result["detail"], result
    assert system.main(["--pdf"]) == 0 and "OK   Test PDF" in capsys.readouterr().out


def test_the_trial_run_asks_claude_code_to_start_ra_and_reads_the_outcome(cli):
    asked = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ra --help"}}]}}
    cli.set(runs=[{"lines": [fakeclaude.INIT, asked, fakeclaude.OK]}])
    result = system.smoke_run(seconds=30)
    assert result["ok"] is True and result["status"] == "done" and result["denials"] == []
    argv = cli.runs()[0]["argv"]
    assert "ra --help" in argv[1] and argv[argv.index("--model") + 1] == "haiku"     # the smallest model, one command
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"

    refused = {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "ra --help"}}
    cli.set(runs=[{"lines": [fakeclaude.INIT, asked, dict(fakeclaude.OK, permission_denials=[refused])]}])
    result = system.smoke_run(seconds=30)
    assert result["ok"] is False and result["denials"] == ["$ ra --help"]

    cli.set(auth=fakeclaude.SIGNED_OUT)
    system.forget_account()
    result = system.smoke_run(seconds=30)
    assert result["ok"] is False and "claude auth login" in result["error"] and len(cli.runs()) == 2


# ---------------------------------------------------------------- the installer's own helpers, one at a time
# The install scripts are never run for real in tests. These take single functions out of install.sh and try
# them alone, so the parts a dry run skips (running a command, logging it, noticing that it failed) are covered.
def _shell_functions(*names: str) -> str:
    return "".join(f"eval \"$(sed -n '/^{name}() {{/,/^}}/p' \"$INSTALL_SH\")\"; " for name in names)


def _bash(script: str, tmp_path, **env) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", "set -u; " + script], capture_output=True, text=True, timeout=60, cwd=tmp_path,
                          env={**os.environ, "INSTALL_SH": str(ROOT / "install.sh"), "LOG": str(tmp_path / "log.txt"), **env})


@pytest.mark.skipif(tools.WINDOWS or shutil.which("bash") is None, reason="needs bash (Mac or Linux)")
@pytest.mark.parametrize("have, need, newer", [("2.1.332", "2.1.318", True), ("2.1.318", "2.1.318", True),
                                              ("2.1.99", "2.1.318", False), ("2.2.0", "2.1.318", True),
                                              ("10.0.0", "9.9.9", True), ("", "2.1.318", False), ("1.9", "1.10", False)])
def test_the_installer_compares_versions_as_numbers(tmp_path, have, need, newer):
    out = subprocess.run(["bash", "-c", "set -u; " + _shell_functions("version_ge")
                          + 'if version_ge "$1" "$2"; then echo yes; else echo no; fi', "bash", have, need],
                         capture_output=True, text=True, timeout=60, env={**os.environ, "INSTALL_SH": str(ROOT / "install.sh")})
    assert out.stdout.strip() == ("yes" if newer else "no"), out.stderr


@pytest.mark.skipif(tools.WINDOWS or shutil.which("bash") is None, reason="needs bash (Mac or Linux)")
def test_the_installer_runs_logs_and_notices_failure(tmp_path):
    helpers = _shell_functions("say", "run")
    log = tmp_path / "log.txt"

    ok = _bash(helpers + 'DRY=0; run "echo hello; echo problem >&2"; echo "status=$?"', tmp_path)
    assert "status=0" in ok.stdout and "hello" in ok.stdout
    assert "$ echo hello" in log.read_text() and "hello" in log.read_text() and "problem" in log.read_text()

    failed = _bash(helpers + 'DRY=0; run "echo before; false"; echo "status=$?"', tmp_path)
    assert "status=1" in failed.stdout

    # A download that fails must not look like success just because the shell after the pipe ran fine.
    piped = _bash(helpers + 'DRY=0; run "false | sh"; echo "status=$?"', tmp_path)
    assert "status=1" in piped.stdout

    marker = tmp_path / "made"
    log.unlink()
    dry = _bash(helpers + f'DRY=1; run "touch {marker}"; echo "status=$?"', tmp_path)
    assert f"would run: touch {marker}" in dry.stdout and "status=0" in dry.stdout
    assert not marker.exists() and not log.exists(), "a dry run ran the command or wrote the log"


@pytest.mark.skipif(tools.WINDOWS or shutil.which("bash") is None or tools.find("pdflatex") is None,
                    reason="needs bash and an installed LaTeX")
def test_the_installer_can_tell_which_latex_files_are_missing(tmp_path):
    files = " ".join(MANIFEST["tinytex"]["files"])
    script = _shell_functions("missing_tex_files") + 'TEX_FILES="$1 no-such-file-zz.sty"; missing_tex_files "$2"'
    out = subprocess.run(["bash", "-c", "set -u; " + script, "bash", files, tools.find("pdflatex")],
                         capture_output=True, text=True, timeout=120, env={**os.environ, "INSTALL_SH": str(ROOT / "install.sh")})
    assert out.stdout.strip() == "no-such-file-zz.sty", out.stdout + out.stderr     # the real ones are all found here
