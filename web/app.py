"""Local web UI. Run with ./start.sh (binds 127.0.0.1 only).

Why the token + Host check: this server can start Claude Code runs. Without them, any web page you visit
could POST a crafted "job description" to http://127.0.0.1:5057 (CSRF), or reach it through DNS rebinding.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import subprocess
import time

from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)

from ra import bankedit, insights, tracker
from ra import gaps as ra_gaps
from ra.bank import has_bank, load_bank
from ra.util import APPS, BANK, config, load_json

from . import compare, pipeline, setup_routes
from .pipeline import runner

cfg = config()
HOST, PORT = cfg["server"]["host"], int(os.environ.get("RA_PORT") or cfg["server"]["port"])
TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

app = Flask(__name__)
app.secret_key = secrets.token_bytes(24)        # only signs the flash-message cookie; new on every launch
app.config["TEMPLATES_AUTO_RELOAD"] = True      # template edits show on refresh, no restart needed


@app.before_request
def _guard():
    if request.host not in ALLOWED_HOSTS:
        abort(403)
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] not in ALLOWED_HOSTS:
            abort(403)
        if request.form.get("_token") != TOKEN:
            abort(403)
    if not has_bank() and request.endpoint not in setup_routes.OPEN_WITHOUT_BANK:
        return redirect(url_for("setup_page"))               # nothing to work from yet: every page leads to setup


def _pause() -> dict | None:
    """Set while runs are waiting for the subscription's usage limit to reset."""
    if not runner.paused():
        return None
    until = dt.datetime.fromtimestamp(runner.paused_until)
    same_day = until.date() == dt.date.today()
    return {"until": until.strftime("%H:%M" if same_day else "%a %H:%M"), "epoch": runner.paused_until,
            "waiting": sum(1 for j in runner.jobs.values() if j.active)}


@app.context_processor
def _inject():
    # nav_apps feeds the search box in the top bar (every page), so it stays small.
    nav = [{"id": r["id"], "role": r["role"] or "Untitled role", "company": r["company"] or "", "status": r["status"],
            "score": r.get("score"), "url": url_for("app_page", aid=r["id"]), "hue": pipeline.hue(r["company"] or r["id"])}
           for r in tracker.all_rows()]
    return {"token": TOKEN, "running_jobs": [j for j in runner.jobs.values() if j.active], "pause": _pause(),
            "usage": runner.usage_windows(), "nav_apps": nav}


@app.template_filter("ident")
def _ident(text: str) -> str:
    """An application id as a CSS identifier (names the element that morphs between the board and its page)."""
    return "pin-" + re.sub(r"[^A-Za-z0-9_-]", "-", text or "")


@app.template_filter("shortdate")
def _shortdate(iso: str) -> str:
    """2026-11-29 -> Nov 29 (with the year when it isn't this one)."""
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return iso or ""
    return f"{d:%b} {d.day}" + ("" if d.year == dt.date.today().year else f", {d.year}")


@app.template_filter("hue")
def _hue(text: str) -> int:
    return pipeline.hue(text)


def _resolve(aid: str) -> str:
    while aid in runner.moved:
        aid = runner.moved[aid]
    return aid


def _path(aid: str):
    try:
        return pipeline.app_path(aid)
    except FileNotFoundError:
        abort(404)


# ------------------------------------------------------------------ dashboard / new
@app.get("/")
def dashboard():
    rows = tracker.all_rows()
    try:
        radar = ra_gaps.radar(10)
    except Exception:
        radar = []
    followups = tracker.followups()
    for f in followups:                                      # cached result of the last posting check, if any
        f["posting"] = (load_json(APPS / f["id"] / "posting.json", {}) or {}).get("status")
    cards = pipeline.cards()
    counts = {g: sum(1 for c in cards if c["group"] == g) for g, _name in pipeline.BOARD_GROUPS}
    from ra import onboard
    return render_template("dashboard.html", rows=rows, cards=cards, followups=followups, radar=radar,
                           unplaced=[s.get("skill") for s in onboard.pending()["skills"]],
                           needs=pipeline.needs_you(), statuses=tracker.STATUSES, groups=pipeline.BOARD_GROUPS,
                           counts=counts, submitted=sorted(tracker.SUBMITTED), today=dt.date.today().isoformat())


@app.get("/status.json")
def status_json():
    return jsonify(running=sum(1 for j in runner.jobs.values() if j.active), needs_you=len(pipeline.needs_you()),
                   finished=pipeline.finished_jobs(), pause=_pause(), app="resume-agent")


@app.post("/resume")
def resume_runs():
    runner.resume_now()
    flash("Runs are continuing. If the limit has not reset yet, they will pause again.")
    return redirect(request.form.get("next") or url_for("dashboard"))


