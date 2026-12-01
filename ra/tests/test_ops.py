"""Things that keep a run honest and unattended: the frozen copy of what was sent, the posting check before a
follow-up, the server-side finish after each stage, and the tailor's round limit.
(The usage-limit pause is tested in test_runner.py, with a stand-in for the `claude` program.)"""
from __future__ import annotations

import json
import time

import pytest

import ra.bank
from ra import check, posting, submitted, tools, tracker
from ra.newapp import _role_folder
from ra.score import _stem, _tokens
from ra.util import dump_json, dump_yaml, load_json, load_yaml
from test_features import JOB, STRONG, _new_app, _with_resume
from test_ra import JD, sample_app

needs_latex = pytest.mark.skipif(tools.find("pdflatex") is None, reason="pdflatex not installed")


# ---------------------------------------------------------------- names, stemmer
def test_a_long_role_never_truncates_the_req_id():
    name = _role_folder("Senior Backend Engineer (Entry Level), Shipment Tracking and Carrier Integrations", "REQ0417733")
    assert name.endswith("_REQ0417733") and not name.split("_REQ")[0].endswith("_") and len(name) <= 81
    assert len(name.split("_REQ")[0]) <= 56 and name.startswith("Senior_Backend_Engineer_Entry_Level")     # cut between words


def test_word_forms_agree_for_phrase_overlap():
    assert _stem("translate") == _stem("translated") == _stem("translating")
    assert _stem("verify") == _stem("verifies") == _stem("verified")
    assert _stem("debug") == _stem("debugging") and _stem("class") != _stem("clas")
    assert _tokens("translate specifications into test plans") <= _tokens("Translated the API specification into a test plan")


# ---------------------------------------------------------------- frozen copy of what was sent
@needs_latex
def test_marking_applied_freezes_what_was_sent(pipe):
    aid = _new_app(pipe, STRONG)
    content = _with_resume(pipe, aid)
    p = pipe.app_path(aid)
    pipe.save_content(aid, {"summary": content["summary"], "experience": content["experience"], "projects": content["projects"],
                            "skills": [{"label": g["label"], "items": ", ".join(g["items"])} for g in content["skills"]]})
    assert submitted.info(p) is None
    pipe.set_status(aid, "applied")
    snap = submitted.info(p)
    assert snap and (p / "submitted" / snap["resume"]).exists() and (p / "submitted" / "content.yaml").exists()
    assert tracker.get(p)["submitted"]["score"] == snap["score"] and not submitted.changed_since(p)

    sent = (p / "submitted" / snap["resume"]).read_bytes()
    content["experience"][0]["bullets"] = content["experience"][0]["bullets"][:1]          # edit after applying
    pipe.save_content(aid, {"summary": content["summary"], "experience": content["experience"], "projects": content["projects"],
                            "skills": [{"label": g["label"], "items": ", ".join(g["items"])} for g in content["skills"]]})
    assert submitted.changed_since(p) and (p / "submitted" / snap["resume"]).read_bytes() == sent
    assert submitted.content_path(p) == p / "submitted" / "content.yaml"                    # interview prep reads this one
    pipe.set_status(aid, "interviewing")
    assert (p / "submitted" / snap["resume"]).read_bytes() == sent                          # later statuses don't re-freeze
    assert pipe.refreeze(aid) and not submitted.changed_since(p)


def test_nothing_is_frozen_when_there_is_no_resume_yet(pipe):
    aid = _new_app(pipe, STRONG)
    pipe.set_status(aid, "applied")
    assert submitted.info(pipe.app_path(aid)) is None and "submitted" not in tracker.get(pipe.app_path(aid))


# ---------------------------------------------------------------- is the posting still up?
@pytest.mark.parametrize("code, final, body, title, want", [
    (404, "u", "", "Backend Engineer", "closed"),
    (200, "u", "<h1>Sorry, this job is no longer available</h1>", "Backend Engineer", "closed"),
    (200, "u", "<title>Senior Backend Engineer</title> Apply now", "Senior Backend Engineer", "open"),
    (200, "u", "<div id=root></div><script src=app.js></script>", "Senior Backend Engineer", "unknown"),
    (403, "u", "", "Backend Engineer", "unknown"),
    (0, "u", "TimeoutError", "Backend Engineer", "unknown"),
])
def test_posting_page_rules(code, final, body, title, want):
    assert posting.classify("https://example.com/job", code, final, body, title)[0] == want


