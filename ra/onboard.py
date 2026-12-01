"""First-time setup: what a person uploads, turned into their bank, and checked against the upload.

The /import-resume skill writes the bank files. Nothing it writes is taken on trust: `import_check` traces every
imported fact, bullet and tool back to the text the person uploaded. Whatever the import added that the person
never wrote is held back (marked unverified) until they accept it themselves. What they did write is theirs.
"""
from __future__ import annotations

import re
from pathlib import Path

from pydantic import ValidationError

from . import util
from .textmatch import alnum_key, contains, extract_numbers, normalize, quantity_words
from .util import dump_json, dump_yaml, load_json, load_yaml
from .words import PLAIN_ABBREVIATIONS, is_common

TEXT_TYPES = {".txt", ".md", ".tex"}
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#./&'_-]*")

SCHEMA = '''# The bank: one folder per person. Every file is YAML. Write exactly these shapes.

## bank/profile.yaml
name: Full Name                      # required
email: name@example.com              # required
phone: ""                            # as the person writes it; may be empty
location: ""                         # "City, ST"; may be empty
linkedin: ""                         # linkedin.com/in/handle
github: ""
website: ""                          # portfolio or personal site
years_experience: 0                  # a number, only if the person states it
target_roles: []                     # the kinds of jobs they apply for, in their words
resources: ""                        # tools and access they have for building projects
facts: []                            # lines that belong to no single job or project; same shape as an item's facts
education:
  - id: school-degree                # kebab-case, unique
    degree: B.S. in Computer Science # as written on the resume
    level: Bachelor                  # HS | Certificate | Associate | Bachelor | Master | Doctorate
    field: Computer Science
    school: Name of School
    location: ""
    gpa: ""                          # only if stated, as a string
    end: May 2022                    # month and year, or year
    expected: false                  # true if the degree is not finished yet
    coursework_pool: []              # courses they listed; a resume may show a subset
certifications:                      # licences and certifications (never under education)
  - name: Registered Nurse (RN)      # as written; the only required field
    issuer: ""                       # who granted it, if stated
    date: ""                         # when earned, if stated
    expires: ""                      # if stated

## bank/experience/<id>.yaml   (one per job)      and      bank/projects/<id>.yaml   (one per project)
id: employer-role                    # kebab-case, unique across jobs and projects, same as the file name
kind: experience                     # experience | project
title: Job Title                     # for a project: its name
title_variants: []                   # other titles the person used for the same job
org: Employer                        # for a project: its context, e.g. "Personal project", "Course project"
location: ""
start: Jul 2022                      # jobs only
end: Present                         # jobs only
date_label: ""                       # projects only, e.g. "2023"
status: completed                    # completed | in_progress | planned
priority: 5                          # 1 = most important to show; ties are fine
include_by_default: true
compact_line: ""                     # optional one-line form, shown under a degree instead of as a full entry
tech: []                             # tools, languages, methods, standards a bullet under this item may name
tech_unverified: []                  # named but not yet accepted by the person; never used
facts:                               # the only source of numbers for this item; one small claim each
  - text: "Built an ETL pipeline in Python."
    confidence: imported             # confirmed | consistent | imported (all usable) | unverified (held back)
    source: "resume: file-name.txt"
bullets: []                          # the person's own bullets, word for word
interview_risks: []                  # things an interviewer may probe; optional

## bank/excluded.md      a "## Terms" heading followed by "- term" lines: things never to use
## bank/declined.yaml    a list of terms the person said they have no experience with
## bank/rules.md         the person's own standing instructions, free text
'''


def import_dir() -> Path:
    return util.BANK / "_import"


# ------------------------------------------------------------------ uploads
def unreadable(text: str) -> str:
    """Why this text is not usable as a resume ('' when it is fine). Scans and badly extracted PDFs land here."""
    words = re.findall(r"[A-Za-z]{2,}", text)
    if len(words) < 60:
        return "Almost no text could be read from this file. It may be a scan or an image. Paste the text instead."
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and sum(len(ln) for ln in lines) / len(lines) < 18:
        return "The text came out in short fragments, which usually means a multi-column layout. Check the preview, or paste the text."
    return ""


def extract_text(path: Path) -> str:
    """Text of an uploaded resume. PDFs are read in reading order; text formats as they are."""
    if path.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            return "\n".join(page.get_text("text", sort=True) for page in doc)
    return path.read_text(encoding="utf-8", errors="replace")


