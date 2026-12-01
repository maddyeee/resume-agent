"""Stage orchestration for the web UI. State is derived from files on disk + running jobs, so a server
restart loses nothing: re-open an application page and pick up where it stopped.

Flow:  analyze -> fit check -> (your answers) -> (your decision, unless the fit is strong) -> tailor + contacts -> outreach

Every Claude stage is followed by a deterministic step here (validate, lint, re-check). A skill is told to run
that step itself, but the first live run showed two stages skipping it after an unrelated shell command was
refused; the server now does it regardless, so a finished stage always leaves checked output behind.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import threading
import zlib
from pathlib import Path

from pydantic import ValidationError

from ra import build as ra_build
from ra import check as ra_check
from ra import contacts as ra_contacts
from ra import gaps as ra_gaps
from ra import bankedit, newapp, submitted, tracker
from ra import outreach as ra_outreach
from ra import posting as ra_posting
from ra.bank import _plain, load_bank
from ra.schemas import Content
from ra.util import APPS, config, dump_json, dump_yaml, load_json, load_yaml, rel, today

from .runner import Job, Runner

runner = Runner()
_lock = threading.Lock()
_outreach_started: set[str] = set()
_check_locks: dict[str, threading.Lock] = {}
_BATCH_SEP = re.compile(r"^\s*(?:-{3,}|={3,})\s*$", re.M)
_URL = re.compile(r"^https?://\S+$")
STAGE_NAMES = {"analyze": "Analysis", "tailor": "Tailor", "recruiters": "Contact search", "outreach": "Outreach drafts",
               "followup": "Follow-up draft", "interview_prep": "Interview prep", "add_project": "Add project",
               "gap_spec": "Project spec", "import_resume": "Resume import"}


def app_path(aid: str) -> Path:
    p = (APPS / aid).resolve()
    if APPS.resolve() not in p.parents or not p.is_dir():
        raise FileNotFoundError(aid)
    return p


def app_id(p: Path) -> str:
    return str(p.resolve().relative_to(APPS.resolve()))


def _meta(p: Path) -> dict:
    return load_json(p / "meta.json", {}) or {}


# ------------------------------------------------------------------ state
def _waiting(p: Path, running: set[str] = frozenset()) -> str | None:
    """'answers' | 'decision' | None: what this application needs from the user right now."""
    if not (p / "jd_keywords.json").exists() or "analyze" in running:
        return None
    meta, g = _meta(p), load_json(p / "gaps.json", {}) or {}
    if meta.get("decision") == "skip":
        return None
    if g.get("needs_answers") and not g.get("answered"):
        return "answers"
    if not meta.get("decision") and "tailor" not in running and not (p / "ats_report.json").exists():
        return "decision"
    return None


def _tailor_progress(p: Path) -> tuple[int, float | None]:
    hist = load_json(p / ".build" / "history.json", []) or []
    cur = hist[ra_check.run_start(p):]
    return len(cur), (cur[-1]["score"] if cur else None)


def _strip(aid: str, p: Path, s: dict) -> list[dict]:
    running, g, fit, rep = set(s["running"]), s["gaps"], s["fit"], s["report"]

    def row(stage, name, state, detail="", retry=None):
        job = runner.active_job(aid, stage) if state == "active" else None
        if job and (job.status == "paused" or runner.paused()):
            detail = f"paused until {dt.datetime.fromtimestamp(runner.paused_until):%H:%M}"
        return {"stage": stage, "name": name, "state": state, "detail": detail, "job_id": job.id if job else None, "retry": retry}

    def stopped(stage):                       # last run of this stage failed or was cancelled
        last = runner.last(aid, stage)
        return last.status if last and last.status in ("error", "cancelled") else None

    out = []
    if "analyze" in running:
        out.append(row("analyze", "Analyze", "active", "reading the posting"))
    elif s["has_keywords"]:
        n = len((load_json(p / "jd_keywords.json", {}) or {}).get("keywords", []))
        out.append(row("analyze", "Analyze", "done", f"{n} keywords"))
    else:
        bad = stopped("analyze")
        out.append(row("analyze", "Analyze", "fail" if bad else "todo", "failed" if bad == "error" else bad or "", retry="analyze" if bad else None))

    skipped = s["meta"].get("decision") == "skip"
    if fit:
        state = "skip" if skipped else "wait" if s["waiting"] == "decision" else "done"
        detail = "skipped" if skipped else f"{fit['verdict']} · ceiling {fit['ceiling']}"
        out.append(row("fit", "Fit check", state, detail))
    else:
        out.append(row("fit", "Fit check", "todo"))

    asked = g.get("asked") or (len(g.get("missing", [])) + len(g.get("unverified", [])))
    if asked:
        out.append(row("questions", "Your answers", "wait" if s["waiting"] == "answers" else "done" if g.get("answered") else "todo",
                       f"{asked} question{'s' if asked != 1 else ''}"))

    max_iter = int(config().get("max_iterations", 5))
    if "tailor" in running:
        rnd, score = _tailor_progress(p)
        detail = f"round {min(rnd + 1, max_iter)} of {max_iter}" + (f" · {score} so far" if score is not None else "")
        out.append(row("tailor", "Tailor", "active", detail))
    elif stopped("tailor"):
        out.append(row("tailor", "Tailor", "fail", "failed" if stopped("tailor") == "error" else "cancelled", retry="retailor"))
    elif rep and rep.get("ok"):
        out.append(row("tailor", "Tailor", "done", f"{rep['score']} / 100"))
    else:
        out.append(row("tailor", "Tailor", "skip" if skipped else "todo"))

    for stage, name, fname, key, retry in (("recruiters", "Contacts", "recruiters.json", "contacts", "recruiters"),
                                            ("outreach", "Outreach", "outreach.json", "messages", "outreach")):
        data = load_json(p / fname)
        if stage in running:
            out.append(row(stage, name, "active", "searching" if stage == "recruiters" else "drafting"))
        elif stopped(stage) and not data:
            out.append(row(stage, name, "fail", "failed" if stopped(stage) == "error" else "cancelled", retry=retry))
        elif data and stage == "recruiters" and (s["recruiters_check"] or {}).get("ok") is False:
            out.append(row(stage, name, "fail", "list failed validation", retry=retry))
        elif data and stage == "outreach" and (s["outreach_check"] or {}).get("lint_errors"):
            out.append(row(stage, name, "fail", "drafts need a fix", retry=retry))
        elif data:
            n = len(data.get(key, []))
            noun = ("person" if n == 1 else "people") if stage == "recruiters" else ("message" if n == 1 else "messages")
            out.append(row(stage, name, "done", f"{n} {noun}"))
        else:
            out.append(row(stage, name, "skip" if skipped else "todo"))
    return out


def state(aid: str) -> dict:
    p = app_path(aid)
    running = runner.active_stages(aid)
    rep = load_json(p / "ats_report.json")
    s = {
        "running": sorted(running), "has_keywords": (p / "jd_keywords.json").exists(),
        "gaps": load_json(p / "gaps.json", {}) or {}, "fit": load_json(p / "fit.json"), "meta": _meta(p),
        "report": rep, "recruiters": load_json(p / "recruiters.json"), "outreach": load_json(p / "outreach.json"),
        "outreach_check": load_json(p / ".build" / "outreach.json"), "followup": load_json(p / "followup.json"),
        "recruiters_check": load_json(p / ".build" / "recruiters_check.json"),
        "followup_check": load_json(p / ".build" / "followup.json"),
        "posting": load_json(p / "posting.json"), "submitted": submitted.info(p),
        "submitted_changed": submitted.changed_since(p),
        "waiting": _waiting(p, running),
    }
    s["awaiting_answers"], s["awaiting_decision"] = s["waiting"] == "answers", s["waiting"] == "decision"
    if "analyze" in running:
        label = "Analyzing the posting"
    elif not s["has_keywords"]:
        label = "Not analyzed yet"
    elif s["meta"].get("decision") == "skip":
        label = "Skipped"
    elif s["awaiting_answers"]:
        label = "Needs your answers"
    elif s["awaiting_decision"]:
        label = "Needs your decision"
    elif "tailor" in running:
        label = "Tailoring"
    elif rep:
        label = f"Resume {'ready' if rep.get('passed') else 'built'}: {rep.get('score')} / 100"
    else:
        label = "Ready to tailor"
    for stage, text in (("recruiters", "finding contacts"), ("outreach", "drafting outreach"),
                        ("followup", "drafting a follow-up"), ("interview_prep", "building interview prep")):
        if stage in running:
            label += f" · {text}"
    s["label"] = label
    s["strip"] = _strip(aid, p, s)
    s["prior_contact"] = ra_contacts.messaged(p, include_self=False) if p.parent.name != "_inbox" else {}
    return s


def needs_you(exclude: str | None = None) -> list[dict]:
    out = []
    for r in tracker.all_rows():
        if r["status"] != "drafting" or r["id"] == exclude:
            continue
        try:
            p = app_path(r["id"])
        except FileNotFoundError:
            continue
        w = _waiting(p, runner.active_stages(r["id"]))
        if w:
            fit = load_json(p / "fit.json", {}) or {}
            g = load_json(p / "gaps.json", {}) or {}
            n = len(g.get("missing", [])) + len(g.get("unverified", []))
            what = f"{n} question{'s' if n != 1 else ''} to answer" if w == "answers" else "tailor or skip?"
            out.append({"id": r["id"], "role": r["role"] or "Untitled role", "company": r["company"], "kind": w,
                        "what": what, "verdict": fit.get("verdict", ""), "ceiling": fit.get("ceiling")})
    return out


# ------------------------------------------------------------------ the board on the dashboard
BOARD_GROUPS = [("needs", "Needs you"), ("running", "In progress"), ("ready", "Ready to send"), ("sent", "Applied"),
                ("talking", "In conversation"), ("closed", "Closed")]
_STATUS_GROUP = {"ready": "ready", "applied": "sent", "contacted": "sent", "replied": "talking", "interviewing": "talking",
                 "offer": "talking", "rejected": "closed", "withdrawn": "closed", "skipped": "closed"}


def hue(text: str) -> int:
    """A stable colour per company, so its cards are recognisable at a glance."""
    return zlib.crc32((text or "?").strip().lower().encode()) % 360


def thumbnail(aid: str) -> Path | None:
    """PNG of the resume's first page, cached beside the build files and redrawn when the PDF changes."""
    p = app_path(aid)
    pdf = next(iter(sorted(p.glob("*_Resume_*.pdf"))), None)
    if pdf is None:
        return None
    out = p / ".build" / "thumb.png"
    if not out.exists() or out.stat().st_mtime < pdf.stat().st_mtime:
        import pymupdf
        out.parent.mkdir(exist_ok=True)
        with pymupdf.open(pdf) as doc:
            doc[0].get_pixmap(dpi=84).save(out)
    return out


