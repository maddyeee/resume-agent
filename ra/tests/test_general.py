"""What makes the app work for anyone: the layout setting, a person's own settings file, optional field
vocabulary, the many ways people write a degree or a contact type, file names made from the person's name,
`ra bank` for two unrelated people, the bank's change log, and a resume in a second field."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

import ra.util
from ra import bankedit, build, check, layout, score, texparse, tools, truth
from ra.__main__ import main as ra_main
from ra.bank import has_bank, item_path, load_bank
from ra.outreach import Contact, recruiters
from ra.schemas import Content, Education, EducationReq, JDKeywords, Keyword, Profile
from ra.textmatch import vocab
from ra.util import config, dump_json, dump_yaml, load_json, load_yaml, save_local_config, today
from test_features import JOB, STRONG, _new_app, _payload, _with_resume

needs_latex = pytest.mark.skipif(tools.find("pdflatex") is None, reason="pdflatex not installed")
STUDENT = ["SUMMARY", "EDUCATION", "EXPERIENCE", "PROJECTS", "SKILLS"]
EXPERIENCED = ["SUMMARY", "EXPERIENCE", "PROJECTS", "EDUCATION", "SKILLS"]


def _example_app(box: Path, example: Path) -> Path:
    """The person's example application (posting, keywords, resume fields), copied into the sandbox."""
    d = box / "applications" / "ExampleCo" / "Example_Role"
    shutil.copytree(example / "app", d, ignore=shutil.ignore_patterns("*.pdf", "*.tex", ".build"))
    return d


def _settings(changes: dict) -> None:
    """Save to the person's own settings. Settings are re-read when the file's time changes, so the short pause keeps
    two saves in one test apart on file systems that stamp files coarsely."""
    time.sleep(0.01)
    save_local_config(changes)


def _tex(app: Path) -> Path:
    return app / (build.resume_basename(app, load_bank()) + ".tex")


def _on_page(app: Path) -> tuple[list[str], dict[str, str], str]:
    """(headings in page order, text of each section, all text) as the scorer reads them from the PDF."""
    raw, sections, headings, _pages = score.pdf_text(_tex(app).with_suffix(".pdf"))
    return headings, sections, raw


# ---------------------------------------------------------------- layout: the order and names of the sections
def test_section_order_comes_from_the_layout_setting(box):
    assert layout.order() == ["summary", "education", "certifications", "experience", "projects", "skills"]   # as shipped: student
    assert layout.headings(has_certifications=True)[1:3] == ["EDUCATION", "LICENSES & CERTIFICATIONS"]         # only when the person has any
    assert layout.headings() == STUDENT and layout.headings(has_projects=False) == [h for h in STUDENT if h != "PROJECTS"]
    _settings({"resume": {"layout": "experienced"}})
    assert layout.order() == ["summary", "experience", "projects", "education", "certifications", "skills"] and layout.headings() == EXPERIENCED
    _settings({"resume": {"layout": "no-such-preset"}})
    assert layout.headings() == STUDENT                                                          # unknown name: the default
    # an explicit list wins over the preset; unknown and repeated names are dropped, and every section keeps a place
    _settings({"resume": {"sections": ["summary", "skills", "hobbies", "skills", "experience"]}})
    assert layout.order() == ["summary", "skills", "experience", "education", "certifications", "projects"]
    assert [s["key"] for s in layout.sections(has_projects=False)] == ["summary", "skills", "experience", "education"]


@needs_latex
def test_experienced_layout_is_typeset_scored_and_read_back_with_experience_first(box, example):
    app = _example_app(box, example)
    student = check.run(app, record=False)
    assert _on_page(app)[0] == STUDENT

    _settings({"resume": {"layout": "experienced"}})
    rep = check.run(app, record=False)                                  # same fields, typeset again in the new order
    src = _tex(app).read_text(encoding="utf-8")
    assert src.index(r"\ressection{EXPERIENCE}") < src.index(r"\ressection{PROJECTS}") < src.index(r"\ressection{EDUCATION}")
    headings, sections, raw = _on_page(app)
    assert headings == EXPERIENCED and raw.index("EXPERIENCE") < raw.index("EDUCATION")
    assert "Northwind Logistics" in sections["experience"] and "Lakeview State University" not in sections["experience"]
    assert "Lakeview State University" in sections["education"] and "TrailMap" in sections["projects"]
    assert rep["categories"]["parseability"] == student["categories"]["parseability"] == {"max": 10, "points": 10.0}
    assert not any("Section headings" in f for f in rep["fixes"])
    assert rep["gates"] == student["gates"] and all(rep["gates"].values())
    words = lambda r: {k: v for k, v in r["categories"].items() if k != "length_format"}
    assert words(rep) == words(student)                                 # only the order changed, not what is credited

    # a hand-edited .tex in this order still reads back, each block under the right section
    fields = build.load_content(app)
    assert Content.model_validate(texparse.parse(src, load_bank())) == fields
    first = fields.experience[0].bullets[0]
    time.sleep(0.01)
    _tex(app).write_text(src.replace(f"\\item {build.tex(first)}", f"\\item {build.tex(first)} Reviewed with the team.")
                            .replace(r"\vspace{-8pt}", r"\vspace{-9pt}"), encoding="utf-8")
    rep = check.run(app, record=False)
    assert rep["ok"] and rep["build"]["manual"] is True and rep["gates"]["truth"] is True
    after = build.load_content(app)
    assert after.experience[0].bullets[0] == first + " Reviewed with the team."
    assert [e.id for e in after.experience] == [e.id for e in fields.experience]
    assert [e.id for e in after.projects] == [e.id for e in fields.projects] and after.coursework == fields.coursework
    assert _on_page(app)[0] == EXPERIENCED


