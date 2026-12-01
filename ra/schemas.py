"""Pydantic models for the bank, the tailor's content.yaml, and the JD analysis files."""
from __future__ import annotations

import re
import unicodedata
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

# confirmed: the person said so.  consistent: appears repeatedly in their own material.
# imported: read from the resume they uploaded.  unverified: held back until they accept it.
Confidence = Literal["confirmed", "consistent", "imported", "unverified"]
USABLE = ("confirmed", "consistent", "imported")

Level = Literal["HS", "Certificate", "Associate", "Bachelor", "Master", "Doctorate"]
_LEVEL_NAMES = {"hs": "HS", "high school": "HS", "ged": "HS", "certificate": "Certificate", "bootcamp": "Certificate",
                "as": "Associate", "aa": "Associate", "associate": "Associate", "associates": "Associate",
                "bs": "Bachelor", "ba": "Bachelor", "be": "Bachelor", "btech": "Bachelor", "bsc": "Bachelor",
                "bachelor": "Bachelor", "bachelors": "Bachelor", "ms": "Master", "ma": "Master", "msc": "Master",
                "mba": "Master", "meng": "Master", "mtech": "Master", "master": "Master", "masters": "Master",
                "phd": "Doctorate", "md": "Doctorate", "jd": "Doctorate", "doctorate": "Doctorate", "doctoral": "Doctorate"}


def _level(v):
    """Accept the many ways a degree level is written (B.S., Bachelor's, MS) and store one name."""
    key = str(v or "").lower().replace(".", "").replace("'", "").replace("’", "").strip()
    return _LEVEL_NAMES.get(key, v)


# ---------------------------------------------------------------- bank
class Fact(BaseModel):
    text: str
    confidence: Confidence
    source: str = ""

    @property
    def usable(self) -> bool:
        return self.confidence in USABLE


class Item(BaseModel):
    """An experience (job) or a project. `facts` are the only allowed source of numbers;
    `tech` is the only allowed source of tool/protocol/method names for bullets under this item."""
    id: str
    kind: Literal["experience", "project"]
    title: str
    title_variants: list[str] = []
    org: str = ""
    location: str = ""
    start: str = ""
    end: str = ""
    date_label: str = ""
    status: Literal["completed", "in_progress", "planned"] = "completed"
    priority: int = 5
    include_by_default: bool = True
    compact_line: str = ""
    tech: list[str] = []
    tech_unverified: list[str] = []
    facts: list[Fact] = []
    bullets: list[str] = []
    interview_risks: list[str] = []

    @field_validator("tech", "tech_unverified", "title_variants", "bullets", "interview_risks", mode="before")
    @classmethod
    def _none_to_list(cls, v):
        return v or []

    def usable_facts(self) -> list[Fact]:
        return [f for f in self.facts if f.usable]

    def dates(self) -> str:
        if self.kind == "experience":
            return f"{self.start} -- {self.end}" if self.start else self.end
        return self.date_label


class Education(BaseModel):
    id: str
    degree: str
    level: Level
    field: str
    school: str
    location: str = ""
    gpa: str = ""
    end: str
    expected: bool = False
    coursework_pool: list[str] = []

    @field_validator("level", mode="before")
    @classmethod
    def _one_name(cls, v):
        return _level(v)

    @field_validator("coursework_pool", mode="before")
    @classmethod
    def _none_to_list(cls, v):
        return v or []


class Certification(BaseModel):
    """A licence or certification: "Registered Nurse (RN)", "PMP", "AWS Certified Solutions Architect"."""
    name: str
    issuer: str = ""
    date: str = ""                        # when it was earned, as the person writes it
    expires: str = ""

    @field_validator("issuer", "date", "expires", mode="before")
    @classmethod
    def _none_to_empty(cls, v):
        return "" if v is None else str(v)


