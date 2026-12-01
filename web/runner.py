"""Runs Claude Code headless (`claude -p`) on the user's subscription and streams readable progress.

Safety, on every run:
- before anything starts, `claude auth status` must say: signed in, with a claude.ai subscription (web/system.py)
- strips API-key/alt-provider env vars so the CLI can only use the subscription login
- never passes --bare (bare mode authenticates ONLY with ANTHROPIC_API_KEY)
- aborts if the init event reports an API key as the auth source (second line of defence)
- --permission-mode dontAsk: anything outside .claude/settings.json's allow-list is refused, not prompted;
  every refused call is written to the job log, so a refusal is never silent
- per-stage --disallowedTools so JD-driven stages can't touch bank/ even if a JD contains injected text

Mac and Windows: the child's PATH starts with this app's .venv so the command `ra` resolves inside Claude
Code's shell; Claude Code's PowerShell tool is off (commands go through Bash / Git Bash, where the
`Bash(ra *)` rule applies); output is read as UTF-8; a run's whole process tree is stopped per system.

Usage limits: when the subscription limit is hit, the run that hit it is paused (not failed), everything queued
waits, and all of it continues on its own once the limit resets. A paused run resumes its own session
(`--resume <session id>`), so the work already done in it is not paid for twice.

A model the plan does not include ("Claude Opus is not available with the Claude Pro plan") is a different
thing: that run is started once more with Sonnet, and it never causes a pause.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ra import tools
from ra.util import ROOT, config

from . import system

CLAUDE: str | None = None        # None: find Claude Code at each start (ra.tools). Tests may point this at a stand-in.
STRIP_ENV = system.STRIP_ENV
# Settings for every background run, on top of the person's own: the plain output style.
RUN_SETTINGS = '{"outputStyle": "default"}'
NO_BANK_WRITES = ["Edit(/bank/**)", "Write(/bank/**)"]     # "/bank" = this project's bank, wherever the run is standing
# Stage runs follow one skill start to finish. Sub-agents only multiply usage (the first live run spawned two
# just to look for a file), so they are off here; the interactive /apply flow can still use them.
STAGE_TOOLS_OFF = [*NO_BANK_WRITES, "Agent"]
# Stages that exist to write the bank (add_project, import_resume) and gap_spec keep their bank access.
# A stage that is not listed here gets no extra deny rules at all.
STAGE_DENY = {"analyze": STAGE_TOOLS_OFF, "tailor": STAGE_TOOLS_OFF, "recruiters": STAGE_TOOLS_OFF,
              "outreach": STAGE_TOOLS_OFF, "followup": STAGE_TOOLS_OFF, "interview_prep": STAGE_TOOLS_OFF,
              "gap_spec": ["Agent"], "add_project": ["Agent"], "import_resume": ["Agent"]}
MAX_LIMIT_RETRIES = 3            # times one run may be paused by the usage limit before it is reported as failed
LIMIT_BACKOFF = 15 * 60          # seconds to wait when the CLI doesn't say when the limit resets
LIMIT_GRACE = 60                 # seconds added after the stated reset time, so the first retry isn't early
# "You've hit your session limit", "... weekly limit", "... Opus limit" (code.claude.com/docs/en/errors), and older wordings
LIMIT_TEXT = re.compile(r"usage limit|hit your (?:\w+ )?limit|limit reached|rate.?limit", re.I)
# "Claude Opus is not available with the Claude Pro plan. ..." (code.claude.com/docs/en/errors): not a usage limit
MODEL_UNAVAILABLE = re.compile(r"(?:Claude )?(\w+) is not available with the Claude (\w+) plan", re.I)
FALLBACK_MODEL = "sonnet"        # what a run is started with again when the plan does not include its model
SIGNED_OUT_TEXT = re.compile(r"not logged in|please run /login|failed to authenticate|login expired", re.I)
API_KEY_FREE = (None, "none", "oauth")      # `apiKeySource` values that mean: no API key is in use
KILL_AFTER = 10                  # seconds a stopped run gets to exit before it is killed outright (Mac/Linux)
CONTINUE_PROMPT = "The usage limit has reset. Continue the task from where you stopped and finish it."
UNTRUSTED_HINT = system.trust_fix()          # names this folder, wherever the app was put


@dataclass
class Job:
    id: str
    stage: str
    prompt: str
    app: str | None                       # application id (Company/Role) or None for bank/gap jobs
    app_path: Path | None
    status: str = "queued"                # queued | running | paused | done | error | cancelled
    log: list[str] = field(default_factory=list)
    result: str = ""
    error: str = ""
    cost_estimate: float | None = None    # API-equivalent estimate from the CLI; not billed on a subscription
    auth: str | None = None
    created: str = field(default_factory=lambda: dt.datetime.now().strftime("%H:%M:%S"))
    finished_at: float | None = None
    on_done: Callable[["Job"], None] | None = None
    proc: subprocess.Popen | None = field(default=None, repr=False)
    session_id: str | None = None         # for --resume after a usage-limit pause
    limited: bool = False                 # this attempt was stopped by the usage limit
    resets_at: float | None = None
    limit_retries: int = 0
    fresh_retry: bool = False             # a resume failed once; the run was restarted from its prompt
    model: str | None = None              # what the last attempt passed as --model (None: the account's default)
    model_blocked: str = ""               # the plan does not include this attempt's model (said in plain words)
    model_retry: bool = False             # already started again with FALLBACK_MODEL once
    denials: list[str] = field(default_factory=list)          # tool calls Claude Code refused, in plain words
    denied_ids: set = field(default_factory=set, repr=False)  # already logged (a refusal is reported twice)
    calls: dict = field(default_factory=dict, repr=False)     # tool_use id -> what the call was, for refusals

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running", "paused")


def clean_env() -> dict:
    """Environment for a run: no API keys, this app's .venv first on PATH, UTF-8, no PowerShell tool."""
    return system.child_env()