@app.get("/new")
def new_form():
    return render_template("new.html")


@app.post("/new")
def new_submit():
    f = request.form
    jd = f.get("jd", "").strip()
    blocks = pipeline.split_batch(jd)
    if len(blocks) > 1:                                      # several postings pasted at once
        started, notes = pipeline.start_batch(blocks)
        flash(f"Queued {len(started)} posting{'s' if len(started) != 1 else ''}. "
              "They are analyzed two at a time; anything that needs you shows up under “Needs you”.")
        for n in notes:
            flash(n)
        return redirect(url_for("dashboard"))
    if len(jd.split()) < 30:
        return render_template("new.html", error="Paste the full job description (at least a few sentences).", form=f)
    dup = tracker.find_link(f.get("link", ""))
    if dup and not f.get("again"):
        return render_template("new.html", form=f, dup=dup,
                               error="You already have an application for this link. Tick the box below to add it again anyway.")
    aid = pipeline.start_new(f.get("company", ""), f.get("role", ""), f.get("link", ""), jd, f.get("req_id", ""))
    return redirect(url_for("app_page", aid=aid))


# ------------------------------------------------------------------ application page
def _page_context(aid: str) -> dict:
    latex = pipeline.latex_state(aid)             # first: it may (re)build a resume made by an older version
    st = pipeline.state(aid)
    p = pipeline.app_path(aid)
    events = runner.events(aid)
    history = events[-80:] if events else (p / "run.log").read_text().splitlines()[-80:] if (p / "run.log").exists() else []
    files = sorted(x.name for x in p.iterdir() if x.suffix in (".pdf", ".tex", ".md", ".json", ".yaml"))
    bank = load_bank()
    read = lambda name: (p / name).read_text(encoding="utf-8") if (p / name).exists() else ""
    return dict(
        aid=aid, st=st, rep=st["report"], history=history, since=len(events), files=files,
        resume_pdf=next((x for x in files if "_Resume_" in x and x.endswith(".pdf")), None),
        cover_pdf=next((x for x in files if "_CoverLetter_" in x and x.endswith(".pdf")), None),
        items=bank.items, notes=read("tailor_notes.md"), prep=read("interview_prep.md"),
        row=next((r for r in tracker.all_rows() if r["id"] == aid), {}), statuses=tracker.STATUSES,
        content=pipeline.content_for_edit(aid), cmp=compare.build(p), latex=latex,
        can_revert=(p / "content.tailored.yaml").exists(), others=pipeline.needs_you(exclude=aid),
        bank_json={iid: {"title": it.title, "kind": it.kind, "bullets": it.bullets} for iid, it in bank.items.items()},
    )


@app.get("/app/<path:aid>")
def app_page(aid):
    real = _resolve(aid)
    if real != aid:
        return redirect(url_for("app_page", aid=real))
    _path(aid)
    return render_template("app.html", **_page_context(aid))


@app.get("/app/<path:aid>/thumb.png")
def app_thumb(aid):
    """First page of the resume as an image, for the board."""
    aid = _resolve(aid)
    _path(aid)
    t = pipeline.thumbnail(aid)
    if t is None:
        abort(404)
    return send_from_directory(t.parent, t.name, max_age=0)


@app.get("/app/<path:aid>/strip")
def app_strip(aid):
    aid = _resolve(aid)
    _path(aid)
    return render_template("_strip.html", aid=aid, st=pipeline.state(aid))