def test_greenhouse_redirect_means_closed():
    assert posting.classify("https://boards.greenhouse.io/acme/jobs/1", 200, "https://boards.greenhouse.io/acme?error=true", "<html>Jobs</html>")[0] == "closed"


def test_workday_is_asked_through_its_job_api_and_the_answer_is_cached(tmp_path, monkeypatch):
    calls = []

    def fake_get(url, accept="text/html"):
        calls.append(url)
        return 200, url, json.dumps({"jobPostingInfo": {"title": "Backend Engineer", "postedOn": "Posted 3 Days Ago", "canApply": True}})
    monkeypatch.setattr(posting, "_get", fake_get)
    dump_json({"link": "https://acme.wd1.myworkdayjobs.com/External/job/US-Oregon-Portland/Backend-Engineer_JR1-1/apply?source=x"}, tmp_path / "meta.json")
    st = posting.check(tmp_path)
    assert st["status"] == "open" and "3 Days Ago" in st["evidence"]
    assert calls == ["https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/External/job/US-Oregon-Portland/Backend-Engineer_JR1-1"]
    posting.check(tmp_path)
    assert len(calls) == 1                                           # cached for the next 12 hours
    monkeypatch.setattr(posting, "_get", lambda url, accept="": (404, url, ""))
    assert posting.check(tmp_path, force=True)["status"] == "closed"
    assert posting.record(tmp_path, "open", "the page shows an Apply button")["by"] == "page read"


def test_no_follow_up_is_drafted_for_a_closed_posting_unless_asked(pipe, monkeypatch):
    aid = _new_app(pipe, STRONG)
    before = len(pipe.runner.submitted)
    monkeypatch.setattr(pipe.ra_posting, "check", lambda p, force=False: {"status": "closed", "evidence": "HTTP 404", "checked": "now"})
    assert pipe.start_followup(aid) is None and len(pipe.runner.submitted) == before
    assert pipe.start_followup(aid, force=True) is not None and pipe.runner.submitted[-1] == "followup"
    monkeypatch.setattr(pipe.ra_posting, "check", lambda p, force=False: {"status": "unknown", "evidence": "js page", "checked": "now"})
    assert pipe.start_followup(aid) is not None                       # unknown never blocks


# ---------------------------------------------------------------- what a stage run may not do
def test_stage_runs_get_no_sub_agents_and_no_bank_writes():
    import web.runner as R
    for stage in ("analyze", "tailor", "recruiters", "outreach", "followup", "interview_prep"):
        assert {"Agent", "Edit(/bank/**)", "Write(/bank/**)"} <= set(R.STAGE_DENY[stage])


# ---------------------------------------------------------------- the server finishes what a skill skipped
def _job(P, aid, stage):
    from web.runner import Job
    return Job(id="t", stage=stage, prompt="", app=aid, app_path=P.app_path(aid), status="done")


CONTACT = {"name": "Jordan Recruiter", "title": "University Recruiter", "linkedin_url": "https://www.linkedin.com/in/jordan-example",
           "category": "recruiter", "why": "Recruits new-grad backend roles", "confidence": "high", "source_url": "https://example.com/a"}
PARA = ("I built and maintained REST APIs in Python at Northwind Logistics for three years after a summer internship at "
        "Brightlane Labs, cutting API latency and moving nine services from virtual machines to Docker containers on Kubernetes. ") * 2


