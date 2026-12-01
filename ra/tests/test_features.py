"""Tests for the fit gate, batch, browser editing, bank edits, follow-ups, contact memory and insights.
Everything runs in a sandbox built from the made-up person in examples/alex and an empty applications/ folder;
no Claude runs are started. (Tests that start a stand-in `claude` program live in test_runner.py.)"""
from __future__ import annotations

import shutil

import pytest

import ra.bank
import ra.gaps
import ra.newapp
from ra import bankedit, contacts, insights, tracker
from ra.tests.conftest import EXAMPLES
from ra.util import dump_json, load_json

CONTENT = EXAMPLES / "alex" / "app" / "content.yaml"           # a resume of Alex's that passes every gate
JOB = "northwind-backend"                                      # Alex's current job in the bank
JD_WORDS = "Backend engineer role building REST APIs in Python for a shipment tracking platform. " * 8


def _kw(term, importance="required", category="language"):
    return {"term": term, "importance": importance, "category": category}


def _jd(*keywords):
    return {"company": "TestCo", "title": "Backend Engineer", "title_core": "Backend Engineer",
            "keywords": list(keywords), "responsibilities": ["build REST APIs"],
            "education": {"degree_levels": ["Bachelor"], "fields": ["Computer Science"]}}


STRONG = _jd(_kw("Python"), _kw("REST APIs", category="standard"), _kw("Docker", "preferred", "tool"))
# Hadoop and blockchain are on Alex's never-use list: they lower the ceiling without raising a question.
BORDERLINE = _jd(_kw("Python"), _kw("REST APIs", category="standard"), _kw("Hadoop", "preferred", "tool"),
                 _kw("blockchain", "preferred", "tool"))
WEAK = _jd(_kw("Python"), _kw("Elixir"), _kw("Erlang"), _kw("Haskell"))


def _new_app(P, jd, company="TestCo", role="Backend Engineer", link=""):
    """Create an application and play the part of a finished /analyze run."""
    aid = P.start_new(company, role, link, JD_WORDS, "")
    job = P.runner.jobs[next(iter(reversed(P.runner.jobs)))]
    dump_json(jd, P.app_path(aid) / "jd_keywords.json")
    job.status = "done"
    P._after_analyze(job)
    return aid


# ---------------------------------------------------------------- fit check
@pytest.mark.parametrize("jd, verdict", [(STRONG, "strong"), (BORDERLINE, "borderline"), (WEAK, "weak")])
def test_fit_verdict(box, jd, verdict):
    app = ra.newapp.new("TestCo", "Backend", "", JD_WORDS)
    dump_json(jd, app / "jd_keywords.json")
    ra.gaps.gapcheck(app)                       # same path the app uses: sweep + JD frequency, then the fit check
    f = load_json(app / "fit.json")
    assert f["verdict"] == verdict
    assert (f["ceiling"] >= 95) == (verdict == "strong")


def test_strong_fit_tailors_without_asking(pipe):
    aid = _new_app(pipe, STRONG)
    assert pipe.runner.submitted == ["analyze", "tailor", "recruiters"]
    assert load_json(pipe.app_path(aid) / "meta.json")["decided_by"] == "fit check"


def test_borderline_fit_waits_and_skip_spends_nothing(pipe):
    aid = _new_app(pipe, BORDERLINE)
    assert pipe.runner.submitted == ["analyze"]                       # no tailor, no contact search yet
    assert [n["kind"] for n in pipe.needs_you()] == ["decision"]
    pipe.decide(aid, "skip")
    assert pipe.runner.submitted == ["analyze"]
    assert tracker.get(pipe.app_path(aid))["status"] == "skipped"
    assert pipe.needs_you() == []


def test_questions_come_before_the_decision(pipe):
    aid = _new_app(pipe, WEAK)
    assert pipe.state(aid)["waiting"] == "answers"
    g = load_json(pipe.app_path(aid) / "gaps.json")
    assert sorted(m["keyword"] for m in g["missing"]) == ["Elixir", "Erlang", "Haskell"]
    pipe.submit_answers(aid, {"missing": [{"keyword": m["keyword"], "has": False} for m in g["missing"]], "unverified": []})
    st = pipe.state(aid)
    assert st["waiting"] == "decision" and st["fit"]["verdict"] == "weak"
    assert "tailor" not in pipe.runner.submitted
    pipe.decide(aid, "go")
    assert pipe.runner.submitted[-2:] == ["tailor", "recruiters"]