@needs_latex
def test_a_renamed_heading_is_typeset_and_still_understood(box, example):
    _settings({"resume": {"headings": {"experience": "Work History", "skills": "Tools & Languages"}}})
    assert layout.heading("experience") == "WORK HISTORY" and layout.heading("projects") == "PROJECTS"
    assert layout.key_of("Work History") == "experience" and layout.key_of("TOOLS & LANGUAGES") == "skills"
    assert layout.key_of("Experience") == "experience" and layout.key_of("Awards") is None       # the usual name still works
    app = _example_app(box, example)
    rep = check.run(app, record=False)
    src = _tex(app).read_text(encoding="utf-8")
    assert r"\ressection{WORK HISTORY}" in src and r"\ressection{TOOLS \& LANGUAGES}" in src
    assert r"\ressection{EXPERIENCE}" not in src and r"\ressection{SKILLS}" not in src
    headings, sections, _raw = _on_page(app)
    assert headings == ["SUMMARY", "EDUCATION", "WORK HISTORY", "PROJECTS", "TOOLS & LANGUAGES"]
    assert "Northwind Logistics" in sections["experience"] and "Kubernetes" in sections["skills"]
    assert all(rep["gates"].values()) and rep["categories"]["parseability"]["points"] == 10
    python = next(k for k in rep["keywords"] if k["term"] == "Python")
    assert "experience" in python["sections"]                           # found under the renamed heading, credited as Experience
    assert Content.model_validate(texparse.parse(src, load_bank())) == build.load_content(app)


# ---------------------------------------------------------------- settings: config.local.yaml over config.yaml
def test_a_persons_own_settings_are_laid_over_the_shipped_ones(box):
    shipped_text = ra.util.CONFIG_PATH.read_text(encoding="utf-8")
    shipped = load_yaml(ra.util.CONFIG_PATH)
    local = ra.util.LOCAL_CONFIG_PATH
    assert local == box / "config.local.yaml" and not local.exists()
    assert config()["target_score"] == shipped["target_score"] and config()["fit"] == dict(shipped["fit"])

    lower, mode = shipped["target_score"] - 5, "never" if shipped["fit"]["auto_tailor"] != "never" else "always"
    _settings({"target_score": lower, "fit": {"auto_tailor": mode}})
    cfg = config()
    assert cfg["target_score"] == lower and cfg["fit"]["auto_tailor"] == mode
    assert cfg["fit"]["strong_ceiling"] == shipped["fit"]["strong_ceiling"]      # the rest of the group is kept
    assert cfg["models"] == dict(shipped["models"]) and cfg["server"]["port"] == shipped["server"]["port"]

    _settings({"fit": {"weak_ceiling": 80}, "vocab": {"packs": ["hardware"]}})   # a later save adds to the earlier one
    cfg = config()
    assert (cfg["target_score"], cfg["fit"]["auto_tailor"], cfg["fit"]["weak_ceiling"]) == (lower, mode, 80)
    assert cfg["vocab"]["packs"] == ["hardware"] and shipped["fit"]["weak_ceiling"] != 80
    assert load_yaml(local) == {"target_score": lower, "fit": {"auto_tailor": mode, "weak_ceiling": 80}, "vocab": {"packs": ["hardware"]}}
    assert ra.util.CONFIG_PATH.read_text(encoding="utf-8") == shipped_text      # config.yaml itself is never written

    time.sleep(0.01)
    local.write_text(f"target_score: {lower - 5}\n", encoding="utf-8")          # edited by hand: seen without a restart
    assert config()["target_score"] == lower - 5 and config()["fit"] == dict(shipped["fit"])
    local.unlink()
    assert config()["target_score"] == shipped["target_score"]


