"""Fields that lean on licences, certifications and plainly worded skills (the made-up nurse, `jordan`).

The first real run of the app in such a field asked "have you used BSN?", printed licences as degrees, lost the
skills the person had listed, and treated duties as skills. These tests hold the fixes in place.
"""
from __future__ import annotations

import shutil

import pytest

import ra.bank
from ra import bankedit, check, gaps, onboard, tools
from ra.bank import item_path, load_bank
from ra.build import load_content
from ra.util import dump_json, dump_yaml, load_json, load_yaml

pytestmark = pytest.mark.person("jordan")
needs_latex = pytest.mark.skipif(tools.find("pdflatex") is None, reason="pdflatex not installed")
LISTED = ["IV therapy", "wound care", "patient education", "telemetry monitoring"]


def _app(box, example):
    d = box / "applications" / "Cedar_Valley" / "Registered_Nurse"
    shutil.copytree(example / "app", d)
    return d


def _list_skills(box, skills=LISTED):
    d = box / "bank" / "_import"
    d.mkdir(exist_ok=True)
    dump_json({"skills": [{"skill": s, "group": "Skills", "source": "resume.txt"} for s in skills]}, d / "unplaced_skills.json")
    ra.bank._load_cached.cache_clear()


# ------------------------------------------------------------------ degrees and certifications
def test_degrees_and_certifications_back_what_a_posting_asks_for():
    b = load_bank()
    assert [c.name for c in b.profile.certifications] == ["Registered Nurse (RN)", "BLS", "ACLS"]
    for term, aliases in (("BLS", []), ("ACLS", []), ("BSN", ["Bachelor of Science in Nursing"]), ("Bachelor of Science in Nursing (BSN)", []),
                          ("Registered Nurse (RN) license", ["RN license", "RN"]), ("Nursing", [])):
        assert b.is_credential(term, aliases), term
        assert b.status_of(term, aliases, "certification") == "verified", term
    assert b.backing("BLS", [], "certification") == ["your credentials"]
    assert not b.is_credential("PCCN") and b.status_of("PCCN", [], "certification") == "missing"
    assert not b.is_credential("PMP") and not b.is_credential("Epic")              # a tool is not a credential


def test_plain_wording_is_backed_by_a_fact_that_says_it_but_names_never_are():
    b = load_bank()
    assert b.where_worded("direct patient care") == ["saguaro-rn"]                 # "Care for 5 to 6 post-surgical patients"
    assert b.where_worded("document care") == ["saguaro-rn"]                       # "Document assessments ... and care plans"
    assert b.where_worded("wound care") == [] and b.where_worded("patient education") == []
    assert b.where_worded("Cerner charting") == [] and b.where_worded("IV therapy") == []     # a name or an abbreviation
    assert b.status_of("direct patient care", [], "domain") == "verified"
    assert b.status_of("direct patient care", [], "tool") == "missing"             # a tool must be named, never inferred


def test_the_gap_check_asks_only_real_questions(box, example):
    app = _app(box, example)
    _list_skills(box)
    g = gaps.gapcheck(app)
    assert [m["keyword"] for m in g["missing"]] == ["IV therapy", "wound care", "telemetry", "patient education", "PCCN", "charge nurse"]
    by = {v["keyword"]: v.get("by", "item") for v in g["verified"]}
    assert by["BLS"] == by["ACLS"] == by["BSN"] == by["Registered Nurse (RN) license"] == "credential"
    assert by["direct patient care"] == "wording" and by["Epic"] == "item"
    listed = {m["keyword"] for m in g["missing"] if m.get("listed")}
    assert listed == {"IV therapy", "wound care", "telemetry", "patient education"}       # on the resume, not placed yet
    fit = load_json(app / "fit.json")
    assert fit["failed_requirements"] == [] and "BLS" not in " ".join(fit["reasons"]) and fit["missing_required"] == ["IV therapy", "wound care"]