def claude_cli() -> str | None:
    return CLAUDE or system.claude_path()


def _own_group() -> dict:
    """Popen arguments that give a run its own process group, so the whole tree can be stopped later."""
    if tools.WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)}
    return {"start_new_session": True}


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        pass


def stop_tree(proc: subprocess.Popen | None) -> None:
    """Stop a run and everything it started (a shell, python, pdflatex). Never raises.
    Mac/Linux: the run's process group gets SIGTERM, then SIGKILL if it is still there after KILL_AFTER seconds.
    Windows: `taskkill /T /F` on the run's process id, which takes its children with it."""
    if proc is None or proc.poll() is not None:
        return
    stopped = False
    try:
        if tools.WINDOWS:
            done = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=20,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            stopped = done.returncode == 0
        else:
            os.killpg(proc.pid, signal.SIGTERM)
            stopped = True
            timer = threading.Timer(KILL_AFTER, _kill_group, [proc])
            timer.daemon = True
            timer.start()
    except Exception:                      # no such process, no taskkill, no permission: fall back below
        stopped = False
    if not stopped:
        try:
            proc.kill() if tools.WINDOWS else proc.terminate()
        except Exception:
            pass


def _short(s: str, n: int = 220) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def describe_tool(name: str, inp: dict) -> str:
    inp = inp if isinstance(inp, dict) else {}
    if name in ("Bash", "PowerShell"):
        return f"$ {_short(inp.get('command', ''), 160)}"
    if name in ("Write", "Edit", "Read"):
        return f"{name} {Path(inp.get('file_path', '')).name or inp.get('file_path', '')}"
    if name == "WebSearch":
        return f"search: {_short(inp.get('query', ''), 140)}"
    if name == "WebFetch":
        return f"fetch: {_short(inp.get('url', ''), 140)}"
    if name == "Skill":
        return f"skill: {inp.get('skill', '')} {_short(inp.get('args', ''), 80)}"
    if name == "Agent":
        return f"agent: {_short(inp.get('description', ''), 80)}"
    return f"{name}"