@needs_latex
def test_the_check_takes_its_target_and_limits_from_the_persons_settings(box, example):
    shipped = load_yaml(ra.util.CONFIG_PATH)
    app = _example_app(box, example)
    first = check.run(app)                                              # round 1, on the shipped settings
    assert (first["target"], first["max_rounds"]) == (shipped["target_score"], shipped["max_iterations"])
    assert all(first["gates"].values()) and first["passed"] is (first["score"] >= shipped["target_score"])
    easier = int(first["score"]) - 3
    _settings({"target_score": easier, "max_iterations": 2, "projects": {"max": 1}})
    second = check.run(app)                                             # round 2: two projects are now one too many
    assert (second["score"], second["target"], second["max_rounds"]) == (first["score"], easier, 2)
    assert second["gates"]["projects"] is False and not second["passed"] and second["projects"]["limits"]["max"] == 1
    assert "LIMIT: that was round 2 of 2" in check.summary(second)
    _settings({"projects": {"max": 3}})
    third = check.run(app, record=False)
    assert all(third["gates"].values()) and third["passed"] is True     # the same resume, judged against this person's target


# ---------------------------------------------------------------- vocabulary: a field's pack is optional
def _refusal(example: Path, line: str, term: str) -> str:
    """How the check refuses `term` when `line` is a bullet of Alex's current job."""
    content = build.load_content(example / "app")
    content.experience[0].bullets[0] = line
    kinds = {v.kind for v in truth.check(content, load_bank()) if v.term == term}
    assert len(kinds) == 1, kinds
    return kinds.pop()


def test_the_hardware_pack_is_off_until_it_is_switched_on(box, example):
    assert not (config().get("vocab") or {}).get("packs")
    line = "Built a UVM testbench for the shipment-tracking platform."
    v = vocab()
    assert "uvm" not in v.canonical_of and v.scan("Wrote SystemVerilog Assertions for a UVM testbench") == []
    assert v.canon("K8s") == "Kubernetes"
    assert _refusal(example, line, "UVM") == "unbacked"                 # refused all the same: a name the bank doesn't have

    _settings({"vocab": {"packs": ["hardware"]}})
    v = vocab()
    assert v.canon("Universal Verification Methodology") == "UVM" and v.category_of["UVM"] == "method"
    found = {canon for canon, _cat, _m in v.scan("Wrote SystemVerilog Assertions for a UVM testbench")}
    assert {"SVA", "UVM"} <= found and "SystemVerilog" not in found     # the longer name wins over the one inside it
    assert v.canon("K8s") == "Kubernetes"                               # the shared names stay
    assert _refusal(example, line, "UVM") == "tech"                     # now a known name that this job doesn't back

    _settings({"vocab": {"packs": []}})
    assert "uvm" not in vocab().canonical_of


def test_a_pack_that_does_not_exist_is_ignored(box):
    _settings({"vocab": {"packs": ["no-such-field"]}})
    assert vocab().canon("K8s") == "Kubernetes" and "uvm" not in vocab().canonical_of


# ---------------------------------------------------------------- one stored name for a degree level, a keyword category
@pytest.mark.parametrize("written, level", [
    ("BS", "Bachelor"), ("B.S.", "Bachelor"), ("BA", "Bachelor"), ("Bachelor's", "Bachelor"), ("bachelors", "Bachelor"),
    ("B.Tech", "Bachelor"), ("MS", "Master"), ("M.S.", "Master"), ("MBA", "Master"), ("Master’s", "Master"),
    ("PhD", "Doctorate"), ("Ph.D.", "Doctorate"), ("Associate's", "Associate"), ("High School", "HS"), ("GED", "HS"),
    ("bootcamp", "Certificate"), ("Bachelor", "Bachelor"), ("Doctorate", "Doctorate"),
])
def test_degree_levels_are_stored_under_one_name(written, level):
    e = Education(id="x-degree", degree="A degree", level=written, field="Anything", school="Any School", end="May 2020")
    assert e.level == level
    assert EducationReq(degree_levels=[written, "Master"]).degree_levels == [level, "Master"]


