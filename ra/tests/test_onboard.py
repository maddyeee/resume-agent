"""Setup: a new person's upload becomes their bank, and nothing the import adds on its own gets through."""
from __future__ import annotations

import io
import shutil
import subprocess

import pymupdf
import pytest

import ra.bank
from ra import onboard, util
from ra.bank import has_bank, item_path, load_bank
from ra.util import dump_yaml, load_json, load_yaml


def _as_import(box) -> str:
    """Turn the sandbox bank into what /import-resume would leave: every fact `imported`, and an upload that
    contains exactly the person's own lines."""
    bank = load_bank()
    lines = [bank.profile.name]
    for iid, it in bank.items.items():
        y = load_yaml(item_path(iid))
        for f in y.get("facts") or []:
            f["confidence"] = "imported"
        y["tech_unverified"] = []
        dump_yaml(y, item_path(iid))
        lines += [it.title, it.org, *(f.text for f in it.facts), *it.bullets, "Skills: " + ", ".join(it.tech)]
    d = box / "bank" / "_import"
    d.mkdir()
    (d / "resume.txt").write_text("\n".join(lines), encoding="utf-8")
    ra.bank._load_cached.cache_clear()
    return "\n".join(lines)


def test_a_faithful_import_passes(box):
    _as_import(box)
    rep = onboard.import_check()
    assert rep["ok"] and rep["held"] == [] and rep["counts"]["jobs"] == 2 and rep["counts"]["projects"] == 4
    assert onboard.summary(rep).startswith("IMPORT OK")


def test_what_the_import_added_is_reported_then_held_back(box):
    _as_import(box)
    path = item_path("northwind-backend")
    y = load_yaml(path)
    y["facts"].append({"text": "Cut cloud costs by 37% across 9 services.", "confidence": "imported", "source": "resume: resume.txt"})
    y["facts"].append({"text": "Ran load tests with Gatling before each release.", "confidence": "imported", "source": "resume: resume.txt"})
    y["tech"].append("Terraform")
    y["bullets"].append("Led the platform team to record uptime.")
    dump_yaml(y, path)
    ra.bank._load_cached.cache_clear()

    rep = onboard.import_check()                               # what the skill sees: a report, nothing changed
    kinds = sorted((h["kind"], h["text"][:12]) for h in rep["held"])
    assert not rep["ok"] and kinds == [("bullet", "Led the plat"), ("fact", "Cut cloud co"), ("fact", "Ran load tes"), ("tech", "Terraform")]
    assert "37" in next(h["why"] for h in rep["held"] if h["text"].startswith("Cut cloud")) and "Gatling" in onboard.summary(rep)
    assert load_yaml(path)["tech"][-1] == "Terraform"

    rep = onboard.import_check(enforce=True)                   # what the server does afterwards
    assert rep["ok"] and len(rep["held"]) == 4
    it = load_bank().items["northwind-backend"]
    assert {f.text: f.confidence for f in it.facts}["Cut cloud costs by 37% across 9 services."] == "unverified"
    assert "Terraform" in it.tech_unverified and "Terraform" not in it.tech
    assert "Led the platform team to record uptime." not in it.bullets
    assert not any("37" in f.text for f in it.usable_facts())                 # held back means not usable on a resume
    assert load_json(box / "bank" / "_import" / "check.json")["enforced"] is True


def test_looking_it_over_confirms(box):
    _as_import(box)
    assert onboard.accept_imported("trailmap") == 3
    assert {f.confidence for f in load_bank().items["trailmap"].facts} == {"confirmed"}
    assert onboard.accept_imported() > 0 and not any(f.confidence == "imported" for it in load_bank().items.values() for f in it.facts)


def test_a_broken_import_says_what_is_wrong(box):
    _as_import(box)
    path = item_path("trailmap")
    y = load_yaml(path)
    y["kind"] = "hobby"                                         # not a kind the schema knows
    dump_yaml(y, path)
    ra.bank._load_cached.cache_clear()
    rep = onboard.import_check()
    assert not rep["ok"] and "schema" in rep["errors"][0] and "ERROR" in onboard.summary(rep)
    (box / "bank" / "profile.yaml").unlink()
    assert onboard.import_check()["errors"] == ["bank/profile.yaml was not written."]


