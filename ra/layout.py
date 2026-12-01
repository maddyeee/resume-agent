"""Order and names of the resume's sections.

One setting (config: resume.layout, resume.sections, resume.headings) read by everything that used to hard-code
the order: the LaTeX template, the parser that reads a hand-edited .tex back, the scorer, the page measurer.
"""
from __future__ import annotations

from .textmatch import normalize
from .util import config

KEYS = ("summary", "education", "certifications", "experience", "projects", "skills")
HEADINGS = {"summary": "SUMMARY", "education": "EDUCATION", "certifications": "LICENSES & CERTIFICATIONS",
            "experience": "EXPERIENCE", "projects": "PROJECTS", "skills": "SKILLS"}
# Projects and certifications are printed only when the person has any.
PRESETS = {
    "student": ["summary", "education", "certifications", "experience", "projects", "skills"],        # studying or just graduated
    "experienced": ["summary", "experience", "projects", "education", "certifications", "skills"],    # work to lead with
}
_ALSO = {"certifications": "certifications", "licenses and certifications": "certifications", "licenses": "certifications",
         "technical skills": "skills", "work experience": "experience", "professional experience": "experience",
         "profile": "summary", "professional summary": "summary", "selected projects": "projects"}


def _cfg() -> dict:
    return dict(config().get("resume") or {})


def order() -> list[str]:
    """Section keys, top to bottom. An explicit list wins over the preset; unknown or repeated keys are dropped."""
    c = _cfg()
    wanted = c.get("sections") or PRESETS.get(str(c.get("layout", "student")), PRESETS["student"])
    seen: list[str] = []
    for k in wanted:
        if k in KEYS and k not in seen:
            seen.append(k)
    return seen + [k for k in PRESETS["student"] if k not in seen]       # every section has a place


def heading(key: str) -> str:
    return str((_cfg().get("headings") or {}).get(key) or HEADINGS[key]).upper()


def _shown(has_projects: bool, has_certifications: bool) -> list[str]:
    return [k for k in order() if (k != "projects" or has_projects) and (k != "certifications" or has_certifications)]


def headings(has_projects: bool = True, has_certifications: bool = False) -> list[str]:
    return [heading(k) for k in _shown(has_projects, has_certifications)]


def key_of(text: str) -> str | None:
    """Which section a heading on the page is ('TECHNICAL SKILLS' -> 'skills'), or None."""
    t = normalize(text).lower()
    for k in KEYS:
        if t in (heading(k).lower(), HEADINGS[k].lower()):
            return k
    return _ALSO.get(t)


def sections(has_projects: bool = True, has_certifications: bool = False) -> list[dict]:
    """For the template: [{'key': 'summary', 'heading': 'SUMMARY'}, ...] in page order."""
    return [{"key": k, "heading": heading(k)} for k in _shown(has_projects, has_certifications)]