def test_an_unknown_degree_level_is_refused_and_old_postings_still_compare(box):
    with pytest.raises(ValidationError):
        Education(id="x-degree", degree="A degree", level="Grand Wizard", field="Anything", school="Any School", end="May 2020")
    assert EducationReq(degree_levels=None, fields=None) == EducationReq()
    jd = lambda *levels: JDKeywords.model_validate(STRONG | {"education": {"degree_levels": list(levels), "fields": ["Computer Science"]}})
    bank = load_bank()                                                  # Alex holds a Bachelor's degree
    assert score.requirement_checks(jd("BS"), bank)["degree_ok"] and score.requirement_checks(jd("B.S.", "M.S."), bank)["degree_ok"]
    assert not score.requirement_checks(jd("MS"), bank)["degree_ok"] and not score.requirement_checks(jd("Ph.D."), bank)["degree_ok"]
    assert score.requirement_checks(jd("Associate"), bank)["degree_ok"]


@pytest.mark.parametrize("written, category", [
    ("protocol", "standard"), ("Protocol", "standard"), ("regulation", "standard"), ("standard", "standard"),
    ("framework", "tool"), ("library", "tool"), ("platform", "tool"), ("method", "methodology"), ("skill", "other"),
    ("language", "language"), (" Certification ", "certification"), ("soft", "soft"), ("something else", "other"), (None, "other"),
])
def test_keyword_categories_are_stored_under_one_name(written, category):
    assert Keyword(term="x", importance="required", category=written).category == category


def test_an_old_analysis_file_still_loads():
    jd = JDKeywords.model_validate({"company": "TestCo", "title": "Backend Engineer", "title_core": "Backend Engineer",
                                    "req_id": None, "location": None, "responsibilities": None,
                                    "keywords": [{"term": "gRPC", "importance": "required", "category": "protocol", "aliases": None,
                                                  "same_as": None}],
                                    "education": {"degree_levels": ["BS", "MS"], "fields": ["Computer Science"]}})
    assert jd.keywords[0].category == "standard" and jd.keywords[0].aliases == [] and jd.keywords[0].same_as == ""
    assert jd.education.degree_levels == ["Bachelor", "Master"] and (jd.req_id, jd.location, jd.responsibilities) == ("", "", [])
    assert jd.keywords[0].category in truth.GATED                       # so the check still gates it as a named standard


# ---------------------------------------------------------------- the person's profile
def test_file_prefix_is_made_from_the_name_unless_given():
    make = lambda name, **kw: Profile(name=name, email="someone@example.com", **kw)
    assert make("Alex Rivera").file_prefix == "AlexRivera" and make("Sam Okafor").file_prefix == "SamOkafor"
    assert make("jean luc picard").file_prefix == "JeanLucPicard" and make("Sam O. Okafor").file_prefix == "SamOkafor"
    assert make("Alex Rivera", file_prefix="ARivera").file_prefix == "ARivera"
    assert make("Alex Rivera", file_prefix="  ").file_prefix == "AlexRivera"
    assert make("  ").file_prefix == "Resume"                           # never an empty file name
    p = make("Alex Rivera")
    assert (p.years_experience, p.target_roles, p.resources, p.website, p.education) == (0, [], "", "", [])
    assert make("Alex Rivera", target_roles=None, facts=None, education=None).target_roles == []


def test_file_prefix_keeps_names_with_a_hyphen_or_an_apostrophe():
    assert Profile(name="Mary-Jane O'Neil", email="someone@example.com").file_prefix == "MaryJaneONeil"
    assert Profile(name="José Núñez", email="someone@example.com").file_prefix == "JoseNunez"


@pytest.mark.parametrize("person, prefix", [pytest.param("alex", "AlexRivera", marks=pytest.mark.person("alex"), id="alex"),
                                            pytest.param("sam", "SamOkafor", marks=pytest.mark.person("sam"), id="sam")])
def test_resume_files_are_named_after_the_person(box, example, person, prefix):
    assert "file_prefix" not in load_yaml(box / "bank" / "profile.yaml") and load_bank().profile.file_prefix == prefix
    app = _example_app(box, example)
    jd = load_json(app / "jd_keywords.json")
    base = build.resume_basename(app, load_bank())
    assert base.startswith(f"{prefix}_Resume_") and base.endswith(jd["title_core"].replace(" ", "_")) and " " not in base
    y = load_yaml(box / "bank" / "profile.yaml")
    y["file_prefix"] = "CV"
    dump_yaml(y, box / "bank" / "profile.yaml")
    assert build.resume_basename(app, load_bank()).startswith("CV_Resume_")


# ---------------------------------------------------------------- what a line may draw on
def _violations(example: Path, line: str) -> list[tuple[str, str]]:
    content = build.load_content(example / "app")
    content.experience[0].bullets[0] = line
    return [(v.kind, v.term) for v in truth.check(content, load_bank())]