class Profile(BaseModel):
    name: str
    file_prefix: str = ""                 # start of every file name, e.g. "AlexRivera"; made from the name when empty
    location: str = ""
    phone: str = ""
    email: str
    linkedin: str = ""
    github: str = ""
    website: str = ""                     # portfolio or personal site, shown in the header when set
    years_experience: float = 0
    target_roles: list[str] = []          # the kinds of jobs this person applies for, in their words
    resources: str = ""                   # tools and access they have for building projects (licences, cloud credits, labs)
    facts: list[Fact] = []
    education: list[Education] = []
    certifications: list[Certification] = []     # licences and certifications; printed in their own section

    @field_validator("target_roles", "facts", "education", "certifications", mode="before")
    @classmethod
    def _none_to_list(cls, v):
        return v or []

    @model_validator(mode="after")
    def _prefix(self):
        if not self.file_prefix.strip():
            plain = unicodedata.normalize("NFKD", self.name).encode("ascii", "ignore").decode()      # José -> Jose
            words = [w for w in plain.split() if len(re.sub(r"[^A-Za-z0-9]", "", w)) > 1]             # a lone initial is left out
            parts = [x for w in words for x in re.findall(r"[A-Za-z0-9]+", w)]                        # Mary-Jane O'Neil -> Mary Jane O Neil
            self.file_prefix = "".join(x[:1].upper() + x[1:] for x in parts) or "Resume"
        return self


# ---------------------------------------------------------------- tailor output
class ContentEntry(BaseModel):
    id: str
    title: Optional[str] = None          # experience: must be the bank title or a title_variant
    show_context: bool = True            # projects: show the bank `org` context after the title
    bullets: list[str] = Field(min_length=1)


class SkillGroup(BaseModel):
    label: str
    items: list[str] = Field(min_length=1)


class Content(BaseModel):
    summary: str
    coursework: dict[str, list[str]] = {}   # education id -> subset of its coursework_pool
    education_notes: list[str] = []         # item ids whose compact_line goes under the first degree
    experience: list[ContentEntry]
    projects: list[ContentEntry] = []
    skills: list[SkillGroup]


# ---------------------------------------------------------------- JD analysis
Importance = Literal["required", "preferred", "nice"]
KwCategory = Literal["language", "tool", "standard", "methodology", "domain", "soft", "certification", "other"]
_CATEGORY_NAMES = {"protocol": "standard", "framework": "tool", "library": "tool", "platform": "tool", "method": "methodology",
                   "skill": "other", "regulation": "standard"}


class Keyword(BaseModel):
    term: str                         # the JD's exact wording (exact form scores full credit)
    aliases: list[str] = []
    importance: Importance
    category: KwCategory = "other"
    source: Literal["llm", "sweep"] = "llm"
    jd_count: int = 0
    same_as: str = ""                 # a term the user already settled that means the same thing (see `ra answered`)

    @field_validator("aliases", mode="before")
    @classmethod
    def _no_aliases(cls, v):
        return v or []

    @field_validator("category", mode="before")
    @classmethod
    def _known_category(cls, v):
        v = str(v or "other").lower().strip()
        v = _CATEGORY_NAMES.get(v, v)
        return v if v in ("language", "tool", "standard", "methodology", "domain", "soft", "certification") else "other"

    @field_validator("same_as", mode="before")
    @classmethod
    def _no_link(cls, v):
        return v or ""


class EducationReq(BaseModel):
    degree_levels: list[Level] = []   # acceptable levels; min is enforced

    @field_validator("degree_levels", mode="before")
    @classmethod
    def _one_name(cls, v):
        return [_level(x) for x in (v or [])]

    @field_validator("fields", mode="before")
    @classmethod
    def _none_to_list(cls, v):
        return v or []
    fields: list[str] = []
    grad_window_start: Optional[str] = None    # YYYY-MM
    grad_window_end: Optional[str] = None


class JDKeywords(BaseModel):
    company: str
    title: str
    title_core: str                   # normalized title to mirror in the summary, e.g. "Backend Engineer"
    req_id: str = ""
    location: str = ""
    team: str = ""
    keywords: list[Keyword]
    responsibilities: list[str] = []  # 5-12 short phrases
    education: EducationReq = EducationReq()
    years_experience_min: Optional[float] = None
    blockers: list[str] = []          # citizenship/clearance/grad-date issues
    posting_rules: list[str] = []     # e.g. "no AI-generated applications"

    @field_validator("req_id", "location", "team", mode="before")
    @classmethod
    def _unknown_is_empty(cls, v):       # a posting with no req ID or location is normal; `null` means "not stated"
        return v or ""

    @field_validator("responsibilities", "blockers", "posting_rules", mode="before")
    @classmethod
    def _none_is_empty_list(cls, v):
        return v or []