def test_yes_answer_backs_the_keyword_and_raises_the_ceiling(pipe):
    aid = _new_app(pipe, WEAK)
    before = load_json(pipe.app_path(aid) / "fit.json")["ceiling"]
    answers = [{"keyword": "Elixir", "has": True, "item": "trailmap", "how": "Wrote the tile cache warmer in Elixir"},
               {"keyword": "Erlang", "has": False}, {"keyword": "Haskell", "has": False}]
    pipe.submit_answers(aid, {"missing": answers, "unverified": []})
    assert load_json(pipe.app_path(aid) / "fit.json")["ceiling"] > before
    assert "Elixir" in ra.bank.load_bank().usable_tech("trailmap")


# ---------------------------------------------------------------- batch
def test_batch_split_reads_links_and_skips_duplicates(pipe):
    text = f"https://example.com/a\n{JD_WORDS}\n---\n{JD_WORDS}\n=====\nhttps://example.com/c\ntoo short"
    blocks = pipe.split_batch(text)
    assert [b[0] for b in blocks] == ["https://example.com/a", "", "https://example.com/c"]
    started, notes = pipe.start_batch(blocks)
    assert len(started) == 2 and len(notes) == 1 and "too short" in notes[0]
    again, notes = pipe.start_batch(blocks[:1])
    assert again == [] and "already have it" in notes[0]


# ---------------------------------------------------------------- editing in the browser
def _with_resume(P, aid):
    for j in P.runner.jobs.values():            # the tailor run has finished; editing is locked while it runs
        j.status = "done"
    shutil.copy2(CONTENT, P.app_path(aid) / "content.yaml")
    return P.content_for_edit(aid)


def _payload(content):
    return {"summary": content["summary"], "experience": content["experience"], "projects": content["projects"],
            "skills": [{"label": g["label"], "items": ", ".join(g["items"])} for g in content["skills"]]}


def test_edit_rescores_without_counting_as_a_tailor_round(pipe):
    aid = _new_app(pipe, STRONG)
    payload = _payload(_with_resume(pipe, aid))
    res = pipe.save_content(aid, payload)
    assert res["ok"] and res["report"]["gates"]["truth"] is True
    assert load_json(pipe.app_path(aid) / ".build" / "history.json", []) == []
    assert (pipe.app_path(aid) / "content.tailored.yaml").exists()


def test_edit_with_an_invented_number_fails_the_truth_check_and_can_be_reverted(pipe):
    aid = _new_app(pipe, STRONG)
    payload = _payload(_with_resume(pipe, aid))
    pipe.save_content(aid, payload)
    payload["experience"][0]["bullets"][0] += " Cut errors by 73%."
    rep = pipe.save_content(aid, payload)["report"]
    assert rep["gates"]["truth"] is False and rep["passed"] is False
    assert any("73" in v["detail"] and v["where"] == f"experience[{JOB}].bullets[0]" for v in rep["truth_violations"])
    assert pipe.revert_content(aid)
    assert "73%" not in (pipe.app_path(aid) / "content.yaml").read_text(encoding="utf-8")


def test_edit_is_locked_while_the_tailor_runs(pipe):
    aid = _new_app(pipe, STRONG)                # strong fit: a tailor run is now active
    res = pipe.save_content(aid, {"summary": "x"})
    assert not res["ok"] and "tailor is running" in res["error"]


def test_edit_rejects_an_entry_with_no_bullets(pipe):
    aid = _new_app(pipe, STRONG)
    payload = _payload(_with_resume(pipe, aid))
    payload["projects"][0]["bullets"] = ["  "]
    res = pipe.save_content(aid, payload)
    assert not res["ok"] and "at least one bullet" in res["error"]


# ---------------------------------------------------------------- bank edits
def test_bank_confirm_reject_and_add(box):
    # The job gets three things the person has not confirmed yet, each with a note of its own in the file.
    path = box / "bank" / "experience" / f"{JOB}.yaml"
    text = path.read_text(encoding="utf-8")
    assert "tech_unverified: [Kafka]" in text and "priority: 1\n" in text
    path.write_text(text.replace("priority: 1\n", "priority: 1          # the current job\n")
                        .replace("tech_unverified: [Kafka]",
                                 "tech_unverified:\n"
                                 "  - Kafka          # named in one design review\n"
                                 "  - RabbitMQ       # may have been a teammate's part\n"
                                 "  - Memcached      # tried for a week"), encoding="utf-8")
    *_, no, yes = ra.bank.load_bank().items[JOB].tech_unverified
    kept = [ln.split("#", 1)[1].strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if "#" in ln and yes not in ln and no not in ln]
    assert len(kept) == 2
    assert yes not in ra.bank.load_bank().usable_tech(JOB)
    bankedit.confirm(JOB, "tech", yes)
    assert yes in ra.bank.load_bank().usable_tech(JOB)
    bankedit.reject(JOB, "tech", no)
    b = ra.bank.load_bank()
    assert no not in b.items[JOB].tech_unverified and b.is_declined(no)
    bankedit.add_fact("trailmap", "Found 5 distinct causes behind the slow tile reads.")
    assert any("5 distinct" in f.text and f.confidence == "confirmed" for f in ra.bank.load_bank().items["trailmap"].facts)
    assert all(c in path.read_text(encoding="utf-8") for c in kept)   # comments on other lines survive edits
    assert f"Confirmed tech on {JOB}" in (box / "bank" / "log.md").read_text(encoding="utf-8")