def test_a_line_may_name_what_the_items_record_and_the_profile_hold(example):
    bank = load_bank()
    record = bank.record_text(JOB)
    for said in ("Backend Engineer", "Software Engineer", "Northwind Logistics", "Portland, OR", "Jul 2022", "Kubernetes", "40+ carrier"):
        assert said in record, said
    assert "18%" not in record and "Kafka" not in record                # an unconfirmed fact and tool are not part of it
    profile = bank.profile_record()
    for said in ("Alex Rivera", "Portland, OR", "Software Engineer", "Lakeview State University", "Distributed Systems", "Brightlane Labs"):
        assert said in profile, said
    assert "example.com" not in profile and "555" not in profile
    assert _violations(example, "Presented the latency work to Northwind Logistics engineers in Portland.") == []
    assert _violations(example, "Presented the latency work to Cobalt Freight engineers.") == [("unbacked", "Cobalt"), ("unbacked", "Freight")]


def test_an_imported_fact_counts_and_an_unverified_one_does_not(box, example):
    from ra.schemas import Fact
    assert Fact(text="x", confidence="imported").usable and not Fact(text="x", confidence="unverified").usable
    with pytest.raises(ValidationError):
        Fact(text="x", confidence="probably")
    line = "Reviewed code for a team of 5 engineers and mentored 2 interns."      # on Alex's example resume, from one fact
    path = item_path(JOB)

    def refused_when(confidence: str) -> list[tuple[str, str]]:
        y = load_yaml(path)
        next(f for f in y["facts"] if str(f["text"]) == line)["confidence"] = confidence
        time.sleep(0.01)
        dump_yaml(y, path)
        content = build.load_content(example / "app")
        assert line in content.experience[0].bullets
        return sorted({(v.kind, v.detail.split("'")[1]) for v in truth.check(content, load_bank())})

    assert refused_when("imported") == [] and line in [f.text for f in load_bank().items[JOB].usable_facts()]
    assert refused_when("unverified") == [("number", "2"), ("number", "5")]      # its numbers have nothing behind them now
    assert refused_when("confirmed") == []


# ---------------------------------------------------------------- contacts: who a person is to the candidate
@pytest.mark.parametrize("written, category", [
    ("recruiter", "recruiter"), ("hiring_manager", "hiring_manager"), ("Hiring Manager", "hiring_manager"), ("manager", "hiring_manager"),
    ("engineer", "team_member"), ("peer", "team_member"), ("team-member", "team_member"), ("leader", "leader"),
    ("ex_acme", "former_colleague"), ("ex-colleague", "former_colleague"), ("former coworker", "former_colleague"),
    ("former_colleague", "former_colleague"), ("alum", "alumni"), ("alumni", "alumni"), ("other", "other"), (None, "other"),
])
def test_contact_categories_are_stored_under_one_name(written, category):
    c = Contact(name="Sample Person", category=written, why="x", confidence="low", source_url="https://example.com/p")
    assert c.category == category


def test_a_contact_list_written_the_old_way_is_read_and_remembered_the_new_way(box):
    import ra.newapp
    from ra import contacts
    app = ra.newapp.new("TestCo", "Backend Engineer", "", "A posting.")
    person = lambda name, category: {"name": name, "title": "Staff Engineer", "category": category, "why": "x", "confidence": "medium",
                                     "source_url": f"https://example.com/{name.split()[0].lower()}"}
    dump_json({"company": "TestCo", "contacts": [person("Robin Example", "engineer"), person("Kai Example", "ex_northwind"),
                                                 person("Noor Example", "alum")]}, app / "recruiters.json")
    r = recruiters(app)
    assert [c.category for c in r.contacts] == ["team_member", "former_colleague", "alumni"]
    md = (app / "recruiters.md").read_text(encoding="utf-8")
    assert "| team_member |" in md and "| former_colleague |" in md and "| alumni |" in md and "| engineer |" not in md
    assert {c["name"]: c["category"] for c in contacts.known(app)} == {
        "Robin Example": "team_member", "Kai Example": "former_colleague", "Noor Example": "alumni"}
    with pytest.raises(ValidationError):
        Contact(name="Sample Person", category="astronaut", why="x", confidence="low", source_url="https://example.com/p")