def cards() -> list[dict]:
    """Tracker rows plus what the board draws for each: its group, what it is doing, and whether it has a page."""
    out = []
    for r in tracker.all_rows():
        c = dict(r, running=[], waiting=None, what="", thumb=0, verdict="", ceiling=None, posting=None)
        try:
            p = app_path(r["id"])
        except FileNotFoundError:
            p = None
        if p is not None:
            c["running"] = sorted(runner.active_stages(r["id"]))
            c["waiting"] = _waiting(p, set(c["running"]))
            pdf = next(iter(sorted(p.glob("*_Resume_*.pdf"))), None)
            c["thumb"] = int(pdf.stat().st_mtime) if pdf else 0
            fit = load_json(p / "fit.json", {}) or {}
            c["verdict"], c["ceiling"] = fit.get("verdict", ""), fit.get("ceiling")
            c["posting"] = (load_json(p / "posting.json", {}) or {}).get("status")
            if c["waiting"] == "answers":
                g = load_json(p / "gaps.json", {}) or {}
                n = len(g.get("missing", [])) + len(g.get("unverified", []))
                c["what"] = f"{n} question{'s' if n != 1 else ''} to answer"
            elif c["waiting"] == "decision":
                c["what"] = "Tailor or skip?"
            elif "tailor" in c["running"]:
                rnd, sc = _tailor_progress(p)
                c["what"] = "Tailoring" + (f" · round {rnd}" if rnd else "") + (f" · {sc}" if sc is not None else "")
            elif c["running"]:
                c["what"] = ", ".join(STAGE_NAMES.get(x, x) for x in c["running"])
            elif r["status"] == "drafting":
                c["what"] = "Not started" if not (p / "jd_keywords.json").exists() else "Waiting"
        c["group"] = ("needs" if c["waiting"] else "running" if c["running"] or r["status"] == "drafting"
                      else _STATUS_GROUP.get(r["status"], "closed"))
        c["hue"] = hue(r.get("company") or r["id"])
        out.append(c)
    return out