@needs_latex
def test_unvalidated_contacts_and_unlinted_drafts_are_checked_by_the_server(pipe):
    aid = _new_app(pipe, STRONG)
    _with_resume(pipe, aid)
    p = pipe.app_path(aid)
    check.run(p, record=False)
    dump_json({"company": "TestCo", "contacts": [CONTACT], "best_first": "Jordan Recruiter"}, p / "recruiters.json")
    pipe._after_recruiters(_job(pipe, aid, "recruiters"))               # the skill never ran `ra recruiters`
    assert load_json(p / ".build" / "recruiters_check.json")["ok"] and (p / "recruiters.md").exists()
    assert pipe.runner.submitted[-1] == "outreach"                      # and outreach follows as usual

    dump_json({"cover_letter": {"paragraphs": [PARA, PARA, PARA]},
               "messages": [{"contact": "Jordan Recruiter", "linkedin_note": "Hi Jordan — quick question about [team]."}]}, p / "outreach.json")
    for j in pipe.runner.jobs.values():
        j.status = "done"
    pipe._after_outreach(_job(pipe, aid, "outreach"))                   # the skill never ran `ra outreach`
    errs = load_json(p / ".build" / "outreach.json")["lint_errors"]
    assert any("em dash" in e for e in errs) and any("placeholder" in e for e in errs)
    assert (p / "outreach.md").exists()
    assert any(r["stage"] == "outreach" and r["state"] == "fail" for r in pipe.state(aid)["strip"])


def test_a_contact_without_a_source_fails_and_blocks_outreach(pipe):
    aid = _new_app(pipe, STRONG)
    p = pipe.app_path(aid)
    for j in pipe.runner.jobs.values():
        j.status = "done"
    dump_json({"company": "TestCo", "contacts": [CONTACT | {"source_url": ""}]}, p / "recruiters.json")
    n = len(pipe.runner.submitted)
    pipe._after_recruiters(_job(pipe, aid, "recruiters"))
    res = load_json(p / ".build" / "recruiters_check.json")
    assert res["ok"] is False and "source_url" in res["error"] and len(pipe.runner.submitted) == n
    assert any(r["stage"] == "recruiters" and r["state"] == "fail" for r in pipe.state(aid)["strip"])


# ---------------------------------------------------------------- tailor rounds: limit, and never end below the best
@needs_latex
def test_round_limit_is_announced_and_the_best_round_can_be_restored(box):
    # one more required keyword, which only the second project shows
    app = sample_app(box, JD | {"keywords": JD["keywords"] + [{"term": "scikit-learn", "importance": "required", "category": "tool"}]})
    good = (app / "content.yaml").read_text(encoding="utf-8")
    best = check.run(app)                                              # round 1
    c = load_yaml(app / "content.yaml")
    c["experience"][0]["bullets"] = c["experience"][0]["bullets"][:1]  # round 2 throws good material away
    c["projects"] = c["projects"][:1]
    time.sleep(0.01)
    dump_yaml(c, app / "content.yaml")
    worse = check.run(app)
    assert worse["score"] < best["score"] and worse["best"]["round"] == 1
    text = check.summary(worse)
    assert "round=2/" in text and "NOTE: round 1 scored" in text and "--restore-best" in text
    assert "LIMIT: that was round 6 of 6" in check.summary(worse | {"passed": False, "run_round": 6, "max_rounds": 6})
    assert "PASSED: stop here" in check.summary(worse | {"passed": True})
    back = check.restore_best(app)
    assert back and back["score"] == best["score"] and (app / "content.yaml").read_text(encoding="utf-8") == good
    assert check.restore_best(app) is None and len(load_json(app / ".build" / "history.json")) == 2