@app.get("/app/<path:aid>/stream")
def app_stream(aid):
    aid = _resolve(aid)
    since = int(request.args.get("since", 0))

    def gen():
        i, last_running = since, None
        while True:
            ev = runner.events(_resolve(aid))
            while i < len(ev):
                yield f"data: {json.dumps(ev[i])}\n\n"
                i += 1
            running = tuple(sorted(runner.active_stages(_resolve(aid))))
            if last_running is not None and running != last_running:
                yield "event: state\ndata: changed\n\n"
            last_running = running
            time.sleep(0.6)

    return Response(gen(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/app/<path:aid>/answers")
def app_answers(aid):
    g = load_json(_path(aid) / "gaps.json", {})
    f = request.form
    answers = {"missing": [], "unverified": []}
    for i, row in enumerate(g.get("missing", [])):
        has = f.get(f"m{i}_has") == "yes"
        a = {"keyword": row["keyword"], "has": has}
        if has and row.get("category") == "certification":       # held, not "used somewhere": it joins the certifications
            a["certification"] = True
        elif has:
            item = f.get(f"m{i}_item", "")
            how = f.get(f"m{i}_how", "").strip()
            if not item or not how:
                flash("For every “Yes”, pick where you used it and describe what you did.")
                return redirect(url_for("app_page", aid=aid))
            a |= {"item": item, "how": how}
        answers["missing"].append(a)
    for j, row in enumerate(g.get("unverified", [])):
        action = f.get(f"u{j}_action", "reject")
        answers["unverified"].append({"keyword": row["keyword"], "item": row["item"], "kind": row["kind"],
                                      "text": row["text"], "action": action, "new_text": f.get(f"u{j}_new", "").strip()})
    pipeline.submit_answers(aid, answers)
    return redirect(url_for("app_page", aid=aid))


@app.post("/app/<path:aid>/content")
def app_content(aid):
    """Save edited resume content and re-score it. Returns re-rendered fragments for the page."""
    _path(aid)
    try:
        payload = json.loads(request.form.get("payload", "{}"))
    except json.JSONDecodeError:
        return jsonify(ok=False, error="Could not read the edit."), 400
    res = pipeline.save_content(aid, payload)
    if not res["ok"]:
        return jsonify(ok=False, error=res["error"])
    return _checked(aid, res["report"])


def _checked(aid: str, rep: dict):
    """What the page needs after either editor saved: new score, flags, and the re-rendered panels."""
    ctx = _page_context(aid)
    latex = ctx["latex"] or {}
    return jsonify(ok=True, score=rep["score"], passed=rep["passed"], violations=rep.get("truth_violations", []),
                   gates=rep["gates"], pdf=ctx["resume_pdf"], tex=latex.get("source", ""), manual=bool(latex.get("manual")),
                   pages=rep["layout"]["pages"], fill=rep["layout"]["fill"],
                   html={"score": render_template("_score.html", **ctx), "fixes": render_template("_fixes.html", **ctx),
                         "compare": render_template("_compare.html", **ctx), "fields": render_template("_fields.html", **ctx),
                         "srcbar": render_template("_srcbar.html", **ctx)})


@app.post("/app/<path:aid>/latex")
def app_latex(aid):
    """Compile an edited .tex with pdfLaTeX, then run the same checks as every other edit."""
    _path(aid)
    res = pipeline.save_latex(aid, request.form.get("source", ""))
    if not res["ok"]:
        return jsonify(ok=False, stage=res["stage"], errors=res["errors"])
    return _checked(aid, res["report"])


@app.post("/app/<path:aid>/action")
def app_action(aid):
    _path(aid)
    f = request.form
    act = f.get("action")
    if act == "retailor":
        pipeline.start_tailor(aid, f.get("note", ""))
    elif act in ("go", "skip"):
        pipeline.decide(aid, act)
    elif act == "analyze":
        pipeline.start_analyze(aid)
    elif act == "recruiters":
        pipeline.start_recruiters(aid)
    elif act == "outreach":
        pipeline.maybe_outreach(aid, force=True)
    elif act in ("followup", "followup_force"):
        if pipeline.start_followup(aid, force=act == "followup_force") is None:
            flash("The posting looks closed, so no follow-up was drafted. See “Posting” below to draft one anyway.")
    elif act == "posting":
        st = pipeline.check_posting(aid)
        flash(f"Posting is {st['status']}: {st['evidence']}.")
    elif act == "refreeze":
        if not pipeline.refreeze(aid):
            flash("There is no resume PDF to keep yet.")
    elif act == "ask_me":
        if not pipeline.ask_me(aid, f.get("keyword", "")):
            flash("That keyword isn't using an earlier answer.")
    elif act == "latex_reset":
        pipeline.reset_layout(aid)
    elif act == "latex_discard":
        pipeline.discard_draft(aid)
    elif act == "followup_sent":
        pipeline.followup_sent(aid)
    elif act == "prep":
        pipeline.start_prep(aid)
    elif act == "revert":
        if not pipeline.revert_content(aid):
            flash("Nothing to revert to yet.")
    elif act == "status":
        pipeline.set_status(aid, f.get("status", ""), f.get("note", ""))
    elif act == "contacted":
        pipeline.mark_contacted(aid, f.get("name", ""), f.get("url", ""), f.get("channel", "linkedin"))
    elif act == "add_term":
        try:
            pipeline.add_term(aid, f.get("item", ""), f.get("term", ""))
            flash(f"“{f.get('term', '')}” added to your bank, and the resume re-checked.")
        except (bankedit.BankEditError, KeyError) as e:
            flash(str(e) if isinstance(e, bankedit.BankEditError) else "Choose the job or project where you used it.")
    elif act == "open":
        from . import system
        system.open_folder(pipeline.app_path(aid))
    if f.get("back") == "dashboard":
        return redirect(url_for("dashboard"))
    return redirect(url_for("app_page", aid=aid))


@app.get("/files/<path:relpath>")
def files(relpath):
    p = (APPS / relpath).resolve()
    if APPS.resolve() not in p.parents or not p.is_file():
        abort(404)
    return send_from_directory(p.parent, p.name)


# ------------------------------------------------------------------ bank / gaps / insights
@app.get("/bank")
def bank_page():
    ideas = sorted((BANK / "project_ideas").glob("*.md"))
    jobs = [j for j in runner.jobs.values() if j.stage == "add_project"]
    return render_template("bank.html", bank=load_bank(), ideas=[(x.name, x.read_text()) for x in ideas], jobs=jobs)


@app.post("/bank/add")
def bank_add():
    desc = request.form.get("description", "").strip()
    if len(desc.split()) < 8:
        flash("Describe the project in at least a sentence or two.")
        return redirect(url_for("bank_page"))
    job = pipeline.start_add_project(desc)
    return redirect(url_for("job_page", jid=job.id))


@app.post("/bank/edit")
def bank_edit():
    f = request.form
    act, item, text = f.get("action"), f.get("item", ""), f.get("text", "").strip()
    try:
        if act in ("confirm", "reject"):
            getattr(bankedit, act)(item, f.get("kind", "fact"), text)
        elif act == "add_fact":
            bankedit.add_fact(item, text)
        elif act == "add_tech":
            bankedit.add_tech(item, text)
        elif act == "links":
            bankedit.set_links(f.get("linkedin", ""), f.get("github", ""))
        elif act == "ask_again":
            bankedit.ask_again(text)
        elif act == "profile":
            bankedit.set_profile({k: f.get(k, "") for k in ("name", "email", "phone", "location", "linkedin", "github", "website",
                                                             "target_roles", "years_experience", "resources") if k in f})
        elif act == "item":
            bankedit.set_item(item, {k: f.get(k, "") for k in ("title", "org", "location", "start", "end", "date_label") if k in f})
        elif act == "rules":
            bankedit.set_rules(f.get("rules", ""))
        elif act == "add_cert":
            bankedit.add_certification(f.get("name", ""), f.get("issuer", ""), f.get("date", ""))
        elif act == "remove_cert":
            bankedit.remove_certification(f.get("name", ""))
        else:
            abort(400)
        flash("Saved to your bank.")
        dropped = pipeline.refresh_waiting()                 # postings still waiting on questions see the change now
        if dropped:
            flash(f"{len(dropped)} waiting posting{'s' if len(dropped) != 1 else ''} had questions removed, since your bank now answers them.")
    except (bankedit.BankEditError, KeyError) as e:
        flash(str(e) if isinstance(e, bankedit.BankEditError) else "That bank item no longer exists.")
    return redirect(url_for("bank_page") + (f"#{item}" if item else ""))


@app.get("/gaps")
def gaps_page():
    ideas = sorted((BANK / "project_ideas").glob("*.md"))
    return render_template("gaps.html", radar=ra_gaps.radar(40), ideas=[(x.name, x.read_text()) for x in ideas],
                           jobs=[j for j in runner.jobs.values() if j.stage == "gap_spec"], levels=pipeline.SPEC_LEVELS)


@app.post("/gaps/spec")
def gaps_spec():
    kw = request.form.get("keywords", "").strip()
    if not kw:
        flash("Tick at least one keyword first.")
        return redirect(url_for("gaps_page"))
    job = pipeline.start_gap_spec(kw, request.form.get("level", "medium"))
    return redirect(url_for("job_page", jid=job.id))


@app.get("/insights")
def insights_page():
    return render_template("insights.html", d=insights.compute())


# ------------------------------------------------------------------ jobs
@app.get("/jobs/<jid>")
def job_page(jid):
    job = runner.jobs.get(jid) or abort(404)
    return render_template("job.html", job=job)


@app.post("/jobs/<jid>/cancel")
def job_cancel(jid):
    job = runner.jobs.get(jid) or abort(404)
    runner.cancel(jid)
    return redirect(url_for("app_page", aid=job.app) if job.app else url_for("job_page", jid=jid))


@app.get("/jobs/<jid>/stream")
def job_stream(jid):
    job = runner.jobs.get(jid) or abort(404)
    since = int(request.args.get("since", 0))

    def gen():
        i = since
        while True:
            while i < len(job.log):
                yield f"data: {json.dumps(job.log[i])}\n\n"
                i += 1
            if not job.active:
                yield "event: state\ndata: done\n\n"
                return
            time.sleep(0.6)

    return Response(gen(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})


setup_routes.register(app)


def main():
    print(f"Resume Agent on http://{HOST}:{PORT}  (Ctrl+C to stop)")
    app.run(host=HOST, port=PORT, threaded=True, debug=False)


if __name__ == "__main__":
    main()