# ---------------------------------------------------------------- `ra bank`: everything a skill may know about the person
@pytest.mark.parametrize("person, name, roles, employers, school, never, said_no, rule", [
    pytest.param("alex", "Alex Rivera", "Backend Engineer, Software Engineer", "Brightlane Labs, Northwind Logistics",
                 "Lakeview State University", "Hadoop, blockchain", "Scala", "- For backend roles, lead with the latency work.",
                 marks=pytest.mark.person("alex"), id="alex"),
    pytest.param("sam", "Sam Okafor", "Marketing Analyst, Growth Marketing Associate", "Greenleaf Community Radio, Harbor & Pine Outfitters",
                 "Eastfield College", "growth hacking", "Salesforce", "none", marks=pytest.mark.person("sam"), id="sam"),
])
def test_ra_bank_prints_the_person(capsys, person, name, roles, employers, school, never, said_no, rule):
    ra_main(["bank"])
    out = capsys.readouterr().out
    lines = out.splitlines()
    bank = load_bank()
    assert lines[1] == "## PROFILE" and lines[2].startswith(f"name: {name} | location: {bank.profile.location} | years_experience: ")
    assert f"target roles: {roles}" in lines
    assert f"tools and resources they have access to: {bank.profile.resources}" in lines and bank.profile.resources
    assert "## EDUCATION" in lines and any(ln.startswith(f"education {bank.profile.education[0].id}: ") and school in ln for ln in lines)
    assert f"former and current employers (warm paths): {employers}" in lines
    assert f"schools (warm paths): {school}" in lines
    for iid, it in bank.items.items():                                  # every job and project, with what a bullet may say
        assert any(ln.startswith(f"## {iid}  [{it.kind}, ") for ln in lines), iid
        assert "tech (may name): " + ", ".join(it.tech) in lines and all(f"  - {f.text}" in lines for f in it.usable_facts())
    assert f"NEVER USE (bank/excluded.md): {never}" in lines
    assert f"SAID NO (no experience; never use, never ask again): {said_no}" in lines
    head = lines.index("## RULES (this person's own standing instructions, bank/rules.md)")
    assert rule in lines[head + 1:] and head > lines.index(f"NEVER USE (bank/excluded.md): {never}")
    order = [out.index(h) for h in ("## PROFILE", "## EDUCATION", "warm paths", "NEVER USE", "SAID NO", "## RULES")]
    assert order == sorted(order)


def test_ra_bank_keeps_unconfirmed_things_apart_and_can_print_one_item(capsys):
    ra_main(["bank"])
    out = capsys.readouterr().out
    assert "UNVERIFIED (never use): Reduced cloud spend by 18% by resizing instances. | Kafka" in out.splitlines()
    assert "  - Reduced cloud spend by 18% by resizing instances." not in out
    assert "interview risks: Be ready to explain which 12 queries were slow and why." in out
    ra_main(["bank", "--item", "trailmap"])
    one = capsys.readouterr().out
    assert "## trailmap  [project, " in one and "## northwind-backend" not in one and "## PROFILE" in one and "## RULES" in one


def test_rules_are_the_persons_own_words_and_a_folder_without_a_profile_is_no_bank(box, capsys):
    assert load_bank().rules.startswith("# Standing rules") and has_bank()
    bankedit.set_rules("Never call the internship a job.\n\n")
    assert load_bank().rules == "Never call the internship a job."
    ra_main(["bank"])
    assert capsys.readouterr().out.rstrip().endswith("bank/rules.md)\nNever call the internship a job.")
    (box / "bank" / "profile.yaml").unlink()
    assert not has_bank()