def _pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 50, 560, 760), text, fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def test_uploads_are_read_and_bad_ones_are_caught(box):
    body = "Jamie Example, Registered Nurse at Riverside General Hospital since 2021. " + "Cared for 5 to 6 patients per shift on a 32-bed unit. " * 14
    good = onboard.save_upload("My Resume (final).pdf", _pdf(body))
    assert good["ok"] and good["text_file"] == "My_Resume_final_.txt" and "32-bed" in good["preview"]
    assert "Riverside General" in onboard.source_text()
    scan = onboard.save_upload("scan.pdf", _pdf("page 1"))
    assert not scan["ok"] and "Paste the text" in scan["problem"]
    assert not onboard.save_upload("resume.docx", b"PK...")["ok"]
    assert not onboard.save_upload("broken.pdf", b"not a pdf at all")["ok"]
    assert onboard.unreadable("a\nb\nc\n" * 80) and not onboard.unreadable(body)
    onboard.save_notes("Also precepted 4 new graduate nurses.")
    assert [u["text_file"] for u in onboard.uploads() if u["notes"]] == ["notes.txt"]


def test_schema_text_matches_the_models():
    for field in ("target_roles", "resources", "coursework_pool", "tech_unverified", "interview_risks", "compact_line", "date_label"):
        assert field in onboard.SCHEMA
    assert "HS | Certificate | Associate | Bachelor | Master | Doctorate" in onboard.SCHEMA and "imported" in onboard.SCHEMA


# ------------------------------------------------------------------ the pages
def _client(pipe, monkeypatch):
    import web.app as A
    monkeypatch.setattr(A, "runner", pipe.runner)
    return A, A.app.test_client(), f"http://127.0.0.1:{A.PORT}"


def test_with_no_bank_every_page_leads_to_setup(pipe, box, monkeypatch):
    A, client, base = _client(pipe, monkeypatch)
    shutil.rmtree(box / "bank")
    ra.bank._load_cached.cache_clear()
    assert not has_bank()
    for url in ("/", "/bank", "/new", "/gaps", "/insights"):
        r = client.get(url, base_url=base)
        assert r.status_code == 302 and r.headers["Location"].endswith("/setup"), url
    page = client.get("/setup", base_url=base).get_data(as_text=True)
    assert "About you" in page and "Build my bank" in page and client.get("/settings", base_url=base).status_code == 200

    post = lambda url, **data: client.post(url, data={"_token": A.TOKEN, **data}, base_url=base, content_type="multipart/form-data")
    assert post("/setup/import").status_code == 302 and "import_resume" not in pipe.runner.submitted     # nothing to import yet
    post("/setup/profile", name="Jamie Example", email="jamie@example.com", target_roles="Nurse, Charge Nurse", layout="experienced")
    assert load_json(box / "bank" / "_import" / "profile_form.json")["name"] == "Jamie Example"
    assert util.config()["resume"]["layout"] == "experienced"
    resume = "Jamie Example, Registered Nurse. " + "Cared for 5 to 6 post-surgical patients per shift on a 32-bed unit. " * 12
    post("/setup/upload", files=(io.BytesIO(resume.encode()), "resume.txt"), notes="Precepted 4 new graduate nurses.")
    post("/setup/import")
    assert pipe.runner.submitted == ["import_resume"] and pipe.runner.jobs["j0"].prompt == "/import-resume"

    assert post("/setup/empty").headers["Location"].endswith("/bank") and has_bank()                    # or: no resume at all
    p = load_bank().profile
    assert (p.name, p.target_roles, p.file_prefix) == ("Jamie Example", ["Nurse", "Charge Nurse"], "JamieExample")
    assert client.get("/", base_url=base).status_code == 200