def test_answers_place_a_listed_skill_and_add_a_certification(box, example):
    app = _app(box, example)
    _list_skills(box)
    gaps.gapcheck(app)
    dump_json({"missing": [
        {"keyword": "IV therapy", "has": True, "item": "saguaro-rn", "how": "Start and maintain IV therapy for post-surgical patients"},
        {"keyword": "PCCN", "has": True, "certification": True},
        {"keyword": "charge nurse", "has": False}], "unverified": []}, app / "answers.json")
    gaps.apply_answers(app)
    b = load_bank()
    assert "IV therapy" in b.items["saguaro-rn"].tech and "PCCN" in [c.name for c in b.profile.certifications]
    assert b.is_declined("charge nurse") and "IV therapy" not in b.unplaced and "wound care" in b.unplaced
    g = load_json(app / "gaps.json")
    assert [m["keyword"] for m in g["missing"]] == ["wound care", "telemetry", "patient education"]
    assert "Holds 'PCCN'" in (box / "bank" / "log.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------ the page
@needs_latex
def test_the_page_has_a_certifications_section_and_credits_it(box, example):
    app = _app(box, example)
    rep = check.run(app)
    assert rep["ok"] and all(rep["gates"].values()), (rep["gates"], rep.get("truth_violations"))
    import pymupdf
    text = pymupdf.open(next(app.glob("*_Resume_*.pdf")))[0].get_text()
    assert "LICENSES & CERTIFICATIONS" in text and "American Heart Association" in text
    assert text.index("EDUCATION") < text.index("LICENSES & CERTIFICATIONS") < text.index("EXPERIENCE")     # the student order
    rows = {r["term"]: r for r in rep["keywords"]}
    assert rows["BLS"]["credential"] and "certifications" in rows["BLS"]["sections"] and rows["BLS"]["bank_status"] == "verified"
    assert rows["BSN"]["credential"] and "education" in rows["BSN"]["sections"]
    assert not any("appears only in" in f and ("'BLS'" in f or "'ACLS'" in f or "'BSN'" in f) for f in rep["fixes"])   # their own section is the right place
    assert rep["categories"]["keyword_context"]["points"] == 15
    c = load_yaml(app / "content.yaml")                     # a licence named only in the summary is still in the right place
    c["summary"] = c["summary"].replace("holding BLS and ACLS", "holding an active Registered Nurse (RN) license, BLS and ACLS")
    dump_yaml(c, app / "content.yaml")
    rep = check.run(app)
    assert not any("Registered Nurse (RN) license" in f and "Experience bullet" in f for f in rep["fixes"])
    assert rep["categories"]["parseability"]["points"] == 10
    tex = next(app.glob("*_Resume_*.tex")).read_text(encoding="utf-8")
    assert "%% ra:certs" in tex and r"\textbf{BLS}" in tex


@needs_latex
def test_a_person_without_certifications_gets_no_empty_section(box, example):
    y = load_yaml(box / "bank" / "profile.yaml")
    y["certifications"] = []
    dump_yaml(y, box / "bank" / "profile.yaml")
    ra.bank._load_cached.cache_clear()
    app = _app(box, example)
    c = load_yaml(app / "content.yaml")
    c["summary"] = c["summary"].replace(", holding BLS and ACLS", "")
    dump_yaml(c, app / "content.yaml")
    rep = check.run(app)
    assert rep["ok"] and "CERTIFICATIONS" not in next(app.glob("*_Resume_*.tex")).read_text(encoding="utf-8")
    assert rep["categories"]["parseability"]["points"] == 10


@needs_latex
def test_unused_facts_are_listed_and_a_small_bank_is_named_as_such(box, example):
    app = _app(box, example)
    rep = check.run(app)
    assert rep["unused"] == [] and rep["layout"]["fill"] < 0.92
    assert any("every usable fact" in f and "The bank is small" in f for f in rep["fixes"])
    lost = rep["ceiling"]["short_page"]                     # a page that cannot be filled lowers what is honestly reachable
    assert lost == 4.0 and rep["score"] <= rep["ceiling"]["max_attainable"] <= 100 - lost
    c = load_yaml(app / "content.yaml")
    c["experience"][0]["bullets"] = c["experience"][0]["bullets"][:2]
    c["skills"] = [g for g in c["skills"] if g["label"] != "Unit work"]
    dump_yaml(c, app / "content.yaml")
    rep = check.run(app)
    facts = [u["fact"] for u in rep["unused"]]
    assert any(f.startswith("Led a bedside shift report pilot") for f in facts) and any("Precepted 6" in f for f in facts)
    assert any("usable bank fact(s) are not on it" in f for f in rep["fixes"])
    assert "unused facts (in the bank, on no bullet): saguaro-rn:" in check.summary(rep)


@needs_latex
def test_a_posting_keyword_the_bank_does_not_back_cannot_be_on_the_page(box, example):
    app = _app(box, example)
    c = load_yaml(app / "content.yaml")
    c["experience"][0]["bullets"][1] = "Provide wound care and monitor patients on telemetry while documenting in Epic"
    dump_yaml(c, app / "content.yaml")
    rep = check.run(app)
    assert rep["gates"]["truth"] is False
    refused = {v["term"]: v["detail"] for v in rep["truth_violations"]}
    assert set(refused) == {"wound care", "telemetry"}
    assert "asked for by the posting" in refused["wound care"]            # a method the posting names: the gate on names
    assert "your bank does not back it" in refused["telemetry"]            # an ordinary word: caught on the finished page
    _list_skills(box)                                     # listed on the resume but tied to no job: still refused, and said once
    rep = check.run(app)
    assert sorted(v["term"] for v in rep["truth_violations"]) == ["telemetry", "wound care"]
    bankedit.add_tech("saguaro-rn", "wound care")         # the person says where: now it is theirs to use
    bankedit.add_tech("saguaro-rn", "telemetry")
    rep = check.run(app)
    assert rep["gates"]["truth"] is True and load_content(app).experience[0].bullets[1].startswith("Provide wound care")


# ------------------------------------------------------------------ the screens
def _client(pipe, monkeypatch):
    import web.app as A
    monkeypatch.setattr(A, "runner", pipe.runner)
    client, base = A.app.test_client(), f"http://127.0.0.1:{A.PORT}"
    return A, (lambda url: client.get(url, base_url=base)), (lambda url, **d: client.post(url, data={"_token": A.TOKEN, **d}, base_url=base))


def test_listed_skills_are_placed_on_one_screen_and_the_dashboard_reminds(pipe, box, monkeypatch):
    A, get, post = _client(pipe, monkeypatch)
    _list_skills(box)
    home = get("/").get_data(as_text=True)
    assert "4 skills not tied to a job yet" in home and "Place them" in home
    page = get("/setup").get_data(as_text=True)
    assert "Where did you use these?" in page and 'name="skill3"' in page and "Save where I used them" in page
    post("/setup/review", action="place_all", skill0="IV therapy", item0="saguaro-rn", skill1="wound care", item1="saguaro-rn",
         skill2="patient education", item2="-", skill3="telemetry monitoring", item3="")
    b = load_bank()
    assert {"IV therapy", "wound care"} <= set(b.items["saguaro-rn"].tech) and "patient education" not in b.items["saguaro-rn"].tech
    assert b.unplaced == ["telemetry monitoring"]                                    # left undecided: still waiting, still off the page
    assert "1 skill not tied to a job yet" in get("/").get_data(as_text=True)
    post("/setup/review", action="place_all", skill0="telemetry monitoring", item0="-")
    assert "not tied to a job yet" not in get("/").get_data(as_text=True)


def test_questions_are_worded_for_what_is_asked(pipe, box, example, monkeypatch):
    A, get, post = _client(pipe, monkeypatch)
    _list_skills(box, ["wound care"])
    aid = pipe.start_new("Cedar Valley", "Registered Nurse", "", (example / "app" / "jd.md").read_text(encoding="utf-8"), "")
    job = pipe.runner.jobs[next(iter(reversed(pipe.runner.jobs)))]          # play the part of a finished /analyze run
    dump_json(load_json(example / "app" / "jd_keywords.json"), pipe.app_path(aid) / "jd_keywords.json")
    job.status = "done"
    pipe._after_analyze(job)
    page = get(f"/app/{aid}").get_data(as_text=True)
    assert "Your resume lists wound care. Where did you use it?" in page and "on your resume" in page
    assert "Do you hold PCCN?" in page and "Does your experience include IV therapy?" in page
    assert "Have you actually used" not in page and "BLS" not in page.split("Before tailoring")[1].split("Save answers")[0]
    g = load_json(pipe.app_path(aid) / "gaps.json")
    form = {f"m{i}_has": "no" for i in range(len(g["missing"]))}
    i = next(i for i, m in enumerate(g["missing"]) if m["keyword"] == "PCCN")
    post(f"/app/{aid}/answers", **(form | {f"m{i}_has": "yes"}))                     # a certification needs no "where"
    assert "PCCN" in [c.name for c in load_bank().profile.certifications]


def test_certifications_are_edited_on_the_bank_page_and_checked_at_import(pipe, box, monkeypatch):
    A, get, post = _client(pipe, monkeypatch)
    post("/bank/edit", action="add_cert", name="Certified Wound Care Nurse", issuer="WOCNCB", date="2024")
    post("/bank/edit", action="remove_cert", name="ACLS")
    names = [c.name for c in load_bank().profile.certifications]
    assert names == ["Registered Nurse (RN)", "BLS", "Certified Wound Care Nurse"]
    assert "Licences and certifications" in get("/bank").get_data(as_text=True)
    d = box / "bank" / "_import"                                                     # an import may not add a certification
    d.mkdir(exist_ok=True)
    b = load_bank()
    lines = [b.profile.name, "Registered Nurse (RN), BLS"] + [x for it in b.items.values() for x in (*it.tech, *(f.text for f in it.facts), *it.bullets)]
    (d / "resume.txt").write_text("\n".join(lines), encoding="utf-8")
    rep = onboard.import_check()
    assert [(h["kind"], h["text"]) for h in rep["held"]] == [("certification", "Certified Wound Care Nurse")]
    onboard.import_check(enforce=True)
    assert [c.name for c in load_bank().profile.certifications] == ["Registered Nurse (RN)", "BLS"]
    assert "certifications:" in onboard.SCHEMA
