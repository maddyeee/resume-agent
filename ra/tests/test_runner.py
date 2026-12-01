"""The background runner (web/runner.py) against a stand-in `claude` that runs on Mac, Linux and Windows.

Nothing here needs a bank, a real Claude login, or the shared fixtures: each test gets a stand-in CLI first
on PATH (ra/tests/fakeclaude.py) and reads back what the runner started it with.
"""
from __future__ import annotations

import os
import subprocess
import time

import pytest

import fakeclaude
import web.runner as R
from fakeclaude import INIT, OK
from ra import tools
from web import system

OPUS_NOT_IN_PLAN = ("Claude Opus is not available with the Claude Pro plan. If you have updated your subscription "
                    "plan recently, run /logout and /login for the plan to take effect.")
LIMIT_HIT = {"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error_status": 429,
             "result": "You've hit your session limit · resets 3:45pm"}


def _wait(cond, seconds=15.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                   # a child that was killed but not collected yet still has an entry
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    except OSError:
        return True
    return bool(state) and not state.startswith("Z")


def _flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A stand-in `claude`, first on PATH, signed in with a Max subscription. Nothing is remembered between tests."""
    fake = fakeclaude.install(tmp_path / "fakebin")
    monkeypatch.setenv("PATH", fake.on_path())
    monkeypatch.delenv(tools.PREFIX_ENV, raising=False)
    monkeypatch.setattr(R, "CLAUDE", None)
    system.forget_account()
    yield fake
    system.forget_account()


def _runner(**models) -> R.Runner:
    r = R.Runner()
    r.models = {"analyze": "sonnet", "tailor": "sonnet", **models}
    return r


# ---------------------------------------------------------------- usage limit: pause, then continue the same session
def test_a_run_that_hits_the_usage_limit_pauses_and_resumes_its_session(cli, monkeypatch):
    reset = int(time.time()) + 3                       # long enough to observe the pause, short enough for a test
    limit = {"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "resetsAt": reset, "rateLimitType": "five_hour",
        "unifiedWindows": {"five_hour": {"utilization": 1.0}, "seven_day": {"utilization": 0.41}}}}
    cli.set(runs=[{"lines": [INIT, limit, LIMIT_HIT], "exit": 1},          # first call: stopped by the limit
                  {"lines": [INIT, OK], "exit": 0}])                       # second call: the resumed session
    monkeypatch.setattr(R, "LIMIT_GRACE", 0)
    r = _runner()
    done = []
    job = r.submit("tailor", "/tailor x", on_done=done.append)
    assert _wait(lambda: job.status == "paused") and r.paused() and job.active and not done
    assert r.usage_windows() == [{"label": "5-hour", "percent": 100}, {"label": "7-day", "percent": 41}]
    assert _wait(lambda: bool(done)) and job.status == "done" and job.limit_retries == 1 and job.result == "finished"
    first, second = (c["argv"] for c in cli.runs())
    assert first[:2] == ["-p", "/tailor x"] and "--resume" not in first
    assert second[:2] == ["-p", R.CONTINUE_PROMPT] and _flag(second, "--resume") == "sid-1"    # same session, not a fresh start
    assert "/tailor x" not in second
    assert any("PAUSED" in line for line in job.log) and any("resumed" in line for line in job.log)


def test_queued_runs_wait_out_a_pause_and_a_paused_run_can_be_cancelled(cli):
    r = _runner()
    r.pause(None)                                     # no reset time known: falls back to a fixed wait
    assert r.paused_until - time.time() > 60
    a, b = r.submit("analyze", "/analyze x"), r.submit("analyze", "/analyze y")
    time.sleep(0.4)
    assert a.status == b.status == "queued" and cli.runs() == []
    assert r.cancel(b.id)
    r.resume_now()
    assert _wait(lambda: a.status == "done") and b.status == "cancelled" and _wait(lambda: bool(b.finished_at))
    assert [c["argv"][1] for c in cli.runs()] == ["/analyze x"]


def test_an_ordinary_failure_is_not_retried(cli):
    cli.set(runs=[{"lines": [INIT, {"type": "result", "subtype": "error_during_execution", "is_error": True,
                                    "result": "tool crashed"}], "exit": 1}])
    r = _runner()
    job = r.submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "error") and job.limit_retries == 0 and not r.paused()
    assert job.error == "tool crashed" and len(cli.runs()) == 1


@pytest.mark.parametrize("words", ["You've hit your session limit · resets 3:45pm", "You've hit your weekly limit · resets Mon 12:00am",
                                   "You've hit your Opus limit · resets 3:45pm", "Claude usage limit reached", "rate_limit_error"])
def test_every_documented_limit_wording_is_a_limit(words):
    assert R.LIMIT_TEXT.search(words) and not R.MODEL_UNAVAILABLE.search(words)


# ---------------------------------------------------------------- what each stage may touch
def test_stage_runs_get_no_sub_agents_and_no_bank_writes(cli):
    for stage in ("analyze", "tailor", "recruiters", "outreach", "followup", "interview_prep"):
        assert {"Agent", "Edit(/bank/**)", "Write(/bank/**)"} <= set(R.STAGE_DENY[stage])
    for stage in ("add_project", "import_resume", "gap_spec"):          # these exist to write the bank or its ideas
        assert R.STAGE_DENY[stage] == ["Agent"]
    r = _runner(import_resume="sonnet")
    tailor, imported = r.submit("tailor", "/tailor x"), r.submit("import_resume", "/import-resume")
    assert _wait(lambda: tailor.status == imported.status == "done")
    by_prompt = {c["argv"][1]: c["argv"] for c in cli.runs()}
    denied = by_prompt["/tailor x"][by_prompt["/tailor x"].index("--disallowedTools") + 1:]
    assert denied == ["Edit(/bank/**)", "Write(/bank/**)", "Agent"]
    assert by_prompt["/import-resume"][-2:] == ["--disallowedTools", "Agent"]


# ---------------------------------------------------------------- stop a run and everything it started
def test_cancel_stops_a_running_job_and_its_children(cli):
    cli.set(runs=[{"lines": [INIT], "sleep": 60, "spawn": True}])
    r = _runner()
    done = []
    job = r.submit("tailor", "/tailor x", on_done=done.append)
    pid_file = cli.dir / fakeclaude.CHILD_PID
    assert _wait(lambda: job.status == "running" and job.proc is not None and pid_file.exists() and pid_file.read_text())
    child = int(pid_file.read_text())
    assert _alive(child)
    assert r.cancel(job.id)
    assert _wait(lambda: bool(done)), "the run did not end: something it started was still holding its output open"
    assert job.status == "cancelled" and job.proc.poll() is not None
    assert _wait(lambda: not _alive(child), 5), "a process the run started outlived the cancel"
    assert any("CANCELLED" in line for line in job.log)
    assert not r.cancel(job.id)                                         # nothing left to cancel


def test_stopping_is_done_per_system_and_never_raises(monkeypatch):
    class Running:
        pid = 4242
        killed = terminated = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True

        def terminate(self):
            self.terminated = True

    seen = []
    monkeypatch.setattr(tools, "WINDOWS", True)
    monkeypatch.setattr(R.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    proc = Running()
    R.stop_tree(proc)
    assert seen == [["taskkill", "/PID", "4242", "/T", "/F"]] and not proc.killed
    assert R._own_group() == {"creationflags": 0x00000200}             # CREATE_NEW_PROCESS_GROUP

    def no_taskkill(cmd, **kw):
        raise FileNotFoundError("taskkill")
    monkeypatch.setattr(R.subprocess, "run", no_taskkill)
    R.stop_tree(proc)                                                   # falls back, does not raise
    assert proc.killed

    monkeypatch.setattr(tools, "WINDOWS", False)
    assert R._own_group() == {"start_new_session": True}

    def gone(pid, sig):
        raise ProcessLookupError()
    monkeypatch.setattr(R.os, "killpg", gone, raising=False)
    posix = Running()
    R.stop_tree(posix)                                                  # the process group is already gone
    assert posix.terminated
    R.stop_tree(None)                                                   # a job that never started


# ---------------------------------------------------------------- whose login: checked before anything runs
def test_not_signed_in_is_refused_before_any_run(cli):
    cli.set(auth=fakeclaude.SIGNED_OUT)
    r = _runner()
    done = []
    job = r.submit("tailor", "/tailor x", on_done=done.append)
    assert _wait(lambda: bool(done)) and job.status == "error"
    assert "Sign in to Claude first: run `claude auth login`" in job.error
    assert cli.runs() == [], "a run was started for someone who is not signed in"
    assert any("ERROR" in line and "claude auth login" in line for line in job.log)


@pytest.mark.parametrize("auth, words", [
    (fakeclaude.API_KEY, "an API key"),
    ({"loggedIn": True, "authMethod": "third_party", "apiProvider": "bedrock"}, "another provider"),
    ({"loggedIn": True, "authMethod": "oauth_token"}, "a long-lived token"),
])
def test_a_login_that_is_not_a_claude_subscription_is_refused_before_any_run(cli, auth, words):
    cli.set(auth=auth)
    job = _runner().submit("tailor", "/tailor x")
    assert _wait(lambda: job.status == "error")
    assert words in job.error and "not a Claude subscription" in job.error and "claude auth login" in job.error
    assert cli.runs() == []


def test_a_missing_cli_is_refused_with_the_way_to_install_it(cli, monkeypatch):
    monkeypatch.setattr(tools, "find", lambda name: None)
    job = _runner().submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "error")
    assert "not installed" in job.error and "installer" in job.error and cli.calls() == []


def test_signing_in_a_moment_ago_is_enough(cli):
    cli.set(auth=fakeclaude.SIGNED_OUT)
    assert system.account()["loggedIn"] is False          # the answer the app remembers for a few seconds
    cli.set(auth=fakeclaude.MAX)                          # ... then the person signs in
    job = _runner().submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "done"), job.error


def test_an_api_key_reported_by_the_run_itself_still_stops_it(cli):
    """Second line of defence: the status check passed, but the run says it is using a key."""
    cli.set(runs=[{"lines": [dict(INIT, apiKeySource="user")], "sleep": 60}])
    job = _runner().submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "error") and "auth source is 'user'" in job.error
    assert _wait(lambda: job.proc.poll() is not None, 5)

    cli.set(runs=[{"lines": [dict(INIT, apiKeySource="oauth"), OK]}])    # a subscription login, not a key
    job = _runner().submit("analyze", "/analyze y")
    assert _wait(lambda: job.status == "done"), job.error


def test_a_sign_in_that_ended_mid_run_says_what_to_do(cli):
    cli.set(runs=[{"lines": [INIT, {"type": "result", "subtype": "error_during_execution", "is_error": True,
                                    "result": "Not logged in · Please run /login"}], "exit": 1}])
    job = _runner().submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "error")
    assert "run `claude auth login`" in job.error and not R.Runner().paused()


# ---------------------------------------------------------------- the child's environment and command line
def test_the_child_gets_this_apps_venv_first_utf8_no_powershell_and_no_api_key(cli, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.setenv(name, "not-a-real-value")
    job = _runner().submit("analyze", "/analyze applications/Acme/Role")
    assert _wait(lambda: job.status == "done"), job.error
    status, run = cli.calls()[0], cli.runs()[0]
    assert status["argv"] == ["auth", "status"]                         # asked first, before the run
    for call in (status, run):
        env = call["env"]
        parts = env["PATH"].split(os.pathsep)
        assert parts[0] == str(tools.venv_bin()), "`ra` must resolve to this app's own command"
        assert str(cli.dir) in parts                                    # the rest of PATH is kept
        assert env["CLAUDE_CODE_USE_POWERSHELL_TOOL"] == "0" and env["PYTHONUTF8"] == "1"
        assert not [name for name in env if name.startswith("ANTHROPIC_") or name == "CLAUDE_CODE_OAUTH_TOKEN"]
    argv = run["argv"]
    assert argv[:2] == ["-p", "/analyze applications/Acme/Role"]
    assert _flag(argv, "--output-format") == "stream-json" and "--verbose" in argv
    assert _flag(argv, "--permission-mode") == "dontAsk" and "--bare" not in argv
    assert os.path.samefile(run["cwd"], R.ROOT)


def test_auto_means_the_accounts_default_model_and_sonnet_on_a_pro_plan(cli):
    r = _runner(tailor="auto", outreach=None, analyze="haiku")
    job = r.submit("tailor", "/tailor x")
    assert _wait(lambda: job.status == "done"), job.error
    assert "--model" not in cli.runs()[-1]["argv"] and job.model is None       # Max: the account decides
    assert any("default model of your Claude account" in line for line in job.log)

    cli.set(auth=fakeclaude.PRO)
    system.forget_account()
    job = r.submit("tailor", "/tailor x")
    assert _wait(lambda: job.status == "done"), job.error
    assert _flag(cli.runs()[-1]["argv"], "--model") == "sonnet" and any("model sonnet" in line for line in job.log)

    for stage, want in (("analyze", "haiku"), ("outreach", None), ("a_stage_not_in_config", "sonnet")):
        job = r.submit(stage, f"/{stage} x")
        assert _wait(lambda: job.status == "done"), job.error
        assert _flag(cli.runs()[-1]["argv"], "--model") == want


def test_output_is_read_as_utf8_whatever_the_system_default_is(cli):
    said = "Résumé for Zoë: naïve café, 東京, résumé ✓"
    cli.set(runs=[{"lines": [INIT, {"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}},
                             dict(OK, result=said)]}])
    job = _runner().submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "done"), job.error
    assert job.result == said and any(said in line for line in job.log)


# ---------------------------------------------------------------- refused commands are never silent
def test_refused_commands_are_written_to_the_log_in_plain_words(cli):
    """The shapes are the ones Claude Code 2.1.332 really sends under dontAsk: a `permission_denied` event that
    names the call only by id (no command in it), then the full entry in the result's `permission_denials`."""
    command = ".venv/bin/python -m ra check x"
    asked = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": command, "description": "check"}}]}}
    event = {"type": "system", "subtype": "permission_denied", "tool_name": "Bash", "tool_use_id": "t1",
             "decision_reason_type": "mode", "message": "Permission to use Bash has been denied because ..."}
    told = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                                     "content": "Permission to use Bash has been denied because ..."}]}}
    bash = {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": command, "description": "check"}}
    write = {"tool_name": "Write", "tool_use_id": "t2", "tool_input": {"file_path": "/somewhere/bank/profile.yaml"}}
    unknown = {"type": "system", "subtype": "permission_denied", "tool_name": "Write", "tool_use_id": "t2"}
    cli.set(runs=[{"lines": [INIT, asked, event, told, unknown,                   # as it happens ...
                             dict(OK, permission_denials=[bash, write])]}])       # ... and in the summary
    job = _runner().submit("tailor", "/tailor x")
    assert _wait(lambda: job.status == "done"), job.error
    assert job.denials == [f"$ {command}", "Write profile.yaml"]                  # each one once, with what it was
    refused = [line for line in job.log if "REFUSED" in line and "did not run:" in line]
    assert len(refused) == 2 and refused[0].endswith(f"$ {command}") and refused[1].endswith("Write profile.yaml")
    said_at = job.log.index(refused[0])
    assert said_at < next(i for i, line in enumerate(job.log) if "Permission to use Bash" in line)   # said when it happened
    assert any("2 steps were refused" in line and "may be incomplete" in line for line in job.log)


def test_a_run_with_nothing_refused_says_nothing_about_refusals(cli):
    job = _runner().submit("tailor", "/tailor x")
    assert _wait(lambda: job.status == "done") and job.denials == []
    assert not any("refused" in line.lower() for line in job.log)


# ---------------------------------------------------------------- a model the plan does not include
def test_a_model_the_plan_lacks_is_retried_once_with_sonnet_and_never_pauses(cli):
    blocked = {"type": "result", "subtype": "error_during_execution", "is_error": True,
               "api_error_status": 429, "result": OPUS_NOT_IN_PLAN}     # even dressed up as a 429 it is not a limit
    cli.set(auth=fakeclaude.PRO, runs=[{"lines": [INIT, blocked], "exit": 1}, {"lines": [INIT, OK]}])
    r = _runner(tailor="opus")
    done = []
    job = r.submit("tailor", "/tailor x", on_done=done.append)
    assert _wait(lambda: bool(done)) and job.status == "done", job.error
    assert r.paused_until == 0 and job.limit_retries == 0 and not job.limited, "mistaken for a usage limit"
    assert not any("PAUSED" in line for line in job.log)
    first, second = (c["argv"] for c in cli.runs())
    assert _flag(first, "--model") == "opus" and _flag(second, "--model") == "sonnet"
    assert second[:2] == ["-p", "/tailor x"] and "--resume" not in second               # a fresh start, same task
    assert any("Opus is not included in your Claude Pro plan" in line and "again with Sonnet" in line for line in job.log)


def test_the_model_retry_happens_only_once(cli):
    blocked = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": OPUS_NOT_IN_PLAN}
    cli.set(auth=fakeclaude.PRO, runs=[{"lines": [INIT, blocked], "exit": 1}])           # refused every time
    r = _runner(tailor="opus")
    job = r.submit("tailor", "/tailor x")
    assert _wait(lambda: job.status == "error")
    assert len(cli.runs()) == 2 and not r.paused() and "config.yaml" in job.error


def test_the_plan_message_is_told_apart_from_a_limit():
    assert R.MODEL_UNAVAILABLE.search(OPUS_NOT_IN_PLAN) and not R.LIMIT_TEXT.search(OPUS_NOT_IN_PLAN)


# ---------------------------------------------------------------- a folder Claude Code does not trust yet
def test_an_untrusted_folder_is_reported_with_this_folders_real_path(cli):
    warning = "Ignoring 12 permissions.allow entries from .claude/settings.json: this workspace has not been trusted"
    cli.set(runs=[{"stderr": [warning], "lines": [INIT], "sleep": 60}])
    job = _runner().submit("analyze", "/analyze x")
    assert _wait(lambda: job.status == "error")
    assert str(system.trust_key()) in job.error and "trust" in job.error
    assert "~" not in job.error                                        # no folder name written into the code
    assert str(system.trust_key()) in R.UNTRUSTED_HINT
    assert _wait(lambda: job.proc.poll() is not None, 5)                # the useless run was stopped, not left to finish
