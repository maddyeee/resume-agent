"""Load the candidate bank and answer 'is X backed?' questions about it."""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field

from .schemas import Item, Profile
from .textmatch import contains, normalize, vocab
from .words import is_common
from .util import BANK, load_json, load_yaml


@dataclass
class Bank:
    profile: Profile
    items: dict[str, Item]
    excluded_terms: list[str]
    declined_terms: list[str]
    rules: str = ""                        # bank/rules.md: the person's own standing instructions
    unplaced: list[str] = field(default_factory=list)   # skills their resume lists that are tied to no job or project yet
    _tech_cache: dict = field(default_factory=dict, repr=False)

    # ---- per-item views
    def usable_tech(self, item_id: str) -> set[str]:
        """Canonical names of tools/methods an item may name: its tech list plus terms in its usable facts."""
        if item_id in self._tech_cache:
            return self._tech_cache[item_id]
        it = self.items[item_id]
        v = vocab()
        out = {v.canon(t) for t in it.tech}
        facts_text = " ".join(f.text for f in it.usable_facts())
        for canon, _cat, _m in v.scan(facts_text):
            out.add(canon)
        self._tech_cache[item_id] = out
        return out

    def usable_text(self, item_id: str) -> str:
        it = self.items[item_id]
        return " ".join([it.title, *it.tech, *(f.text for f in it.usable_facts()), *it.bullets])

    def record_text(self, item_id: str) -> str:
        """Everything the bank says about one item, in the person's own words. A name on the resume must be here."""
        it = self.items[item_id]
        return " ".join([it.title, *it.title_variants, it.org, it.location, it.start, it.end, it.date_label, it.compact_line,
                         *it.tech, *(f.text for f in it.usable_facts()), *it.bullets])

    def profile_record(self) -> str:
        p = self.profile
        edu = [x for e in p.education for x in (e.degree, e.field, e.school, e.location, *e.coursework_pool)]
        certs = [x for c in p.certifications for x in (c.name, c.issuer)]
        return " ".join([p.name, p.location, *p.target_roles, *edu, *certs, *(f.text for f in p.facts if f.usable)])

    # ---- credentials: a degree, a field of study, a licence or a certification the profile holds
    def credentials(self) -> list[str]:
        p = self.profile
        return [x for e in p.education for x in (e.degree, e.field) if x] + [c.name for c in p.certifications if c.name]

    def is_credential(self, term: str, aliases: list[str] | None = None) -> bool:
        """"BLS" against "BLS", "Registered Nurse (RN) license" against "Registered Nurse (RN)", "BSN" against
        "Bachelor of Science in Nursing (BSN)": one contains the other, or they share an abbreviation."""
        forms = [normalize(term), *(normalize(a) for a in (aliases or [])), *vocab().forms(term)]
        short = lambda s: set(re.findall(r"(?<![A-Za-z])[A-Z][A-Z0-9&]{1,6}(?![a-z])", s))
        for held in self.credentials():
            for f in forms:
                if contains(f, held) or contains(held, f) or (short(f) & short(held)):
                    return True
        return False

    # ---- plain wording: a phrase made only of ordinary words needs no entry of its own, only a fact that says it
    def where_worded(self, term: str) -> list[str]:
        """Items where one usable fact or bullet contains the content words of `term` ("document care" in
        "Document assessments, medications and care plans in Epic"). Names, tools and abbreviations never qualify."""
        from .score import _stem
        words = re.findall(r"[A-Za-z']+", normalize(term))
        if not words or any(not w.islower() or not is_common(w) for w in words) or len(words) != len(normalize(term).replace("-", " ").split()):
            return []
        stop = {"a", "an", "the", "of", "in", "and", "or", "to", "for", "with", "on", "at", "by", "as"}
        need = {_stem(w) for w in words if w not in stop}
        if not need:
            return []
        allowed_misses = 1 if len(need) >= 3 else 0
        hits = []
        for iid, it in self.items.items():
            for line in [*(f.text for f in it.usable_facts()), *it.bullets]:
                have = {_stem(w.lower()) for w in re.findall(r"[A-Za-z']+", normalize(line))}
                if len(need - have) <= allowed_misses:
                    hits.append(iid)
                    break
        return hits

    def unverified_text(self, item_id: str) -> list[tuple[str, str]]:
        """[(kind, text)] for unverified facts and tech_unverified entries."""
        it = self.items[item_id]
        return [("fact", f.text) for f in it.facts if not f.usable] + [("tech", t) for t in it.tech_unverified]

    # ---- whole-bank views
    def all_usable_tech(self) -> set[str]:
        out: set[str] = set()
        for iid in self.items:
            out |= self.usable_tech(iid)
        return out

    def profile_text(self) -> str:
        return " ".join(f.text for f in self.profile.facts if f.usable)

    def where_usable(self, term: str, aliases: list[str] | None = None) -> list[str]:
        """Item ids where `term` (or an alias) is backed by tech or usable facts."""
        v = vocab()
        forms = {normalize(term), *(normalize(a) for a in (aliases or [])), *v.forms(term)}
        canon = v.canon(term)
        hits = []
        for iid in self.items:
            if canon in self.usable_tech(iid) or any(contains(f, self.usable_text(iid)) for f in forms):
                hits.append(iid)
        return hits

    def where_unverified(self, term: str, aliases: list[str] | None = None) -> list[tuple[str, str, str]]:
        """[(item_id, kind, text)] where the term only appears in unverified facts/tech."""
        v = vocab()
        forms = {normalize(term), *(normalize(a) for a in (aliases or [])), *v.forms(term)}
        out = []
        for iid in self.items:
            for kind, text in self.unverified_text(iid):
                if any(contains(f, text) for f in forms):
                    out.append((iid, kind, text))
        return out

    def is_excluded(self, term: str, aliases: list[str] | None = None) -> bool:
        forms = [term, *(aliases or [])]
        return any(normalize(f).lower() == normalize(x).lower() for f in forms for x in self.excluded_terms)

    def is_declined(self, term: str, aliases: list[str] | None = None) -> bool:
        forms = [term, *(aliases or [])]
        return any(normalize(f).lower() == normalize(x).lower() for f in forms for x in self.declined_terms)

    def answered_terms(self) -> dict[str, list[str]]:
        """What the user has already settled, so a posting never has to ask it again:
        'no' = terms they said they have no experience with; 'yes' = terms the bank can show."""
        shown = sorted({str(t) for it in self.items.values() for t in it.tech}, key=str.lower)
        return {"no": list(self.declined_terms), "yes": shown}

    def is_answered(self, term: str) -> bool:
        t = normalize(term).lower()
        known = self.answered_terms()
        return bool(t) and any(t == normalize(x).lower() for x in [*known["no"], *known["yes"]])

    def backing(self, term: str, aliases: list[str] | None = None, category: str = "") -> list[str]:
        """Where the bank backs a posting keyword: item ids, or ["your credentials"]. Empty when it does not.
        A tool, language, standard, method or certification must be named; other phrases may be backed by wording."""
        items = self.where_usable(term, aliases)
        if items:
            return items
        if self.is_credential(term, aliases):
            return ["your credentials"]
        if category not in ("tool", "language", "standard", "methodology", "certification") and not self.is_declined(term, aliases):
            return self.where_worded(term)
        return []

    def status_of(self, term: str, aliases: list[str] | None = None, category: str = "") -> str:
        """excluded | verified | unverified | declined | missing. One definition for scorer, fit check, and radar."""
        if self.is_excluded(term, aliases):
            return "excluded"
        if self.backing(term, aliases, category):
            return "verified"
        if self.where_unverified(term, aliases):
            return "unverified"
        if self.is_declined(term, aliases):
            return "declined"
        return "missing"


