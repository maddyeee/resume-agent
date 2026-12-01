"""Behavioral tests for the deterministic core. Run: .venv/bin/python -m pytest ra/tests -q

Everything here is about Alex Rivera, the made-up backend engineer in examples/alex (see conftest.py)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ra import check as ra_check
from ra.bank import load_bank
from ra.build import load_content
from ra.tests.conftest import EXAMPLES
from ra.textmatch import extract_numbers, vocab
from ra.truth import check as truth_check
from ra.util import dump_json, dump_yaml, load_yaml

ALEX = EXAMPLES / "alex"

JD = {
    "company": "TestCo", "title": "Backend Engineer", "title_core": "Backend Engineer",
    "keywords": [
        {"term": "Python", "importance": "required", "category": "language"},
        {"term": "REST APIs", "importance": "required", "category": "standard"},
        {"term": "gRPC", "importance": "required", "category": "standard"},
        {"term": "Celery", "importance": "preferred", "category": "tool"},
        {"term": "Java", "importance": "nice", "category": "language"},
    ],
    "responsibilities": ["build and maintain REST APIs", "improve API latency"],
    "education": {"degree_levels": ["Bachelor"], "fields": ["Computer Science"]},
}

THIN = "budget-cli"            # the bank has one fact for this project, so one bullet is all it can carry
NOTE = "lakeview-tutor"        # shown as one line under the degree, not as a job of its own
_NOTE_ITEM = """\
id: lakeview-tutor
kind: experience
title: Peer Tutor
org: Lakeview State University
location: Salem, OR
start: Sep 2021
end: May 2022
priority: 9
include_by_default: false
compact_line: "Peer Tutor, Databases (Sep 2021 to May 2022): ran weekly review sessions for 25 students."
facts:
  - text: "Ran weekly review sessions for 25 students in the Databases course."
    confidence: confirmed
    source: example
"""


def sample_app(box: Path, jd: dict | None = None) -> Path:
    """Alex's example resume as an application in the sandbox, analysed against a small posting (JD).

    Three things are added so the checks have every shape of entry to deal with: a third project with a single
    bank fact, a project title of the tailor's own (with an '&' for LaTeX to escape), and a line under Education."""
    d = box / "applications" / "TestCo" / "Backend"
    shutil.copytree(ALEX / "app", d, ignore=shutil.ignore_patterns("*.pdf", "*.tex", ".build"))
    dump_json(jd or JD, d / "jd_keywords.json")
    dump_json({"company": "SampleCo", "role": "Backend Engineer", "company_slug": "SampleCo", "role_slug": "Backend_Engineer",
               "link": "", "req_id": "", "created": "2026-01-05"}, d / "meta.json")
    (box / "bank" / "experience" / f"{NOTE}.yaml").write_text(_NOTE_ITEM, encoding="utf-8")
    c = load_yaml(d / "content.yaml")
    c["education_notes"] = [NOTE]
    c["projects"][0]["title"] = "TrailMap: Offline Maps & Route Search"
    c["projects"].append({"id": THIN, "bullets": list(load_bank().items[THIN].bullets)})
    dump_yaml(c, d / "content.yaml")
    return d


@pytest.fixture
def app(box):
    return sample_app(box)


def _edit(app: Path, fn):
    c = load_yaml(app / "content.yaml")
    fn(c)
    dump_yaml(c, app / "content.yaml")


# ---------------------------------------------------------------- text matching
def test_scan_masks_longer_terms_first():
    found = {c for c, _cat, _m in vocab().scan("Ran AWS Lambda jobs from GitHub Actions against Postgres")}
    assert "AWS Lambda" in found and "GitHub Actions" in found and "PostgreSQL" in found
    assert "Amazon Web Services" not in found and "GitHub" not in found


def test_numbers_ignore_identifiers_but_catch_claims():
    nums = extract_numbers(vocab().mask_terms("HTTP2 and IPv6 at 45nm; ISO 27001; 800+ tests, 5.2 hours, 10x, two runs"))
    assert nums == {"800", "5.2", "10", "2"}


# ---------------------------------------------------------------- truth gate
def test_sample_content_passes_truth(example):
    assert truth_check(load_content(example / "app"), load_bank()) == []


@pytest.mark.parametrize("bad, kind", [
    (" Cut cloud costs by 70%.", "number"),                      # invented metric
    (" Rewrote the hot path in Go.", "tech"),                    # Go is a personal project's, never used at this job
    (" Also ran Hadoop jobs.", "excluded"),                      # never-use term
])
def test_truth_gate_catches_fabrication(example, bad, kind):
    c = load_content(example / "app")
    c.experience[0].bullets[0] += bad
    kinds = {v.kind for v in truth_check(c, load_bank())}
    assert kind in kinds


def test_unverified_skill_blocked(example):
    bank = load_bank()
    term = next(t for it in bank.items.values() for t in it.tech_unverified
                if vocab().canon(t) not in bank.all_usable_tech())             # the example bank always has one
    c = load_content(example / "app")
    c.skills[0].items.append(term)
    assert any(v.kind == "skill" for v in truth_check(c, bank))