# ---------------------------------------------------------------- every page renders; the guard still holds
@needs_latex
def test_pages_render_and_the_latex_route_is_guarded(pipe, monkeypatch):
    import web.app as A
    monkeypatch.setattr(A, "runner", pipe.runner)
    aid = _new_app(pipe, STRONG)
    _with_resume(pipe, aid)
    client = A.app.test_client()
    base = f"http://127.0.0.1:{A.PORT}"
    page = client.get(f"/app/{aid}", base_url=base)
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and 'id="tex-src"' in html and "%% ra:summary" in html and "pdfTeX" in html
    for url in ("/", "/bank", "/gaps", "/insights", "/new", "/status.json"):
        assert client.get(url, base_url=base).status_code == 200, url
    src = pipe.latex_state(aid)["source"]
    assert client.post(f"/app/{aid}/latex", data={"source": src}, base_url=base).status_code == 403           # no token
    assert client.get(f"/app/{aid}", base_url="http://evil.example").status_code == 403                       # wrong host
    ok = client.post(f"/app/{aid}/latex", data={"_token": A.TOKEN, "source": src.replace(r"\vspace{-8pt}", r"\vspace{-9pt}")}, base_url=base).get_json()
    assert ok["ok"] and ok["manual"] and ok["pages"] == 1 and "your layout" in ok["html"]["srcbar"] and "disabled" in ok["html"]["fields"]
    bad = client.post(f"/app/{aid}/latex", data={"_token": A.TOKEN, "source": src.replace(r"\item", r"\itemm", 1)}, base_url=base).get_json()
    assert not bad["ok"] and bad["stage"] == "compile" and bad["errors"][0]["line"] > 0
    pipe.runner.pause(None)
    paused = client.get("/", base_url=base).get_data(as_text=True)
    assert "usage limit was reached" in paused and client.get("/status.json", base_url=base).get_json()["pause"]["until"]
    assert client.post("/resume", data={"_token": A.TOKEN}, base_url=base).status_code == 302 and not pipe.runner.paused()
    pipe.set_status(aid, "applied")
    sent = client.get(f"/app/{aid}", base_url=base).get_data(as_text=True)
    assert "What you sent" in sent and "/submitted/" in sent


# ---------------------------------------------------------------- the board: one card per application, with its page
@needs_latex
def test_board_draws_each_application_and_its_first_page(pipe, monkeypatch):
    import web.app as A
    monkeypatch.setattr(A, "runner", pipe.runner)
    aid = _new_app(pipe, STRONG)
    client, base = A.app.test_client(), f"http://127.0.0.1:{A.PORT}"
    before = client.get("/", base_url=base).get_data(as_text=True)
    assert 'class="pin-state"' in before and f"/app/{aid}/thumb.png" not in before       # no resume yet: a placeholder
    assert client.get(f"/app/{aid}/thumb.png", base_url=base).status_code == 404
    _with_resume(pipe, aid)
    check.run(pipe.app_path(aid))                                                           # what a tailor run leaves: the PDF
    html = client.get("/", base_url=base).get_data(as_text=True)
    assert f"/app/{aid}/thumb.png?v=" in html and 'id="lanes"' in html and 'id="nav-data"' in html
    png = client.get(f"/app/{aid}/thumb.png", base_url=base)
    assert png.status_code == 200 and png.data[:8] == b"\x89PNG\r\n\x1a\n"
    card = next(c for c in pipe.cards() if c["id"] == aid)
    assert card["thumb"] and 0 <= card["hue"] < 360 and card["group"] in dict(pipe.BOARD_GROUPS)
    assert pipe.hue("Acme") == pipe.hue(" acme ")                                          # one colour per company
    page = client.get(f"/app/{aid}", base_url=base).get_data(as_text=True)                 # the workspace and its tabs
    for part in ('data-go="overview"', 'data-go="edit"', 'data-panel="keywords"', 'data-panel="activity"', 'class="ring',
                 'id="preview-toggle"', f'view-transition-name:{A._ident(aid)}'):
        assert part in page, part
    pipe.set_status(aid, "applied")
    assert next(c for c in pipe.cards() if c["id"] == aid)["group"] == "sent"


# ---------------------------------------------------------------- an answer given once is never asked for again
def _kws(*specs):
    """('term', 'same_as' or None) -> a posting's keyword list, plus two the bank certainly backs."""
    base = [{"term": "Python", "importance": "required", "category": "language"},
            {"term": "REST APIs", "importance": "required", "category": "standard"}]
    return STRONG | {"keywords": base + [{"term": t, "importance": "preferred", "category": "other"} | ({"same_as": s} if s else {})
                                         for t, s in specs]}


def _questions(pipe, aid):
    g = load_json(pipe.app_path(aid) / "gaps.json")
    return sorted(r["keyword"] for r in g["missing"] + g["unverified"])


ANNEALING = {"keyword": "quantum annealing", "has": True, "item": "trailmap", "how": "Tuned the tile cache search with quantum annealing"}
ZK_YES = {"keyword": "zero-knowledge proofs", "has": True, "item": "trailmap", "how": "Wrote a toy zero-knowledge proofs checker"}
ZK_NO = {"keyword": "zero-knowledge proofs", "has": False}