def test_review_settings_and_export(pipe, box, monkeypatch):
    A, client, base = _client(pipe, monkeypatch)
    _as_import(box)
    d = box / "bank" / "_import"
    util.dump_json({"skills": [{"skill": "Grafana", "group": "Tools", "source": "resume.txt"}, {"skill": "Figma", "group": "", "source": "resume.txt"}]},
                   d / "unplaced_skills.json")
    util.dump_json({"questions": [{"about": "budget-cli", "field": "date_label", "question": "When did you start Budget CLI?", "quote": "Budget CLI", "source": "resume.txt"}]},
                   d / "questions.json")
    page = client.get("/setup", base_url=base).get_data(as_text=True)
    assert "Where did you use these?" in page and "Grafana" in page and "When did you start Budget CLI?" in page and "Looks right" in page
    post = lambda url, **data: client.post(url, data={"_token": A.TOKEN, **data}, base_url=base)
    post("/setup/review", action="place", skill="Grafana", item="northwind-backend")
    post("/setup/review", action="skip", skill="Figma")
    assert "Grafana" in load_bank().items["northwind-backend"].tech and onboard.pending()["skills"] == []
    post("/setup/review", action="accept", item="feed-ranker")
    assert {f.confidence for f in load_bank().items["feed-ranker"].facts} == {"confirmed"}

    post("/bank/edit", action="profile", name="Alex R. Rivera", email="alex@example.com", target_roles="Platform Engineer", years_experience="4")
    post("/bank/edit", action="item", item="budget-cli", title="Budget CLI", org="Personal project", date_label="2025")
    post("/bank/edit", action="rules", rules="Lead with the latency work.")
    b = load_bank()
    assert (b.profile.name, b.profile.years_experience, b.profile.target_roles) == ("Alex R. Rivera", 4.0, ["Platform Engineer"])
    assert b.items["budget-cli"].date_label == "2025" and b.rules == "Lead with the latency work."
    assert "Details of budget-cli updated" in (box / "bank" / "log.md").read_text(encoding="utf-8")

    post("/settings", layout="experienced", packs="hardware", tailor_model="sonnet", target_score="93")
    cfg = util.config()
    assert (cfg["resume"]["layout"], cfg["vocab"]["packs"], cfg["models"]["tailor"], cfg["target_score"]) == ("experienced", ["hardware"], "sonnet", 93)
    z = client.get("/export.zip", base_url=base)
    import zipfile
    names = zipfile.ZipFile(io.BytesIO(z.data)).namelist()
    assert "bank/profile.yaml" in names and "config.local.yaml" in names and not any(".build" in n for n in names)


# ------------------------------------------------------------------ nobody's details in the code
def test_no_tracked_file_contains_this_persons_details():
    """If you use this app and then contribute to it, your name, email or phone must not ride along in a commit.
    Reads only the three contact fields of the real bank (if there is one) and searches the files git would commit."""
    real = util.ROOT / "bank" / "profile.yaml"
    if not real.exists() or shutil.which("git") is None:
        pytest.skip("no personal bank here, or git is not installed")
    y = load_yaml(real) or {}
    needles = [str(y.get(k, "")).strip() for k in ("name", "email")]
    digits = "".join(c for c in str(y.get("phone", "")) if c.isdigit())
    needles = [n.lower() for n in needles if len(n) >= 6]
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=util.ROOT, capture_output=True, text=True).stdout.split("\n")
    leaks = []
    for rel in filter(None, files):
        try:
            text = (util.ROOT / rel).read_text(encoding="utf-8").lower()
        except (UnicodeDecodeError, OSError):
            continue
        if any(n in text for n in needles) or (len(digits) >= 7 and digits[-7:] in "".join(c for c in text if c.isdigit() or c == "\n")):
            leaks.append(rel)
    assert leaks == [], f"these files contain your name, email or phone: {leaks}"


# ------------------------------------------------------------------ permissions hold wherever a run is standing
def test_file_permission_rules_are_anchored_at_the_project_folder():
    """A rule like Write(bank/**) is read relative to the run's current directory, so one `cd` silently switches it
    off (this stopped a real import). Every file rule must start with "/" (this project's folder) or "//" (absolute)."""
    import json
    import web.runner as runner
    from web import system
    rules = json.loads((util.ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]
    file_rules = [r for r in rules["allow"] if r.startswith(("Edit(", "Write("))]
    assert sorted(file_rules) == ["Edit(/applications/**)", "Edit(/bank/**)", "Write(/applications/**)", "Write(/bank/**)"]
    assert all(r.split("(", 1)[1].startswith("/") for stage in runner.STAGE_DENY.values() for r in stage if "(" in r)
    assert system.child_env()["CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"] == "1"      # and a `cd` never moves the run


def test_an_import_that_wrote_nothing_is_reported_as_failed(pipe, box):
    shutil.rmtree(box / "bank")
    ra.bank._load_cached.cache_clear()
    job = pipe.start_import()
    job.status = "done"                                        # the run ended normally, but every write was refused
    job.denials = ["Write bank/profile.yaml", "Write bank/experience/a.yaml"]
    pipe._after_import(job)
    assert job.status == "error" and "was not written" in job.error and "refused 2 action(s)" in job.error