# ---------------------------------------------------------------- scorer
def test_check_scores_and_gates(app):
    rep = ra_check.run(app)
    assert rep["ok"] and rep["gates"] == {"one_page": True, "skills_integrity": True, "truth": True, "projects": True}
    assert 60 <= rep["score"] <= 100


# ---------------------------------------------------------------- projects: a few solid ones that add to Experience
def _bank_bullets(item_id: str, n: int) -> list[str]:
    """n lines that are the bank's own words for this item (its facts, then its ready-made bullets), so the
    truth gate stays out of these tests."""
    it = load_bank().items[item_id]
    lines = list(dict.fromkeys([*(f.text for f in it.usable_facts()), *it.bullets]))
    assert len(lines) >= n, f"{item_id} has only {len(lines)} lines in the bank"
    return lines[:n]


def test_a_fourth_project_fails_the_gate(app):
    _edit(app, lambda c: c["projects"].append({"id": "campus-rides", "bullets": _bank_bullets("campus-rides", 2)}))
    rep = ra_check.run(app)
    assert rep["gates"]["projects"] is False and rep["passed"] is False
    assert any(f.startswith("GATE projects: 4 projects, the limit is 3") for f in rep["fixes"])
    assert "projects=FAIL" in ra_check.summary(rep) and "projects 4/3" in ra_check.summary(rep)


def test_a_project_gets_two_bullets_when_the_bank_has_the_facts(app):
    rep = ra_check.run(app)                                       # as built: the unfinished project has one fact, one bullet
    thin = next(r for r in rep["projects"]["rows"] if r["id"] == THIN)
    assert thin["thin"] and thin["facts"] == 1 and rep["gates"]["projects"] is True
    assert any(f"{THIN}: the bank has 1 fact" in f for f in rep["fixes"])

    def one_bullet(c):
        c["projects"][0]["bullets"] = c["projects"][0]["bullets"][:1]
    _edit(app, one_bullet)
    rep = ra_check.run(app)
    assert rep["gates"]["projects"] is False
    assert any(f.startswith("GATE projects: trailmap has 1 bullet but") for f in rep["fixes"])


def test_four_bullets_on_one_project_fails_the_gate(app):
    _edit(app, lambda c: c["projects"][0].update(bullets=_bank_bullets("trailmap", 4)))
    rep = ra_check.run(app)
    assert rep["gates"]["projects"] is False
    assert any("trailmap has 4 bullets; keep 2 or 3" in f for f in rep["fixes"])


def test_project_rows_say_what_each_adds(app):
    rep = ra_check.run(app)
    rows = {r["id"]: r for r in rep["projects"]["rows"]}
    assert rows["trailmap"]["adds"] == ["gRPC"]                             # no Experience bullet in the sample shows it
    assert rows["feed-ranker"]["adds"] == []
    assert any(f.startswith("NOTE projects: feed-ranker adds no posting keyword") for f in rep["fixes"])
    bench = {b["id"]: b["would_add"] for b in rep["projects"]["bench"]}
    assert bench == {"campus-rides": ["Java"]}                              # the one bank project that would add something
    assert "## Projects (3 of at most 3)" in (app / "ats_report.md").read_text(encoding="utf-8")


def test_project_limits_come_from_config(app, monkeypatch):
    real = ra_check.config()
    monkeypatch.setattr(ra_check, "config", lambda: {**real, "projects": {"max": 4, "bullets_min": 1}})
    _edit(app, lambda c: c["projects"].append({"id": "campus-rides", "bullets": _bank_bullets("campus-rides", 1)}))
    rep = ra_check.run(app)
    assert rep["gates"]["projects"] is True and rep["projects"]["limits"] == {"max": 4, "bullets_min": 1, "bullets_max": 3}


def test_keyword_only_in_skills_loses_context(app):
    # Celery is in Skills; remove it from every bullet -> it should be flagged as Skills-only
    def strip_celery(c):
        for sec in ("experience", "projects"):
            for r in c[sec]:
                r["bullets"] = [b.replace("a nightly Celery job", "a nightly job") for b in r["bullets"]]
    assert "a nightly Celery job" in (app / "content.yaml").read_text(encoding="utf-8")
    _edit(app, strip_celery)
    rep = ra_check.run(app)
    celery = next(k for k in rep["keywords"] if k["term"] == "Celery")
    assert celery["sections"] == ["skills"]
    assert rep["gates"]["skills_integrity"] is False              # listed skill not shown in a bullet
    assert any("work it into an Experience bullet" in f for f in rep["fixes"])


def test_two_pages_fails_gate(app):
    # the example resume fills about two thirds of a page, so it takes this many repeats to spill over
    _edit(app, lambda c: c["experience"][0]["bullets"].extend(c["experience"][0]["bullets"] * 6))
    rep = ra_check.run(app)
    assert rep["gates"]["one_page"] is False and rep["passed"] is False


def test_stuffing_is_penalized(app):
    stuffed = ("Built REST APIs REST APIs REST APIs in Python Python Python using Python and gRPC gRPC gRPC "
               "for carrier integrations.")
    _edit(app, lambda c: c["experience"][0]["bullets"].__setitem__(0, stuffed))
    rep = ra_check.run(app)
    assert rep["penalty"]["points"] > 0
    assert rep["penalty"]["notes"]