def save_upload(filename: str, data: bytes) -> dict:
    """Keep the original, write its text next to it, and say whether the text looks usable."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name).strip("._") or "resume"
    ext = Path(safe).suffix.lower()
    if ext != ".pdf" and ext not in TEXT_TYPES:
        return {"file": filename, "ok": False, "problem": "Upload a PDF or a text file, or paste the text below."}
    d = import_dir()
    (d / "original").mkdir(parents=True, exist_ok=True)
    original = d / "original" / safe
    original.write_bytes(data)
    try:
        text = extract_text(original)
    except Exception as e:                                   # noqa: BLE001  a damaged PDF must not break setup
        return {"file": filename, "ok": False, "problem": f"This file could not be read ({type(e).__name__}). Paste the text instead."}
    problem = unreadable(text)
    out = d / (Path(safe).stem + ".txt")
    out.write_text(text, encoding="utf-8")
    return {"file": filename, "text_file": out.name, "ok": not problem, "problem": problem, "chars": len(text),
            "preview": normalize(text)[:600]}


def save_notes(text: str) -> None:
    d = import_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "notes.txt").write_text(text.strip() + "\n", encoding="utf-8")


def save_form(form: dict) -> None:
    d = import_dir()
    d.mkdir(parents=True, exist_ok=True)
    dump_json(form, d / "profile_form.json")


def uploads() -> list[dict]:
    d = import_dir()
    out = []
    for p in sorted(d.glob("*.txt")) if d.exists() else []:
        text = p.read_text(encoding="utf-8", errors="replace")
        out.append({"text_file": p.name, "chars": len(text), "problem": "" if p.name == "notes.txt" else unreadable(text),
                    "preview": normalize(text)[:600], "notes": p.name == "notes.txt"})
    return out


def source_text() -> str:
    d = import_dir()
    parts = [p.read_text(encoding="utf-8", errors="replace") for p in sorted(d.glob("*.txt"))] if d.exists() else []
    form = load_json(d / "profile_form.json", {}) or {}
    return "\n".join(parts + [str(v) if not isinstance(v, list) else " ".join(map(str, v)) for v in form.values()])


# ------------------------------------------------------------------ tracing the import back to the upload
def untraceable(text: str, source: str, source_numbers: set[str], source_quantities: set[str]) -> list[str]:
    """Numbers and names in `text` that the person's upload does not contain."""
    out = sorted(extract_numbers(text) - source_numbers) + sorted(quantity_words(text) - source_quantities)
    for m in _TOKEN.finditer(normalize(text)):
        tok = m.group(0).rstrip(".,'-/&_")
        tok = tok[:-2] if tok.endswith("'s") else tok
        if not tok or not re.search(r"[A-Za-z]", tok) or tok in PLAIN_ABBREVIATIONS:
            continue
        if (tok.isalpha() and is_common(tok)) or contains(tok, source):
            continue
        parts = [p for p in re.split(r"[-/&_]", tok) if p]
        if len(parts) > 1 and all((p.isalpha() and is_common(p)) or contains(p, source) or not re.search(r"[A-Za-z]", p) for p in parts):
            continue
        if tok not in out:
            out.append(tok)
    return out