def test_bank_refuses_excluded_terms_and_bad_links(box):
    with pytest.raises(bankedit.BankEditError):
        bankedit.add_tech(JOB, "Hadoop")
    with pytest.raises(bankedit.BankEditError):
        bankedit.add_fact(JOB, "Ran Hadoop jobs to reconcile the nightly shipment records.")
    with pytest.raises(bankedit.BankEditError):
        bankedit.set_links("twitter.com/someone", "")
    bankedit.set_links("https://www.linkedin.com/in/example/", "github.com/example")
    assert ra.bank.load_bank().profile.linkedin == "linkedin.com/in/example"


# ---------------------------------------------------------------- tracker, follow-ups, contact memory, insights
def test_followups_stop_after_the_limit(box):
    app = ra.newapp.new("TestCo", "Backend", "", JD_WORDS)
    tracker.set_status(app, "applied", date="2026-01-05")
    assert tracker.followup_due(tracker.get(app)) == "2026-01-12"   # 5 business days later
    tracker.followed_up(app, "2026-01-12")
    assert tracker.followup_due(tracker.get(app)) == "2026-01-19"
    tracker.followed_up(app, "2026-01-19")
    assert tracker.followup_due(tracker.get(app)) is None           # max_followups reached


def test_contact_memory_is_shared_across_roles_at_a_company(box):
    a = ra.newapp.new("TestCo", "Backend Engineer", "", JD_WORDS)
    b = ra.newapp.new("TestCo", "Platform Engineer", "", JD_WORDS)
    person = {"name": "Sample Recruiter", "title": "Recruiter", "linkedin_url": "https://www.linkedin.com/in/sample",
              "category": "recruiter", "why": "x", "confidence": "high", "email_guess": "", "source_url": "https://example.com/s"}
    dump_json({"company": "TestCo", "contacts": [person]}, a / "recruiters.json")
    from ra.outreach import recruiters
    recruiters(a)
    tracker.contacted(a, "Sample Recruiter", date="2026-02-02")
    known = contacts.known(b)
    assert [c["name"] for c in known] == ["Sample Recruiter"] and known[0]["messaged"][0]["role"] == "Backend Engineer"
    assert "sample recruiter" in contacts.messaged(b, include_self=False)
    assert "messaged 2026-02-02" in contacts.summary(b)


def test_insights_count_responses(box):
    for i, (status, score) in enumerate([("applied", 96.0), ("replied", 97.0), ("rejected", 85.0), ("skipped", None)]):
        app = ra.newapp.new(f"Co{i}", "Backend", "", JD_WORDS)
        tracker.set_fields(app, score=score)
        if status == "replied":
            tracker.set_status(app, "applied")
        tracker.set_status(app, status)
    d = insights.compute()
    funnel = {f["label"]: f["n"] for f in d["funnel"]}
    assert funnel["Applied"] == 3 and funnel["Got a response"] == 1 and funnel["Skipped after the fit check"] == 1
    bands = {r["label"]: (r["n"], r["positive"]) for r in d["groups"][0]["rows"]}
    assert bands == {"95 and up": (2, 1), "under 90": (1, 0)}
    assert d["enough"] is False


# ---------------------------------------------------------------- keywords in context
def test_compare_marks_hits_and_misses(pipe):
    from web import compare
    aid = _new_app(pipe, _jd(_kw("Python"), _kw("Elixir")))
    app = pipe.app_path(aid)
    (app / "jd.md").write_text("# x\n\n## Job description\n\nWe use Python and Elixir daily.\n", encoding="utf-8")
    shutil.copy2(CONTENT, app / "content.yaml")
    c = compare.build(app)
    chips = {x["term"]: x for x in c["chips"]}
    assert chips["Python"]["hit"] and chips["Python"]["on_resume"] > 0 and not chips["Elixir"]["hit"]
    posting = str(c["posting"][0])
    assert 'class="hit req">Python</mark>' in posting and 'class="miss req">Elixir</mark>' in posting