# ---------------------------------------------------------------- bank/log.md: every change, dated, appended
def test_changes_to_the_bank_are_logged_in_log_md(pipe, box):
    log = box / "bank" / "log.md"
    assert not log.exists()
    bankedit.add_tech("trailmap", "Protocol Buffers")
    assert log.read_text(encoding="utf-8") == f"* {today()}: Added term to trailmap: 'Protocol Buffers'\n"
    bankedit.add_fact("trailmap", "Defined the route search messages in Protocol Buffers.")
    bankedit.confirm(JOB, "tech", "Kafka")
    bankedit.confirm(JOB, "fact", "Reduced cloud spend by 18% by resizing instances.")
    bankedit.reject("budget-cli", "tech", "WebAssembly")
    bankedit.set_links("linkedin.com/in/alex-example", "github.com/alex-example")
    bankedit.set_profile({"location": "Seattle, WA"})
    bankedit.set_item("budget-cli", {"date_label": "2025"})
    bankedit.set_rules("Lead with the latency work.")
    aid = _new_app(pipe, STRONG | {"keywords": STRONG["keywords"] + [{"term": "Elixir", "importance": "preferred", "category": "language"},
                                                                     {"term": "Erlang", "importance": "nice", "category": "language"}]})
    pipe.submit_answers(aid, {"missing": [{"keyword": "Elixir", "has": True, "item": "trailmap", "how": "Wrote the tile cache warmer in Elixir"},
                                          {"keyword": "Erlang", "has": False}], "unverified": []})
    bankedit.ask_again("Erlang")

    lines = log.read_text(encoding="utf-8").splitlines()
    assert all(ln.startswith(f"* {today()}: ") for ln in lines)
    said = [ln.split(": ", 1)[1] for ln in lines]
    for i, start in enumerate([
            "Added term to trailmap: 'Protocol Buffers'", "Added fact to trailmap: 'Defined the route search messages",
            f"Confirmed tech on {JOB}: 'Kafka'", f"Confirmed fact on {JOB}: 'Reduced cloud spend by 18%",
            "Rejected tech on budget-cli: 'WebAssembly'", "Profile links set: linkedin='linkedin.com/in/alex-example'",
            "Profile details updated", "Details of budget-cli updated", "Standing rules updated",
            "Confirmed 'Elixir' under trailmap: Wrote the tile cache warmer in Elixir", "No experience with 'Erlang'",
            "Will ask again about 'Erlang'"]):
        assert said[i].startswith(start), (i, said[i])                  # one line per change, in the order they were made
    assert len(said) == 12
    assert not (box / "bank" / "facts.md").exists()                     # the old name of this file is not written any more
    b = load_bank()                                                     # and each logged change really happened
    assert "Kafka" in b.items[JOB].tech and b.is_declined("WebAssembly") and not b.is_declined("Erlang")
    assert b.profile.location == "Seattle, WA" and b.items["budget-cli"].date_label == "2025"


def test_an_edit_that_is_refused_changes_nothing_and_logs_nothing(box):
    files = {p: p.read_text(encoding="utf-8") for p in (box / "bank").rglob("*.yaml")}
    for bad in (lambda: bankedit.set_profile({"name": "   "}), lambda: bankedit.set_profile({"email": "not an address"}),
                lambda: bankedit.set_profile({"years_experience": "a few"}), lambda: bankedit.set_item("trailmap", {"title": " "}),
                lambda: bankedit.add_tech("trailmap", "Hadoop"), lambda: bankedit.add_fact("trailmap", "Too short."),
                lambda: bankedit.ask_again("Kubernetes")):
        with pytest.raises(bankedit.BankEditError):
            bad()
    with pytest.raises(KeyError):
        bankedit.set_item("no-such-item", {"title": "Anything"})
    assert {p: p.read_text(encoding="utf-8") for p in (box / "bank").rglob("*.yaml")} == files
    assert not (box / "bank" / "log.md").exists()

    bankedit.set_profile({"name": "Alex R. Rivera", "website": "https://www.alexrivera.example/", "target_roles": "Platform Engineer, , SRE ",
                          "years_experience": "3.5", "resources": "  A home lab.  "})
    p = load_bank().profile
    assert (p.name, p.website, p.target_roles, p.years_experience, p.resources) == (
        "Alex R. Rivera", "alexrivera.example", ["Platform Engineer", "SRE"], 3.5, "A home lab.")
    assert p.email == "alex.rivera@example.com" and p.file_prefix == "AlexRivera"          # what the form did not send is kept
    bankedit.set_item("trailmap", {"title": "TrailMap", "org": "Open-source project"})
    it = load_bank().items["trailmap"]
    assert (it.title, it.org, it.date_label) == ("TrailMap", "Open-source project", "2023") and len(it.facts) == 3


# ---------------------------------------------------------------- a word the check refused, made true by the person
@needs_latex
def test_adding_a_refused_word_to_the_bank_settles_it(pipe):
    aid = _new_app(pipe, STRONG)
    payload = _payload(_with_resume(pipe, aid))
    payload["experience"][0]["bullets"][0] += " Tracked API latency on Datadog dashboards."
    rep = pipe.save_content(aid, payload)["report"]
    refused = [v for v in rep["truth_violations"] if v["term"] == "Datadog"]
    assert rep["gates"]["truth"] is False and [v["kind"] for v in refused] == ["unbacked"]
    assert refused[0]["where"] == f"experience[{JOB}].bullets[0]"

    with pytest.raises(KeyError):
        pipe.add_term(aid, "no-such-item", "Datadog")
    pipe.add_term(aid, "trailmap", "Datadog")                           # true, but for another item: this job still can't say it
    rep = load_json(pipe.app_path(aid) / "ats_report.json")
    assert [v["kind"] for v in rep["truth_violations"] if v["term"] == "Datadog"] == ["tech"]
    pipe.add_term(aid, JOB, "Datadog")
    assert "Datadog" in load_bank().items[JOB].tech
    rep = load_json(pipe.app_path(aid) / "ats_report.json")
    assert rep["gates"]["truth"] is True and rep["truth_violations"] == []
    assert load_json(pipe.app_path(aid) / ".build" / "history.json", []) == []          # a re-check, not a tailor round
    with pytest.raises(bankedit.BankEditError):
        pipe.add_term(aid, JOB, "Hadoop")                               # the never-use list is not overruled this way