def _parse_terms_section(md: str, header: str) -> list[str]:
    m = re.search(rf"^## {re.escape(header)}\s*$(.*?)(?=^## |\Z)", md, flags=re.M | re.S)
    if not m:
        return []
    return [ln[2:].strip() for ln in m.group(1).splitlines() if ln.startswith("- ") and ln[2:].strip()]


@functools.lru_cache(maxsize=1)
def _load_cached(stamp: tuple) -> Bank:
    profile = Profile.model_validate(dict(load_yaml(BANK / "profile.yaml")))
    items: dict[str, Item] = {}
    for sub in ("experience", "projects"):
        for p in sorted((BANK / sub).glob("*.yaml")):
            it = Item.model_validate(_plain(load_yaml(p)))
            if it.id in items:
                raise SystemExit(f"duplicate bank id {it.id} in {p}")
            items[it.id] = it
    excl_md = (BANK / "excluded.md").read_text(encoding="utf-8") if (BANK / "excluded.md").exists() else ""
    declined = []
    if (BANK / "declined.yaml").exists():
        declined = list(load_yaml(BANK / "declined.yaml") or [])
    rules = (BANK / "rules.md").read_text(encoding="utf-8").strip() if (BANK / "rules.md").exists() else ""
    listed = load_json(BANK / "_import" / "unplaced_skills.json", {}) or {}
    unplaced = [str(s.get("skill", "")).strip() for s in listed.get("skills", []) if str(s.get("skill", "")).strip()]
    return Bank(profile, items, _parse_terms_section(excl_md, "Terms"), [str(d) for d in declined], rules, unplaced)


def _plain(obj):
    """ruamel CommentedMap/Seq -> plain dict/list for pydantic."""
    if hasattr(obj, "items"):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def load_bank() -> Bank:
    """Cached on file mtimes so long-running processes (the web server) see edits."""
    files = sorted(BANK.rglob("*.yaml")) + [BANK / "excluded.md", BANK / "rules.md", BANK / "_import" / "unplaced_skills.json"]
    stamp = tuple((str(p), p.stat().st_mtime_ns) for p in files if p.exists())
    return _load_cached(stamp)


def has_bank() -> bool:
    """False until the person has been through setup: there is nothing to tailor from yet."""
    return (BANK / "profile.yaml").exists()


def item_path(item_id: str):
    for sub in ("experience", "projects"):
        p = BANK / sub / f"{item_id}.yaml"
        if p.exists():
            return p
    raise KeyError(item_id)