def test_answers_are_reused_for_the_next_posting(pipe):
    first = _new_app(pipe, _kws(("quantum annealing", None), ("zero-knowledge proofs", None)), role="First")
    assert _questions(pipe, first) == ["quantum annealing", "zero-knowledge proofs"]
    pipe.submit_answers(first, {"missing": [ANNEALING, ZK_NO], "unverified": []})
    second = _new_app(pipe, _kws(("quantum annealing", None), ("zero-knowledge proofs", None), ("homomorphic encryption", None)), role="Second")
    assert _questions(pipe, second) == ["homomorphic encryption"]         # only the new one is asked
    g = load_json(pipe.app_path(second) / "gaps.json")
    assert "zero-knowledge proofs" in [r["keyword"] for r in g["declined"]]


def test_reworded_keywords_reuse_an_earlier_answer_only_through_a_checked_link(pipe):
    first = _new_app(pipe, _kws(("quantum annealing", None), ("zero-knowledge proofs", None)), role="First")
    pipe.submit_answers(first, {"missing": [ANNEALING, ZK_NO], "unverified": []})
    second = _new_app(pipe, _kws(("annealing-based optimisation", "quantum annealing"),      # same thing, said yes
                                 ("ZK proof systems", "zero-knowledge proofs"),              # same thing, said no
                                 ("lattice cryptography", "post-quantum magic"),             # points at nothing the user settled
                                 ("annealing hardware", None)), role="Second")               # no link: a real question
    assert _questions(pipe, second) == ["annealing hardware", "lattice cryptography"]
    g = load_json(pipe.app_path(second) / "gaps.json")
    assert [r["same_as"] for r in g["verified"] if r.get("same_as")] == ["quantum annealing"]
    assert [r["same_as"] for r in g["declined"]] == ["zero-knowledge proofs"]
    # the user overrules one link: it becomes an open question on this posting only
    assert pipe.ask_me(second, "annealing-based optimisation")
    assert "annealing-based optimisation" in _questions(pipe, second)
    assert load_json(pipe.app_path(second) / "meta.json")["not_same"] == ["annealing-based optimisation"]
    assert not pipe.ask_me(second, "REST APIs")                            # not a reused answer: nothing to overrule


def test_answering_one_posting_clears_the_same_question_on_the_others(pipe):
    a = _new_app(pipe, _kws(("quantum annealing", None)), role="A")
    b = _new_app(pipe, _kws(("quantum annealing", None)), role="B")       # analysed before A was answered
    c = _new_app(pipe, _kws(("quantum annealing", None), ("homomorphic encryption", None)), role="C")
    assert _questions(pipe, b) == ["quantum annealing"] and pipe.state(b)["waiting"] == "answers"
    started = len(pipe.runner.submitted)
    pipe.submit_answers(a, {"missing": [ANNEALING], "unverified": []})
    assert _questions(pipe, b) == [] and pipe.state(b)["waiting"] != "answers"      # B no longer asks
    assert _questions(pipe, c) == ["homomorphic encryption"]                         # C keeps only what is new
    assert pipe.runner.submitted[started:].count("tailor") == 2                      # A and B both went on (strong fits)
    facts = [f.text for f in ra.bank.load_bank().items["trailmap"].facts]
    assert sum("quantum annealing" in f for f in facts) == 1


def test_a_no_can_be_reopened_and_the_same_answer_twice_is_one_fact(pipe):
    aid = _new_app(pipe, _kws(("zero-knowledge proofs", None)), role="A")
    pipe.submit_answers(aid, {"missing": [ZK_NO], "unverified": []})
    assert ra.bank.load_bank().is_declined("zero-knowledge proofs") and _questions(pipe, aid) == []
    assert pipe.ask_me(aid, "zero-knowledge proofs")                        # "Ask me again"
    assert not ra.bank.load_bank().is_declined("zero-knowledge proofs") and _questions(pipe, aid) == ["zero-knowledge proofs"]
    yes = {"missing": [ZK_YES], "unverified": []}
    pipe.submit_answers(aid, yes)
    pipe.submit_answers(aid, yes)                                           # e.g. the form submitted from two tabs
    facts = [f.text for f in ra.bank.load_bank().items["trailmap"].facts]
    assert sum("zero-knowledge" in f for f in facts) == 1


