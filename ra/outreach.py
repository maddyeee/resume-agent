"""Recruiter list validation, outreach lint/render, and the cover letter PDF."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .bank import load_bank
from .build import _env, compile_tex, resume_basename, tex
from .util import dump_json, load_json, rel, today


# ------------------------------------------------------------------ recruiters
class Contact(BaseModel):
    name: str
    title: str = ""
    linkedin_url: str = ""
    # former_colleague: worked at one of the person's former employers.  alumni: went to one of their schools.
    category: Literal["recruiter", "hiring_manager", "team_member", "leader", "former_colleague", "alumni", "other"]
    why: str
    confidence: Literal["high", "medium", "low"]
    email_guess: str = ""
    source_url: str = Field(min_length=8)

    @field_validator("category", mode="before")
    @classmethod
    def _kind(cls, v):
        v = str(v or "other").lower().strip().replace(" ", "_").replace("-", "_")
        if v.startswith("ex_") or v in ("former_coworker", "ex_colleague"):
            return "former_colleague"
        return {"engineer": "team_member", "peer": "team_member", "manager": "hiring_manager", "alum": "alumni"}.get(v, v)

    @field_validator("linkedin_url")
    @classmethod
    def _li(cls, v):
        if v and "linkedin.com/in/" not in v:
            raise ValueError(f"not a LinkedIn profile URL: {v}")
        return v


class EmailPattern(BaseModel):
    pattern: str = ""          # e.g. first.last
    domain: str = ""
    source_url: str = ""
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"


class Recruiters(BaseModel):
    company: str
    contacts: list[Contact]
    best_first: str = ""
    best_first_why: str = ""
    email_pattern: EmailPattern = EmailPattern()
    notes: str = ""


def recruiters(app: Path) -> Recruiters:
    r = Recruiters.model_validate(load_json(app / "recruiters.json"))
    order = {"high": 0, "medium": 1, "low": 2}
    md = [f"# Contacts at {r.company}", "", f"_Found {today()} via public web search. Verify before messaging; "
          "emails are pattern guesses, not verified addresses._", ""]
    if r.best_first:
        md += [f"**Contact first: {r.best_first}.** {r.best_first_why}", ""]
    if r.email_pattern.pattern:
        ep = r.email_pattern
        md += [f"Email pattern: `{ep.pattern}@{ep.domain}` ({ep.confidence} confidence, unverified; source: {ep.source_url})", ""]
    md += ["| Name | Title | Type | Why | Confidence | LinkedIn | Email guess (unverified) | Source |",
           "|---|---|---|---|---|---|---|---|"]
    for c in sorted(r.contacts, key=lambda c: order[c.confidence]):
        li = f"[profile]({c.linkedin_url})" if c.linkedin_url else ""
        md.append(f"| {c.name} | {c.title} | {c.category} | {c.why} | {c.confidence} | {li} | {c.email_guess} | [src]({c.source_url}) |")
    if r.notes:
        md += ["", r.notes]
    (app / "recruiters.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    from .contacts import merge
    merge(app, [c.model_dump() for c in r.contacts])       # company-level memory for the next role here
    return r


# ------------------------------------------------------------------ outreach + cover letter
class Message(BaseModel):
    contact: str
    linkedin_note: str = Field(max_length=300)
    email_subject: str = ""
    email_body: str = ""


class CoverLetter(BaseModel):
    greeting: str = "Dear Hiring Team,"
    paragraphs: list[str] = Field(min_length=2, max_length=5)
    closing: str = "Sincerely,"


class Outreach(BaseModel):
    cover_letter: CoverLetter
    messages: list[Message] = []


_PLACEHOLDER = re.compile(r"\[[^\]]*\]|\{[^}]*\}|<[^>]*>|\bXX+\b|\bTBD\b|lorem ipsum", re.I)


def lint_text(text: str, where: str) -> list[str]:
    errs = []
    if "—" in text or " -- " in text:
        errs.append(f"{where}: contains an em dash; rewrite the sentence")
    if m := _PLACEHOLDER.search(text):
        errs.append(f"{where}: placeholder-looking text '{m.group(0)}'")
    return errs


def lint(o: Outreach) -> list[str]:
    errs = []
    cl_words = sum(len(p.split()) for p in o.cover_letter.paragraphs)
    if not 200 <= cl_words <= 320:
        errs.append(f"cover letter is {cl_words} words; target 200-300")
    for i, p in enumerate(o.cover_letter.paragraphs):
        errs += lint_text(p, f"cover_letter.paragraphs[{i}]")
    for m in o.messages:
        errs += lint_text(m.linkedin_note, f"{m.contact}.linkedin_note")
        if len(m.linkedin_note) > 300:
            errs.append(f"{m.contact}.linkedin_note is {len(m.linkedin_note)} chars (max 300)")
        if m.email_body:
            errs += lint_text(m.email_subject + " " + m.email_body, f"{m.contact}.email")
            n = len(m.email_body.split())
            if not 80 <= n <= 220:
                errs.append(f"{m.contact}.email_body is {n} words; target 120-180")
    return errs


def outreach(app: Path) -> dict:
    o = Outreach.model_validate(load_json(app / "outreach.json"))
    errs = lint(o)
    bank = load_bank()
    meta = load_json(app / "meta.json", {})
    md = [f"# Outreach: {meta.get('role', '')} at {meta.get('company', '')}", "",
          "Copy, personalize if you like, and send yourself. Mark each send in the tracker.", ""]
    for m in o.messages:
        md += [f"## {m.contact}", "", f"**LinkedIn note** ({len(m.linkedin_note)}/300 chars)", "", m.linkedin_note, ""]
        if m.email_body:
            md += [f"**Cold email** (address is an unverified pattern guess; see recruiters.md)", "",
                   f"Subject: {m.email_subject}", "", m.email_body, ""]
    md += ["## Cover letter", "", o.cover_letter.greeting, "", *[p + "\n" for p in o.cover_letter.paragraphs],
           o.cover_letter.closing, bank.profile.name, ""]
    (app / "outreach.md").write_text("\n".join(md), encoding="utf-8")

    # cover letter PDF in the resume's visual style
    base = resume_basename(app, bank).replace("_Resume_", "_CoverLetter_", 1)
    p = bank.profile
    contact = " \\enspace|\\enspace ".join([*(tex(x) for x in (p.location, p.phone) if x),
                                               rf"\href{{mailto:{p.email}}}{{{tex(p.email)}}}"])
    tex_src = _env().get_template("cover_letter.tex.j2").render(
        p=p, contact_line=contact, date=today_long(), company=meta.get("company", ""), role=meta.get("role", ""),
        cl=o.cover_letter)
    tex_path = app / f"{base}.tex"
    tex_path.write_text(tex_src, encoding="utf-8")
    ok, err = compile_tex(tex_path)
    res = {"lint_errors": errs, "outreach_md": rel(app / "outreach.md"),
           "cover_letter_pdf": rel(tex_path.with_suffix(".pdf")) if ok else None, "latex_error": err}
    (app / ".build").mkdir(exist_ok=True)
    dump_json(res, app / ".build" / "outreach.json")
    return res


def today_long() -> str:
    import datetime as dt
    d = dt.date.today()
    return f"{d.strftime('%B')} {d.day}, {d.year}"



# ------------------------------------------------------------------ follow-ups
class FollowupMessage(BaseModel):
    contact: str
    channel: Literal["linkedin", "email"]
    subject: str = ""
    text: str


class Followup(BaseModel):
    messages: list[FollowupMessage] = Field(min_length=1)


def followup(app: Path) -> dict:
    f = Followup.model_validate(load_json(app / "followup.json"))
    errs = []
    for m in f.messages:
        errs += lint_text(m.subject + " " + m.text, f"{m.contact}.{m.channel}")
        if m.channel == "linkedin" and len(m.text) > 300:
            errs.append(f"{m.contact}.linkedin is {len(m.text)} chars (max 300)")
        if m.channel == "email" and not 40 <= len(m.text.split()) <= 130:
            errs.append(f"{m.contact}.email is {len(m.text.split())} words; a follow-up should be 50-110")
    meta = load_json(app / "meta.json", {})
    md = [f"# Follow-up: {meta.get('role', '')} at {meta.get('company', '')}", "", f"_Drafted {today()}. Send it yourself, then mark it sent._", ""]
    for m in f.messages:
        md += [f"## {m.contact} ({m.channel})", ""] + ([f"Subject: {m.subject}", ""] if m.subject else []) + [m.text, ""]
    (app / "followup.md").write_text("\n".join(md), encoding="utf-8")
    return {"lint_errors": errs, "followup_md": rel(app / "followup.md")}