# ---------------------------------------------------------------- after an import run the server checks it, whatever the skill did
def test_the_server_holds_back_what_an_import_added_on_its_own(pipe, box):
    bank = load_bank()
    upload = [bank.profile.name]
    for iid, it in bank.items.items():                                  # the upload: exactly what the person wrote
        upload += [it.title, it.org, *(f.text for f in it.facts), *it.bullets, "Skills: " + ", ".join([*it.tech, *it.tech_unverified])]
    (box / "bank" / "_import").mkdir()
    (box / "bank" / "_import" / "resume.txt").write_text("\n".join(upload), encoding="utf-8")
    path = item_path("trailmap")
    y = load_yaml(path)
    y["facts"].append({"text": "Served 10,000 daily users.", "confidence": "imported", "source": "resume: resume.txt"})
    y["tech"].append("Terraform")
    dump_yaml(y, path)

    failed = pipe.start_import()
    assert pipe.runner.submitted == ["import_resume"] and failed.prompt == "/import-resume" and failed.app is None
    failed.status = "error"
    failed.on_done(failed)                                              # a run that failed checks and changes nothing
    assert "Terraform" in load_bank().items["trailmap"].tech and failed.log == []

    job = pipe.start_import()
    job.status = "done"
    job.on_done(job)
    it = load_bank().items["trailmap"]
    assert {f.text: f.confidence for f in it.facts}["Served 10,000 daily users."] == "unverified"
    assert "Terraform" in it.tech_unverified and "Terraform" not in it.tech
    assert len(it.usable_facts()) == 3 and "Go" in it.tech              # the person's own lines are untouched
    assert any("2 jobs, 4 projects" in ln for ln in job.log) and any("2 line(s) were not in your upload" in ln for ln in job.log)
    assert load_json(box / "bank" / "_import" / "check.json")["enforced"] is True


# ---------------------------------------------------------------- a second field: the same checks, nothing special-cased
@needs_latex
@pytest.mark.parametrize("person, pdf_name, on_the_page", [
    pytest.param("alex", "AlexRivera_Resume_Cobalt_Freight_Backend_Engineer.pdf",
                 ["ALEX RIVERA", "Northwind Logistics", "820 ms to 310 ms", "CI/CD", "300+ stars", "55% to 85%"],
                 marks=pytest.mark.person("alex"), id="alex"),
    pytest.param("sam", "SamOkafor_Resume_Juniper_Home_Goods_Marketing_Analyst.pdf",
                 ["SAM OKAFOR", "Harbor & Pine Outfitters", "$120,000", "A/B tests", "2.1% to 3.4%", "22-question"],
                 marks=pytest.mark.person("sam"), id="sam"),
])
def test_each_example_resume_is_one_page_and_passes_every_gate(box, example, person, pdf_name, on_the_page):
    app = _example_app(box, example)
    rep = check.run(app)
    assert rep["ok"] and rep["truth_violations"] == []
    assert rep["gates"] == {"one_page": True, "skills_integrity": True, "truth": True, "projects": True}
    assert rep["layout"]["pages"] == 1 and 0.4 < rep["layout"]["fill"] <= 1.0
    assert 60 <= rep["score"] <= 100 and rep["score"] <= rep["ceiling"]["max_attainable"]
    assert rep["categories"]["parseability"]["points"] == 10 and rep["categories"]["skills_integrity"]["points"] == 5
    assert rep["categories"]["education_requirements"]["points"] == 7       # degree level and field read from the profile
    assert rep["penalty"]["points"] == 0

    pdf = app / pdf_name
    assert pdf.exists() and pdf.with_suffix(".tex").exists() and _tex(app) == pdf.with_suffix(".tex")
    headings, _sections, raw = _on_page(app)
    assert headings == STUDENT and all(s in " ".join(raw.split()) for s in on_the_page)
    src = _tex(app).read_text(encoding="utf-8")
    assert Content.model_validate(texparse.parse(src, load_bank())) == build.load_content(app)
    unbacked = {b["term"] for b in rep["ceiling"]["blocked_keywords"]}
    assert unbacked and all(k["match"] == "none" for k in rep["keywords"] if k["term"] in unbacked)    # none of them is on the page
    assert all(k["bank_items"] for k in rep["keywords"] if k["term"] not in unbacked)