def test_new_answers_never_restart_the_tailor_on_a_finished_resume(pipe):
    aid = _new_app(pipe, _kws(("zero-knowledge proofs", None)), role="A")
    pipe.submit_answers(aid, {"missing": [ZK_NO], "unverified": []})
    for j in pipe.runner.jobs.values():
        j.status = "done"
    dump_json({"ok": True, "score": 95.0, "passed": True}, pipe.app_path(aid) / "ats_report.json")     # a resume exists
    n = pipe.runner.submitted.count("tailor")
    assert pipe.ask_me(aid, "zero-knowledge proofs")
    pipe.submit_answers(aid, {"missing": [ZK_YES], "unverified": []})
    assert pipe.runner.submitted.count("tailor") == n                       # it waits for Re-tailor


def test_reused_answers_are_listed_with_a_way_to_overrule_them(pipe, monkeypatch):
    import web.app as A
    monkeypatch.setattr(A, "runner", pipe.runner)
    first = _new_app(pipe, _kws(("quantum annealing", None), ("zero-knowledge proofs", None)), role="First")
    pipe.submit_answers(first, {"missing": [ANNEALING, ZK_NO], "unverified": []})
    second = _new_app(pipe, _kws(("annealing-based optimisation", "quantum annealing"), ("ZK proof systems", "zero-knowledge proofs"),
                                 ("homomorphic encryption", None)) | {"req_id": None, "location": None}, role="Second")
    client, base = A.app.test_client(), f"http://127.0.0.1:{A.PORT}"
    html = client.get(f"/app/{second}", base_url=base).get_data(as_text=True)
    assert "2 keywords answered before, not asked again" in html and "Not the same, ask me" in html
    assert "Have you actually used homomorphic encryption?" in html and "Have you actually used ZK proof systems?" not in html
    bank_page = client.get("/bank", base_url=base).get_data(as_text=True)
    assert "You said no to" in bank_page and "zero-knowledge proofs" in bank_page
    r = client.post("/bank/edit", data={"_token": A.TOKEN, "action": "ask_again", "text": "zero-knowledge proofs"}, base_url=base)
    assert r.status_code == 302 and not ra.bank.load_bank().is_declined("zero-knowledge proofs")


# ---------------------------------------------------------------- skill gaps: the size of the project is the user's choice
def test_project_spec_size_reaches_the_skill(pipe, monkeypatch):
    import web.app as A
    monkeypatch.setattr(A, "runner", pipe.runner)
    client, base = A.app.test_client(), f"http://127.0.0.1:{A.PORT}"
    prompts = lambda: [j.prompt for j in pipe.runner.jobs.values() if j.stage == "gap_spec"]
    for level, want in (("easy", "level=easy"), ("complex", "level=complex"), ("", "level=medium"), ("enormous", "level=medium")):
        r = client.post("/gaps/spec", data={"_token": A.TOKEN, "keywords": "Terraform, load testing", "level": level}, base_url=base)
        assert r.status_code == 302 and prompts()[-1] == f"/gap-spec {want} Terraform, load testing"
    n = len(prompts())
    client.post("/gaps/spec", data={"_token": A.TOKEN, "keywords": "", "level": "easy"}, base_url=base)
    assert len(prompts()) == n                                        # nothing ticked: nothing started
    assert set(pipe.SPEC_LEVELS) == {"easy", "medium", "complex"}


def test_gap_list_reflects_the_bank_as_it_is_now(box):
    import ra.gaps
    app = box / "applications" / "Co" / "Role"
    app.mkdir(parents=True)
    backed = sorted(ra.bank.load_bank().items[JOB].tech)[0]                        # something the bank shows today
    dump_json({"keywords": [{"term": backed, "importance": "required", "bank_status": "unverified"},   # stale: confirmed since
                            {"term": "Elixir", "importance": "required", "bank_status": "missing"}]}, app / "ats_report.json")
    rows = {r["term"]: r for r in ra.gaps.radar()}
    assert backed not in rows and rows["Elixir"]["status"] == "missing" and rows["Elixir"]["required_in"] == 1