class Runner:
    def __init__(self):
        cfg = config()
        self.models = cfg.get("models") or {}
        self.sem = threading.Semaphore(int(cfg.get("server", {}).get("concurrency", 2)))
        self.jobs: dict[str, Job] = {}
        self.app_events: dict[str, list[str]] = {}     # app id -> append-only log lines (all stages)
        self.moved: dict[str, str] = {}                # old app id -> new app id (after relocate)
        self.lock = threading.RLock()
        self.paused_until = 0.0                        # epoch seconds; runs wait while now < paused_until
        self.usage: dict = {}                          # latest rate-limit info the CLI reported

    # ------------------------------------------------------------ usage limit
    def paused(self) -> bool:
        return time.time() < self.paused_until

    def pause(self, resets_at: float | None) -> float:
        now = time.time()
        # A stated reset time is trusted (even one that has just passed); without one, wait a fixed while.
        until = max(resets_at, now) + LIMIT_GRACE if resets_at else now + LIMIT_BACKOFF
        self.paused_until = max(self.paused_until, until)
        return self.paused_until

    def resume_now(self) -> None:
        self.paused_until = 0.0

    def usage_windows(self) -> list[dict]:
        """[{label, percent}] for the footer, e.g. the 5-hour and 7-day windows."""
        names = {"five_hour": "5-hour", "seven_day": "7-day", "seven_day_opus": "7-day Opus", "seven_day_sonnet": "7-day Sonnet"}
        out = []
        for key, w in (self.usage.get("unifiedWindows") or {}).items():
            if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
                out.append({"label": names.get(key, key.replace("_", " ")), "percent": round(100 * w["utilization"])})
        return out

    # ------------------------------------------------------------ queries
    def for_app(self, aid: str) -> list[Job]:
        return [j for j in self.jobs.values() if j.app == aid]

    def active_stages(self, aid: str) -> set[str]:
        return {j.stage for j in self.for_app(aid) if j.active}

    def active_job(self, aid: str, stage: str) -> Job | None:
        return next((j for j in self.for_app(aid) if j.stage == stage and j.active), None)

    def last(self, aid: str, stage: str) -> Job | None:
        """Most recent job of this stage for this application (jobs dict keeps insertion order)."""
        found = [j for j in self.for_app(aid) if j.stage == stage]
        return found[-1] if found else None

    def events(self, aid: str) -> list[str]:
        return self.app_events.setdefault(aid, [])

    def rename_app(self, old: str, new: str, new_path: Path) -> None:
        with self.lock:
            self.moved[old] = new
            self.app_events[new] = self.app_events.pop(old, [])
            for j in self.jobs.values():
                if j.app == old:
                    j.app, j.app_path = new, new_path

    def model_for(self, stage: str, account: dict | None) -> str | None:
        """What to pass as --model for a stage. None: pass nothing, so the account's own default model is used.
        config.yaml: a model name is used as written; `auto` asks web/system.py (Sonnet on a Pro plan)."""
        value = self.models.get(stage, "sonnet")
        if value is None:
            return None
        value = str(value).strip()
        if value.lower() == "auto":
            return system.default_tailor_model(account)
        return value or None

    # ------------------------------------------------------------ running
    def submit(self, stage: str, prompt: str, app: str | None = None, app_path: Path | None = None,
               on_done: Callable[[Job], None] | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:10], stage=stage, prompt=prompt, app=app, app_path=app_path, on_done=on_done)
        with self.lock:
            self.jobs[job.id] = job
        self._emit(job, f"queued: {prompt}")
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def note(self, aid: str, app_path: Path, stage: str, line: str) -> None:
        """A log line that isn't tied to a Claude run (answers saved, fit decision, manual edits)."""
        self._emit(Job(id="-", stage=stage, prompt="", app=aid, app_path=app_path), line)

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or not job.active:
            return False
        job.status = "cancelled"
        stop_tree(job.proc)                        # the CLI starts children (python, pdflatex): stop the whole tree
        self._emit(job, "CANCELLED by you")
        return True

    def _emit(self, job: Job, line: str) -> None:
        stamped = f"[{dt.datetime.now():%H:%M:%S}] {job.stage}: {line}"
        with self.lock:
            job.log.append(stamped)
            if job.app:
                self.events(job.app).append(stamped)
        if job.app_path and job.app_path.exists():
            with open(job.app_path / "run.log", "a", encoding="utf-8") as f:
                f.write(stamped + "\n")

    def _run(self, job: Job) -> None:
        while True:
            while self.paused() and job.status != "cancelled":      # the subscription limit was hit: wait it out
                time.sleep(1)
            with self.sem:
                if job.status == "cancelled":          # cancelled while waiting for a free slot or for the limit
                    return self._finish(job)
                if self.paused():                      # another run hit the limit while this one waited for a slot
                    continue
                again = self._run_once(job)
            if not again:
                return self._finish(job)

    def _sign_in(self) -> tuple[dict, str]:
        """(account, problem). problem is "" when a run may start. A refusal is double-checked with a fresh
        question first, so having signed in a moment ago is enough."""
        acct = system.account()
        problem = system.account_problem(acct)
        if problem:
            acct = system.account(refresh=True)
            problem = system.account_problem(acct)
        return acct, problem

    def _fail(self, job: Job, msg: str) -> bool:
        job.status, job.error = "error", msg
        self._emit(job, "ERROR " + msg)
        return False

    def _run_once(self, job: Job) -> bool:
        """One `claude -p` process. Returns True when the job should run again (after a limit pause, or once
        more with another model)."""
        job.status, job.limited, job.error, job.model_blocked = "running", False, "", ""
        acct, problem = self._sign_in()
        if problem:                                    # nothing is started and nothing is spent
            return self._fail(job, problem)
        cli = claude_cli()
        if not cli:
            return self._fail(job, f"Claude Code is not installed on this computer. {tools.INSTALL_HINT}")
        model = job.model = FALLBACK_MODEL if job.model_retry else self.model_for(job.stage, acct)
        resuming = bool(job.session_id) and job.limit_retries > 0 and not job.fresh_retry
        cmd = [cli, "-p", CONTINUE_PROMPT if resuming else job.prompt]
        if resuming:
            cmd += ["--resume", job.session_id]
        cmd += ["--output-format", "stream-json", "--verbose", "--permission-mode", "dontAsk", "--settings", RUN_SETTINGS]
        if model:
            cmd += ["--model", model]
        if STAGE_DENY.get(job.stage):
            cmd += ["--disallowedTools", *STAGE_DENY[job.stage]]
        self._emit(job, f"{'resumed' if resuming else 'started'} "
                        f"({'model ' + model if model else 'the default model of your Claude account'})")
        try:
            # stdin=DEVNULL: with an open non-terminal stdin the CLI waits 3 seconds for piped input first
            job.proc = subprocess.Popen(cmd, cwd=ROOT, env=clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                        bufsize=1, **_own_group())
        except OSError as e:
            return self._fail(job, f"claude CLI not found at {cli}" if isinstance(e, FileNotFoundError)
                              else f"Claude Code could not be started ({cli}): {e}")
        for raw in job.proc.stdout:
            if not self._handle_line(job, raw, job.proc):
                break
        job.proc.wait()
        if job.status == "cancelled":
            return False
        failed = job.proc.returncode != 0 or bool(job.error)
        if failed and job.model_blocked:               # checked first: this is never a usage-limit pause
            job.limited = False
            if not job.model_retry and (model or "").lower() != FALLBACK_MODEL:
                blocked = job.model_blocked
                job.model_retry, job.status, job.error = True, "queued", ""
                self._emit(job, f"{blocked} Starting this stage again with {FALLBACK_MODEL.title()}.")
                return True
            return self._fail(job, f"{job.model_blocked} Pick a model your plan includes under `models:` in config.yaml.")
        if failed and job.limited and job.limit_retries < MAX_LIMIT_RETRIES:
            job.limit_retries += 1
            until = self.pause(job.resets_at)
            job.status, job.error = "paused", ""
            self._emit(job, f"PAUSED: Claude usage limit reached. Continues by itself at {dt.datetime.fromtimestamp(until):%a %H:%M}.")
            return True
        if failed and resuming and not job.limited:            # the saved session couldn't be resumed: start over once
            job.fresh_retry, job.status, job.error = True, "queued", ""
            self._emit(job, "could not resume the paused session; starting this stage again")
            return True
        if failed and not job.error:
            job.error = f"claude exited with code {job.proc.returncode}"
        if job.denials:
            n = len(job.denials)
            self._emit(job, f"{n} step{'s were' if n != 1 else ' was'} refused by Claude Code's permission rules and did "
                            "not run (see REFUSED above), so this stage may be incomplete.")
        job.status = "error" if failed else "done"
        self._emit(job, f"{job.status.upper()}" + (f": {job.error}" if job.error else ""))
        return False

    def _finish(self, job: Job) -> None:
        job.finished_at = time.time()
        if job.on_done:
            try:
                job.on_done(job)
            except Exception as e:  # never kill the runner thread on a callback bug
                self._emit(job, f"ERROR in follow-up step: {e!r}")

    def _abort(self, job: Job, proc: subprocess.Popen, msg: str) -> bool:
        job.status, job.error = "error", msg
        stop_tree(proc)
        return False

    def _model_blocked(self, job: Job, text: str) -> bool:
        m = MODEL_UNAVAILABLE.search(text or "")
        if not m:
            return False
        job.model_blocked = f"{m.group(1).title()} is not included in your Claude {m.group(2).title()} plan."
        job.limited = False
        return True

    def _refused(self, job: Job, denial: dict) -> None:
        """A tool call Claude Code refused under dontAsk (it is on no allow-list). Logged once, in plain words.
        Claude Code reports a refusal twice: a `permission_denied` event as it happens, which names the call only
        by id, and the result's `permission_denials` list at the end, which carries the command itself."""
        if not isinstance(denial, dict):
            return
        tid = denial.get("tool_use_id")
        key = tid or json.dumps(denial, sort_keys=True, default=str)[:300]
        if key in job.denied_ids:
            return
        if isinstance(denial.get("tool_input"), dict):
            what = describe_tool(str(denial.get("tool_name") or "a tool"), denial["tool_input"])
        elif tid in job.calls:
            what = job.calls[tid]
        else:
            return                                      # not known yet which call this was: the result will say
        job.denied_ids.add(key)
        job.denials.append(what)
        self._emit(job, f"REFUSED by Claude Code's permission rules, so it did not run: {what}")

    def _handle_line(self, job: Job, raw: str, proc: subprocess.Popen) -> bool:
        raw = raw.strip()
        if not raw:
            return True
        try:
            e = json.loads(raw)
        except json.JSONDecodeError:
            e = None
        if not isinstance(e, dict):
            if "has not been trusted" in raw:
                return self._abort(job, proc, system.trust_fix())
            self._model_blocked(job, raw)
            self._emit(job, _short(raw))
            return True
        t, st = e.get("type"), e.get("subtype")
        if t == "system" and st == "init":
            job.auth = e.get("apiKeySource")
            if job.auth not in API_KEY_FREE:
                return self._abort(job, proc, f"auth source is '{job.auth}', not the subscription login; "
                                              "refusing to run so it can't bill API credits")
            job.session_id = e.get("session_id") or job.session_id
            self._emit(job, "auth: Claude subscription login ✓")
        elif t == "system" and st == "permission_denied":
            self._refused(job, e)
        elif t == "assistant":
            message = e.get("message", {}) or {}
            for block in message.get("content", []) or []:
                if block.get("type") == "text" and block.get("text", "").strip():
                    if e.get("error") or message.get("model") == "<synthetic>":    # the CLI's own error text
                        self._model_blocked(job, block["text"])
                    self._emit(job, "💬 " + _short(block["text"], 300))
                elif block.get("type") == "tool_use":
                    what = describe_tool(block.get("name", ""), block.get("input", {}))
                    if block.get("id"):
                        job.calls[block["id"]] = what
                    self._emit(job, "🔧 " + what)
        elif t == "user":
            for block in e.get("message", {}).get("content", []) if isinstance(e.get("message", {}).get("content"), list) else []:
                if block.get("type") == "tool_result" and block.get("is_error"):
                    content = block.get("content")
                    text = content if isinstance(content, str) else json.dumps(content)[:300]
                    self._emit(job, "⚠ " + _short(text, 200))
        elif t == "rate_limit_event":
            info = e.get("rate_limit_info") or {}
            self.usage = info | {"seen": time.time()}
            if info.get("status") == "rejected":
                job.limited, job.resets_at = True, info.get("resetsAt")
                self._emit(job, f"usage limit reached ({str(info.get('rateLimitType', 'limit')).replace('_', ' ')})")
            elif info.get("status") not in (None, "allowed"):
                self._emit(job, f"usage: {info.get('status')} ({str(info.get('rateLimitType', '')).replace('_', ' ')})")
        elif t == "result":
            job.result = e.get("result", "") or ""
            job.cost_estimate = e.get("total_cost_usd")
            for denial in e.get("permission_denials") or []:
                self._refused(job, denial)
            if e.get("is_error"):
                job.error = _short(job.result or st or "error", 300)
                if self._model_blocked(job, job.result):
                    pass                                # the plan lacks this model: retried with Sonnet, never paused
                elif e.get("api_error_status") == 429 or LIMIT_TEXT.search(job.result):
                    job.limited = True
                elif SIGNED_OUT_TEXT.search(job.result):
                    system.forget_account()             # ask `claude auth status` afresh before the next run
                    job.error = _short(f"{system.SIGN_IN} in a terminal, then start this again. "
                                       f"(Claude Code said: {job.result})", 300)
        return True