# ------------------------------------------------------------------ creating applications
def start_new(company: str, role: str, link: str, jd: str, req_id: str) -> str:
    p = newapp.new(company, role, link, jd, req_id)
    aid = app_id(p)
    start_analyze(aid)
    return aid


def split_batch(text: str) -> list[tuple[str, str]]:
    """Postings separated by a line of --- or ===. A block's first line may be its link. -> [(link, jd)]"""
    out = []
    for block in _BATCH_SEP.split(text):
        lines = block.strip().splitlines()
        if not lines:
            continue
        link = lines[0].strip() if _URL.match(lines[0].strip()) else ""
        out.append((link, "\n".join(lines[1:] if link else lines).strip()))
    return out


def start_batch(blocks: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    started, notes = [], []
    for i, (link, jd) in enumerate(blocks, 1):
        dup = tracker.find_link(link)
        if len(jd.split()) < 30:
            notes.append(f"Posting {i} was skipped: the description is too short.")
        elif dup:
            notes.append(f"Posting {i} was skipped: you already have it ({dup['role'] or dup['id']}).")
        else:
            started.append(start_new("", "", link, jd, ""))
    return started, notes


# ------------------------------------------------------------------ stages
def start_analyze(aid: str) -> Job:
    p = app_path(aid)
    return runner.submit("analyze", f"/analyze {rel(p)}", aid, p, on_done=_after_analyze)


def _after_analyze(job: Job) -> None:
    if job.status != "done" or not job.app_path or not (job.app_path / "jd_keywords.json").exists():
        return
    p = job.app_path
    if p.parent.name == "_inbox":
        old = job.app
        p = newapp.relocate(p)
        runner.rename_app(old, app_id(p), p)
    if not (p / "fit.json").exists():          # the skill normally runs the gap check; make sure it happened
        ra_gaps.gapcheck(p)
    _proceed_or_wait(app_id(p))


def _proceed_or_wait(aid: str) -> None:
    """After analysis or answers: tailor now if the fit is good enough to go without asking, else wait."""
    p = app_path(aid)
    w = _waiting(p, runner.active_stages(aid))
    if w == "answers":
        return runner.note(aid, p, "fit", "waiting for your answers")
    meta, fit = _meta(p), load_json(p / "fit.json", {}) or {}
    if (p / "ats_report.json").exists():       # a resume exists: new answers wait for you to press Re-tailor
        return runner.note(aid, p, "answers", "saved to your bank; press Re-tailor to use them on this resume")
    if meta.get("decision") == "go":
        return _start_run(aid)
    if w != "decision":
        return
    mode = str((config().get("fit") or {}).get("auto_tailor", "strong"))
    if mode == "always" or (mode == "strong" and fit.get("verdict") == "strong"):
        runner.note(aid, p, "fit", f"{fit.get('verdict', 'ok')} fit (ceiling {fit.get('ceiling')}): tailoring without asking")
        decide(aid, "go", auto=True)
    else:
        runner.note(aid, p, "fit", f"{fit.get('verdict')} fit (ceiling {fit.get('ceiling')}): waiting for your decision")


def decide(aid: str, choice: str, auto: bool = False) -> None:
    p = app_path(aid)
    meta = _meta(p) | {"decision": choice, "decided": today(), "decided_by": "fit check" if auto else "you"}
    dump_json(meta, p / "meta.json")
    if choice == "go":
        _start_run(aid)
    else:
        tracker.set_status(p, "skipped")
        runner.note(aid, p, "fit", "skipped by you")


def _start_run(aid: str) -> None:
    p = app_path(aid)
    running = runner.active_stages(aid)
    if "tailor" not in running:
        start_tailor(aid)
    if "recruiters" not in running and not (p / "recruiters.json").exists():
        start_recruiters(aid)


def submit_answers(aid: str, answers: dict) -> None:
    p = app_path(aid)
    dump_json(answers, p / "answers.json")
    for line in ra_gaps.apply_answers(p):
        runner.note(aid, p, "answers", line)
    _proceed_or_wait(aid)
    refresh_waiting(exclude=aid)


def _open_questions(p: Path) -> int:
    g = load_json(p / "gaps.json", {}) or {}
    return len(g.get("missing", [])) + len(g.get("unverified", []))


def refresh_waiting(exclude: str | None = None) -> list[str]:
    """Your bank just changed (answers for one posting, or an edit on the Bank page). Re-check every other
    posting that is still waiting on questions, so nothing you have already answered is asked twice.
    Free and instant: no Claude run. Returns the ids whose question list got shorter."""
    shorter = []
    for r in tracker.all_rows():
        aid = r["id"]
        if aid == exclude or r["status"] != "drafting":
            continue
        try:
            p = app_path(aid)
        except FileNotFoundError:
            continue
        if _waiting(p, runner.active_stages(aid)) != "answers":
            continue
        before = _open_questions(p)
        ra_gaps.gapcheck(p)
        after = _open_questions(p)
        if after < before:
            n = before - after
            runner.note(aid, p, "answers", f"{n} question{'s' if n != 1 else ''} dropped: you already answered "
                                           f"{'them' if n != 1 else 'it'} for another posting")
            shorter.append(aid)
            if after == 0:
                _proceed_or_wait(aid)              # nothing left to ask: carry on as if you had answered
    return shorter


def ask_me(aid: str, keyword: str) -> bool:
    """Overrule a reused answer for one keyword: either it isn't the same thing as the earlier term, or the
    earlier 'no' is no longer right. The keyword becomes an open question on this posting."""
    p = app_path(aid)
    g = load_json(p / "gaps.json", {}) or {}
    row = next((r for k in ("verified", "declined") for r in g.get(k, []) if r["keyword"] == keyword), None)
    if row is None:
        return False
    if row.get("same_as"):                          # the link was wrong: stop treating the two as the same
        meta = _meta(p)
        dump_json(meta | {"not_same": sorted({*meta.get("not_same", []), keyword})}, p / "meta.json")
        runner.note(aid, p, "answers", f"'{keyword}' is no longer treated as the same as '{row['same_as']}'")
    elif row in g.get("declined", []):              # the earlier 'no' itself is being reopened
        try:
            bankedit.ask_again(keyword)
        except bankedit.BankEditError:
            return False
        runner.note(aid, p, "answers", f"'{keyword}' taken off your no-experience list; asking again")
    else:
        return False
    ra_gaps.gapcheck(p)
    refresh_waiting(exclude=aid)
    return True


def start_recruiters(aid: str) -> Job:
    p = app_path(aid)
    return runner.submit("recruiters", f"/find-recruiters {rel(p)}", aid, p, on_done=_after_recruiters)


def _after_recruiters(job: Job) -> None:
    """Validate the list here too (source URL on every contact, known categories) and add it to company memory."""
    p = job.app_path
    if job.status != "done" or not p or not (p / "recruiters.json").exists():
        return
    try:
        r = ra_outreach.recruiters(p)
        res = {"ok": True, "error": ""}
        runner.note(job.app, p, "recruiters", f"checked: {len(r.contacts)} contacts, each with a source link")
    except (ValidationError, ValueError) as e:
        first = e.errors()[0] if isinstance(e, ValidationError) else {}
        where = ".".join(str(x) for x in first.get("loc", ())) or "recruiters.json"
        res = {"ok": False, "error": f"{where}: {first.get('msg', str(e))}"[:300]}
        runner.note(job.app, p, "recruiters", f"the contact list failed validation ({res['error']}); retry the contact search")
    (p / ".build").mkdir(exist_ok=True)
    dump_json(res, p / ".build" / "recruiters_check.json")
    if res["ok"]:
        maybe_outreach(job.app)


def start_tailor(aid: str, note: str = "") -> Job:
    p = app_path(aid)
    meta = _meta(p)
    if meta.get("decision") != "go":                       # a manual re-tailor is itself a decision to go
        dump_json(meta | {"decision": "go", "decided": today(), "decided_by": "you"}, p / "meta.json")
    (p / ".build").mkdir(exist_ok=True)
    dump_json({"start_len": len(load_json(p / ".build" / "history.json", []) or [])}, p / ".build" / "run.json")
    if ra_build.use_fields(p):                             # the tailor writes fields; a hand-made layout is set aside
        runner.note(aid, p, "tailor", "your LaTeX layout edits were set aside (kept as .build/manual_backup.tex)")
    prompt = f"/tailor {rel(p)}" + (f" {note.strip()}" if note.strip() else "")
    return runner.submit("tailor", prompt, aid, p, on_done=_after_tailor)


def _newer(a: Path, b: Path) -> bool:
    return a.exists() and (not b.exists() or a.stat().st_mtime > b.stat().st_mtime)


def _after_tailor(job: Job) -> None:
    if job.status != "done" or not job.app_path:
        return
    p = job.app_path
    if not (p / "content.yaml").exists():
        return
    with _check_locks.setdefault(job.app, threading.Lock()):
        if _newer(p / "content.yaml", p / "ats_report.json"):          # edited after the last check: re-check it
            ra_check.run(p, record=False)
        better = ra_check.restore_best(p)                              # never end a run below its own best round
        if better:
            runner.note(job.app, p, "tailor", f"an earlier round scored higher; restored it ({better['score']} / 100)")
        rep = load_json(p / "ats_report.json", {}) or {}
    b = rep.get("build") or {}
    if rep.get("ok"):
        runner.note(job.app, p, "tailor", f"LaTeX: {Path(b.get('tex', '')).name} compiled by {b.get('engine') or 'pdflatex'}: "
                                          f"{b.get('pages')} page, {round(100 * (b.get('fill') or 0))}% full, score {rep.get('score')}")
    shutil.copy2(p / "content.yaml", p / "content.tailored.yaml")      # snapshot, so manual edits can be reverted
    maybe_outreach(job.app)


def maybe_outreach(aid: str | None, force: bool = False) -> Job | None:
    if not aid:
        return None
    with _lock:
        p = app_path(aid)
        busy = runner.active_stages(aid) & {"tailor", "recruiters", "outreach"}
        ready = (p / "ats_report.json").exists()
        already = aid in _outreach_started or (p / "outreach.json").exists()
        if busy or not ready or (already and not force):
            return None
        _outreach_started.add(aid)
    return runner.submit("outreach", f"/outreach {rel(p)}", aid, p, on_done=_after_outreach)


def _after_outreach(job: Job) -> None:
    """Lint the drafts and render outreach.md + the cover letter PDF, whether or not the skill did."""
    p = job.app_path
    if job.status != "done" or not p or not (p / "outreach.json").exists():
        return
    if not _newer(p / "outreach.json", p / ".build" / "outreach.json") and (p / "outreach.md").exists():
        return                                              # the skill already ran the lint on this version
    try:
        res = ra_outreach.outreach(p)
    except (ValidationError, ValueError) as e:
        res = {"lint_errors": [f"outreach.json is not in the expected shape: {str(e)[:200]}"]}
        (p / ".build").mkdir(exist_ok=True)
        dump_json(res, p / ".build" / "outreach.json")
    errs = res.get("lint_errors") or []
    runner.note(job.app, p, "outreach", "checked: drafts pass the lint; cover letter PDF built" if not errs
                else f"drafts need a fix: {'; '.join(errs)[:260]}")


def check_posting(aid: str, force: bool = True) -> dict:
    p = app_path(aid)
    st = ra_posting.check(p, force=force)
    runner.note(aid, p, "posting", f"{st['status']}: {st['evidence']}")
    return st


def start_followup(aid: str, force: bool = False) -> Job | None:
    """Looks at the posting first (free). If it is gone, nothing is drafted until you say so."""
    p = app_path(aid)
    st = check_posting(aid, force=False)
    if st["status"] == "closed" and not force:
        return None
    return runner.submit("followup", f"/followup {rel(p)}", aid, p, on_done=_after_followup)


def _after_followup(job: Job) -> None:
    p = job.app_path
    if job.status != "done" or not p or not (p / "followup.json").exists():
        return
    try:
        res = ra_outreach.followup(p)
    except (ValidationError, ValueError) as e:
        res = {"lint_errors": [f"followup.json is not in the expected shape: {str(e)[:200]}"]}
    (p / ".build").mkdir(exist_ok=True)
    dump_json(res, p / ".build" / "followup.json")
    if res.get("lint_errors"):
        runner.note(job.app, p, "followup", f"draft needs a fix: {'; '.join(res['lint_errors'])[:260]}")


def start_prep(aid: str) -> Job:
    p = app_path(aid)
    return runner.submit("interview_prep", f"/interview-prep {rel(p)}", aid, p)


def set_status(aid: str, status: str, note: str = "") -> None:
    p = app_path(aid)
    had = submitted.info(p)
    tracker.set_status(p, status, note=note)
    snap = submitted.info(p)
    if snap and not had:
        runner.note(aid, p, "tracker", f"kept a copy of what you sent in submitted/ ({snap['resume']}, score {snap['score']})")
    if (status == "interviewing" and (p / "content.yaml").exists() and not (p / "interview_prep.md").exists()
            and "interview_prep" not in runner.active_stages(aid)):
        start_prep(aid)                                    # moving to interviewing builds the prep pack


def mark_contacted(aid: str, name: str, url: str, channel: str) -> None:
    tracker.contacted(app_path(aid), name, url, channel)


def refreeze(aid: str) -> bool:
    p = app_path(aid)
    ok = tracker.refreeze(p)
    if ok:
        runner.note(aid, p, "tracker", "replaced the submitted copy with the current resume")
    return ok


def followup_sent(aid: str) -> None:
    tracker.followed_up(app_path(aid))


# ------------------------------------------------------------------ editing in the browser
def content_for_edit(aid: str) -> dict | None:
    p = app_path(aid) / "content.yaml"
    return _plain(load_yaml(p)) if p.exists() else None


def _entries(new: list, old: list, items: dict, kind: str) -> list[dict]:
    old_by_id = {e["id"]: e for e in old or []}
    out = []
    for e in new or []:
        iid = str(e.get("id", ""))
        if iid not in items or items[iid].kind != kind:
            raise ValueError(f"'{iid}' is not a {kind} in your bank.")
        entry = {"id": iid, "bullets": [" ".join(str(b).split()) for b in e.get("bullets", []) if str(b).strip()]}
        title = " ".join(str(e.get("title") or "").split())
        if title:
            entry["title"] = title
        if "show_context" in old_by_id.get(iid, {}):
            entry["show_context"] = old_by_id[iid]["show_context"]
        out.append(entry)
    return out


def save_content(aid: str, payload: dict) -> dict:
    """Write edited resume content and re-check it. ~1 second, no Claude run."""
    p = app_path(aid)
    if "tailor" in runner.active_stages(aid):
        return {"ok": False, "error": "The tailor is running. Wait for it to finish before editing."}
    if (latex_state(aid) or {}).get("manual"):
        return {"ok": False, "error": "This resume has a hand-edited LaTeX layout. Edit it on the LaTeX tab, or return "
                                      "to the standard layout first."}
    cur = content_for_edit(aid) or {}
    items = load_bank().items
    try:
        new = {
            "summary": " ".join(str(payload.get("summary", "")).split()),
            "coursework": cur.get("coursework", {}), "education_notes": cur.get("education_notes", []),
            "experience": _entries(payload.get("experience"), cur.get("experience"), items, "experience"),
            "projects": _entries(payload.get("projects"), cur.get("projects"), items, "project"),
            "skills": [{"label": " ".join(str(g.get("label", "")).split()),
                        "items": [s.strip() for s in str(g.get("items", "")).split(",") if s.strip()]}
                       for g in payload.get("skills") or [] if str(g.get("label", "")).strip()],
        }
        Content.model_validate(new)
    except ValidationError:
        return {"ok": False, "error": "Every job and project needs at least one bullet, the summary can't be empty, "
                                      "and each skills row needs a label and at least one skill."}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    with _check_locks.setdefault(aid, threading.Lock()):   # one pdflatex per application at a time
        if not (p / "content.tailored.yaml").exists() and (p / "content.yaml").exists():
            shutil.copy2(p / "content.yaml", p / "content.tailored.yaml")
        dump_yaml(new, p / "content.yaml")
        rep = ra_check.run(p, record=False)
    return {"ok": bool(rep.get("ok")), "report": rep,
            "error": "" if rep.get("ok") else "The resume didn't compile: " + "; ".join(rep.get("fixes", []))[:300]}


def revert_content(aid: str) -> bool:
    p = app_path(aid)
    if not (p / "content.tailored.yaml").exists() or "tailor" in runner.active_stages(aid):
        return False
    with _check_locks.setdefault(aid, threading.Lock()):
        shutil.copy2(p / "content.tailored.yaml", p / "content.yaml")
        ra_build.use_fields(p)
        (p / ".build" / "draft.tex").unlink(missing_ok=True)
        ra_check.run(p, record=False)
    runner.note(aid, p, "edit", "reverted to the tailored version")
    return True


# ------------------------------------------------------------------ editing the LaTeX source
def _tex_path(p: Path) -> Path | None:
    b = load_json(p / ".build" / "build.json", {}) or {}
    if b.get("tex") and (p / Path(b["tex"]).name).exists():
        return p / Path(b["tex"]).name
    return next(iter(sorted(p.glob("*_Resume_*.tex"))), None)


def latex_state(aid: str) -> dict | None:
    """The resume's LaTeX source and how it was last compiled. None until there is a resume to typeset."""
    p = app_path(aid)
    b = load_json(p / ".build" / "build.json", {}) or {}
    # Re-typeset when it was never built, was built before the '%% ra:' markers existed, or the template has
    # changed since (a new font). A hand-edited layout is the user's own and is left alone.
    stale = _tex_path(p) is None or "tex_sha" not in b or \
        (not b.get("manual") and b.get("template_sha") != ra_build.template_sha())
    if stale and (p / "content.yaml").exists() and (p / "jd_keywords.json").exists() \
            and "tailor" not in runner.active_stages(aid):
        with _check_locks.setdefault(aid, threading.Lock()):
            try:
                ra_check.run(p, record=False)
            except (SystemExit, ValidationError):
                pass
        b = load_json(p / ".build" / "build.json", {}) or {}
    tex = _tex_path(p)
    if tex is None:
        return None
    draft = p / ".build" / "draft.tex"
    return {"name": tex.name, "source": (draft if draft.exists() else tex).read_text(encoding="utf-8"),
            "draft": draft.exists(), "manual": bool(b.get("manual")), "engine": b.get("engine") or ra_build.engine(),
            "pages": b.get("pages"), "fill": b.get("fill"), "ok": b.get("ok", True), "error": b.get("error", "")}


def save_latex(aid: str, source: str) -> dict:
    """Compile an edited .tex. It replaces the resume only if pdfLaTeX accepts it and every block can still be
    tied to a bank item; otherwise it is kept as a draft and the errors come back with line numbers."""
    p = app_path(aid)
    tex = _tex_path(p)
    if tex is None:
        return {"ok": False, "stage": "missing", "errors": [{"line": 0, "message": "No resume has been built yet."}]}
    if "tailor" in runner.active_stages(aid):
        return {"ok": False, "stage": "busy", "errors": [{"line": 0, "message": "The tailor is running. Wait for it to finish."}]}
    source = source.replace("\r\n", "\n").rstrip() + "\n"
    if len(source) > 200_000:
        return {"ok": False, "stage": "size", "errors": [{"line": 0, "message": "That is far too long for a one-page resume."}]}
    draft = p / ".build" / "draft.tex"
    with _check_locks.setdefault(aid, threading.Lock()):
        res = ra_build.try_source(p, source)
        if not res["ok"]:
            draft.write_text(source, encoding="utf-8")           # nothing is lost, and the last good PDF stays
            return res
        if not (p / "content.tailored.yaml").exists() and (p / "content.yaml").exists():
            shutil.copy2(p / "content.yaml", p / "content.tailored.yaml")
        tex.write_text(source, encoding="utf-8")
        draft.unlink(missing_ok=True)
        rep = ra_check.run(p, record=False)
    if not rep.get("ok"):
        return {"ok": False, "stage": "structure", "errors": [{"line": 0, "message": rep["build"].get("error", "The check failed.")}]}
    return {"ok": True, "report": rep}


def reset_layout(aid: str) -> None:
    """Back to the template's layout. Wording changed in the .tex stays (it is already in the fields)."""
    p = app_path(aid)
    with _check_locks.setdefault(aid, threading.Lock()):
        ra_build.use_fields(p)
        (p / ".build" / "draft.tex").unlink(missing_ok=True)
        ra_check.run(p, record=False)
    runner.note(aid, p, "edit", "returned to the standard LaTeX layout (your version is kept as .build/manual_backup.tex)")


def discard_draft(aid: str) -> None:
    (app_path(aid) / ".build" / "draft.tex").unlink(missing_ok=True)


# ------------------------------------------------------------------ bank / gaps jobs
def start_add_project(description: str) -> Job:
    return runner.submit("add_project", f"/add-project {description.strip()}")


# How big a gap-closing project should be. The skill (.claude/skills/gap-spec) defines what each size contains.
SPEC_LEVELS = {
    "easy": ("Easy", "Just enough. The smallest project that makes the keyword true on your resume: about one weekend, "
                     "usually an add-on to something you already built."),
    "medium": ("Medium", "A solid standalone project: 2 to 4 weekends, with results you can show."),
    "complex": ("Complex", "A portfolio piece: 6 to 10 weekends, closes several gaps at once, deep enough to carry an interview."),
}


def start_gap_spec(keywords: str, level: str = "medium") -> Job:
    level = level if level in SPEC_LEVELS else "medium"
    return runner.submit("gap_spec", f"/gap-spec level={level} {keywords.strip()}")


# ------------------------------------------------------------------ notifications
def finished_jobs() -> list[dict]:
    out = []
    for j in runner.jobs.values():
        if j.active:
            continue
        name = STAGE_NAMES.get(j.stage, j.stage)
        body, url = "", f"/jobs/{j.id}"
        if j.app:
            try:
                p = app_path(j.app)
                meta = _meta(p)
                body = " · ".join(x for x in (meta.get("role"), meta.get("company")) if x)
                w = _waiting(p, runner.active_stages(j.app))
                if j.status == "done" and w:
                    body += " · needs your " + ("answers" if w == "answers" else "decision")
                url = f"/app/{j.app}"
            except FileNotFoundError:
                pass
        verb = {"done": "finished", "error": "failed", "cancelled": "cancelled"}.get(j.status, j.status)
        if j.limit_retries and j.status == "done":
            verb = "finished after a usage-limit pause"
        out.append({"id": j.id, "status": j.status, "title": f"{name} {verb}", "body": body, "url": url})
    return out


# ------------------------------------------------------------------ setup: the bank built from an uploaded resume
def start_import() -> Job:
    return runner.submit("import_resume", "/import-resume", on_done=_after_import)


def _after_import(job: Job) -> None:
    """The skill is told to trace its own output to the upload; the server does it regardless and holds back
    whatever does not trace (ra/onboard.py), so nothing reaches a resume that the person never wrote."""
    if job.status != "done":
        return
    from ra import onboard
    rep = onboard.import_check(enforce=True)
    c = rep.get("counts") or {}
    job.log.append(f"checked against your upload: {c.get('jobs', 0)} jobs, {c.get('projects', 0)} projects, {c.get('facts', 0)} facts")
    if rep["held"]:
        job.log.append(f"{len(rep['held'])} line(s) were not in your upload and are held back until you accept them")
    for e in rep["errors"]:
        job.log.append(f"problem: {e}")
    if rep["errors"]:                              # nothing usable was written: say so instead of looking finished
        refused = len(getattr(job, "denials", []) or [])
        job.status = "error"
        job.error = rep["errors"][0] + (f" Claude Code refused {refused} action(s) during the import (see the log above)." if refused else "") \
            + " Press Build my bank to try again."


def add_term(aid: str, item: str, term: str) -> None:
    """The person says a refused word is true for this job or project: add it to the bank item and check again."""
    bankedit.add_tech(item, term)
    p = app_path(aid)
    if (p / "content.yaml").exists() and "tailor" not in runner.active_stages(aid):
        with _check_locks.setdefault(aid, threading.Lock()):
            ra_check.run(p, record=False)