def import_check(enforce: bool = False) -> dict:
    """Validate the bank files and trace everything marked `imported` back to the uploaded text.

    enforce=False (what the skill runs): report only, so the skill can fix its own output.
    enforce=True  (what the server runs after the skill): whatever still does not trace is held back, i.e. the
    fact becomes `unverified`, the tool moves to `tech_unverified`, and a bullet the person did not write is dropped.
    """
    from .bank import item_path, load_bank
    rep: dict = {"ok": True, "errors": [], "held": [], "counts": {}}
    if not (util.BANK / "profile.yaml").exists():
        rep.update(ok=False, errors=["bank/profile.yaml was not written."])
        return _finish(rep)
    try:
        bank = load_bank()
    except (ValidationError, SystemExit, KeyError, TypeError, ValueError) as e:
        rep.update(ok=False, errors=[f"The bank files do not match the schema (see `ra schema`): {str(e)[:900]}"])
        return _finish(rep)

    src = source_text()
    src_key, src_nums, src_q = alnum_key(src), extract_numbers(src), quantity_words(src)
    if len(src_key) < 200:
        rep["errors"].append("There is no uploaded text in bank/_import/ to check against.")
    held = rep["held"]

    def fact_problem(text: str) -> list[str]:
        return untraceable(text, src, src_nums, src_q)

    for iid, it in bank.items.items():
        path = item_path(iid)
        y = load_yaml(path) if enforce else None
        changed = False
        for f in it.facts:
            if f.confidence == "imported" and (bad := fact_problem(f.text)):
                held.append({"item": iid, "kind": "fact", "text": f.text, "why": "not in what you uploaded: " + ", ".join(bad)})
                if enforce:
                    for yf in y.get("facts") or []:
                        if str(yf.get("text")) == f.text:
                            yf["confidence"], changed = "unverified", True
        for t in it.tech:
            if not contains(t, src):
                held.append({"item": iid, "kind": "tech", "text": t, "why": "this tool is not named in what you uploaded"})
                if enforce and t in (y.get("tech") or []):
                    y["tech"].remove(t)
                    y.setdefault("tech_unverified", []).append(t)
                    changed = True
        for b in it.bullets:
            if alnum_key(b) not in src_key:
                held.append({"item": iid, "kind": "bullet", "text": b, "why": "this line is not in what you uploaded, word for word"})
                if enforce and b in (y.get("bullets") or []):
                    y["bullets"].remove(b)
                    changed = True
        if enforce and changed:
            dump_yaml(y, path)
    profile_path = util.BANK / "profile.yaml"
    py = load_yaml(profile_path) if enforce else None
    p_changed = False
    for c in bank.profile.certifications:
        if not contains(c.name, src) and alnum_key(c.name) not in src_key:
            held.append({"item": "profile", "kind": "certification", "text": c.name, "why": "this certification is not named in what you uploaded"})
            if enforce:
                py["certifications"] = [x for x in py.get("certifications") or [] if str(x.get("name")) != c.name]
                p_changed = True
    for f in bank.profile.facts:
        if f.confidence == "imported" and (bad := fact_problem(f.text)):
            held.append({"item": "profile", "kind": "fact", "text": f.text, "why": "not in what you uploaded: " + ", ".join(bad)})
            if enforce:
                for yf in py.get("facts") or []:
                    if str(yf.get("text")) == f.text:
                        yf["confidence"], p_changed = "unverified", True
    if enforce and p_changed:
        dump_yaml(py, profile_path)

    rep["counts"] = {"jobs": sum(1 for i in bank.items.values() if i.kind == "experience"),
                     "projects": sum(1 for i in bank.items.values() if i.kind == "project"),
                     "facts": sum(len(i.facts) for i in bank.items.values()) + len(bank.profile.facts),
                     "degrees": len(bank.profile.education), "certifications": len(bank.profile.certifications)}
    if not bank.items:
        rep["errors"].append("No job or project was written.")
    rep["ok"] = not rep["errors"] and (enforce or not held)
    rep["enforced"] = enforce
    return _finish(rep)


def _finish(rep: dict) -> dict:
    d = import_dir()
    d.mkdir(parents=True, exist_ok=True)
    dump_json(rep, d / "check.json")
    return rep


def summary(rep: dict) -> str:
    """What the skill reads."""
    lines = [f"ERROR: {e}" for e in rep["errors"]]
    lines += [f"NOT IN THE UPLOAD ({h['kind']}, {h['item']}): {h['text']}  <- {h['why']}" for h in rep["held"]]
    c = rep.get("counts") or {}
    head = (f"{c.get('jobs', 0)} jobs, {c.get('projects', 0)} projects, {c.get('degrees', 0)} degrees, {c.get('facts', 0)} facts")
    if not lines:
        return f"IMPORT OK: {head}. Every imported line traces to the uploaded text."
    return "\n".join([f"IMPORT NEEDS FIXES ({head}):", *lines,
                      "Bring each line back to the source's wording or remove it, then run `ra import-check` again."])


# ------------------------------------------------------------------ what the review screen needs
def pending() -> dict:
    """Skills the import could not place, questions it could not answer, and the last check."""
    d = import_dir()
    return {"skills": (load_json(d / "unplaced_skills.json", {}) or {}).get("skills", []),
            "questions": (load_json(d / "questions.json", {}) or {}).get("questions", []),
            "check": load_json(d / "check.json", {}) or {}}


def drop_unplaced(skill: str) -> None:
    d = import_dir()
    data = load_json(d / "unplaced_skills.json", {}) or {}
    data["skills"] = [s for s in data.get("skills", []) if str(s.get("skill")) != skill]
    dump_json(data, d / "unplaced_skills.json")


def accept_imported(item_id: str | None = None) -> int:
    """The person looked a job or project over (or all of them): its imported facts become confirmed."""
    from .bank import item_path, load_bank
    n = 0
    bank = load_bank()
    for iid in ([item_id] if item_id else list(bank.items)):
        path = item_path(iid)
        y = load_yaml(path)
        hit = False
        for f in y.get("facts") or []:
            if f.get("confidence") == "imported":
                f["confidence"], hit = "confirmed", True
                n += 1
        if hit:
            dump_yaml(y, path)
    return n
