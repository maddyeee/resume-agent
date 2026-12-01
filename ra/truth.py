"""Truth gate: every claim in content.yaml must trace to the person's bank.

For each job and project on the resume, checked against that item's own bank record:
- numbers (and quantity words such as "doubled") must appear in the item's facts;
- a known name (anything in a tech list anywhere in the bank, the shared synonym list, an enabled field pack)
  must be backed by this item, so a tool cannot move from one job to another;
- a keyword of the posting that names a tool, language, standard, method or certification must be backed too;
- any other word that is not ordinary English, or is capitalised in the middle of a line, must appear in the
  item's record. This is what makes the gate work in any field without a vocabulary for that field.
The summary and the skills rows may use whatever the bank backs anywhere. Never-use terms never appear.

Only the person can make something true: they add it to the bank (one click in the web UI). A skill never
edits the bank to make a resume pass. This is separate from the ATS score: a resume that fails here is not
sendable, whatever it scores.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .bank import Bank
from .schemas import Content, JDKeywords
from .textmatch import TRUTH_CATEGORIES, contains, extract_numbers, normalize, quantity_words, term_regex, vocab
from .util import config
from .words import PLAIN_ABBREVIATIONS, is_common

GATED = {"language", "tool", "standard", "protocol", "methodology", "certification"}     # posting keyword categories
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#./&'_-]*")
_SPLIT = re.compile(r"[-/&_]")
_LATIN = {"eg", "ie", "etc", "vs", "aka"}


@dataclass
class Violation:
    where: str
    kind: str
    detail: str
    term: str = ""          # the word in question, when adding it to the bank item would settle the violation

    def as_dict(self):
        return asdict(self)


class _Gate:
    """What is known when one resume is checked: the vocabulary, the person's own terms, and the posting."""

    def __init__(self, bank: Bank, jd: JDKeywords | None, jd_text: str):
        self.v = vocab()
        self.bank = bank
        self.own = {t: "tool" for it in bank.items.values() for t in [*it.tech, *it.tech_unverified]}
        self.own |= {t: "tool" for t in bank.unplaced}            # on their resume, tied to no job yet: not usable until placed
        self.keywords = [[k.term, *k.aliases] for k in (jd.keywords if jd else []) if k.category in GATED]
        self.jd_words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z'-]+", normalize(jd_text))}
        self._mask = tuple(self.own) + tuple(f for forms in self.keywords for f in forms)

    def numbers(self, text: str) -> set[str]:
        return extract_numbers(self.v.mask_terms(text, self._mask))

    def in_record(self, name: str, record: str) -> bool:
        return contains(name, record) or any(contains(f, record) for f in self.v.forms(name) if f != name)

    def _keyword_backed(self, matched: str, record: str) -> bool:
        """In the record as written (or under another name for the same thing), or every distinctive word of it is."""
        if self.in_record(matched, record):
            return True
        distinctive = [w for w in _SPLIT.split(matched.replace(" ", "-")) if w and not (w.islower() and is_common(w))]
        return bool(distinctive) and all(self.in_record(w, record) for w in distinctive)

    def _word_ok(self, tok: str, first: bool, record: str) -> bool:
        if not re.search(r"[A-Za-z]", tok) or tok in PLAIN_ABBREVIATIONS or tok.replace(".", "").lower() in _LATIN:
            return True
        if tok.isalpha() and tok.islower():                                   # an ordinary-looking word
            return is_common(tok) or tok in self.jd_words or self.in_record(tok, record)
        if first and tok.isalpha() and tok[1:].islower():                     # capitalised because it starts the line
            return is_common(tok) or self.in_record(tok, record)
        return self.in_record(tok, record)                                    # a name: capitals, digits or symbols

    def unbacked_words(self, work: str, record: str) -> list[str]:
        out: list[str] = []
        for m in _TOKEN.finditer(work):
            tok = m.group(0).rstrip(".,'-/&_")
            if tok.endswith("'s"):
                tok = tok[:-2]
            if not tok or re.fullmatch(r"\$?\d[\d,.]*(?:st|nd|rd|th|[%xXkKMBsp+])?", tok):
                continue
            before = work[: m.start()].rstrip()
            first = not before or before[-1] in ".;:!?("
            if self._word_ok(tok, first, record):
                continue
            parts = [p for p in _SPLIT.split(tok) if p]
            if len(parts) > 1 and all(self._word_ok(p, first and i == 0, record) for i, p in enumerate(parts)):
                continue
            if tok not in out:
                out.append(tok)
        return out

    def text(self, text: str, where: str, tech: set[str], nums: set[str], record: str, quantities: set[str],
             words: bool = True) -> list[Violation]:
        out: list[Violation] = []
        work = normalize(text)

        def blank(matched: str) -> None:
            nonlocal work
            work = term_regex(matched).sub(lambda m: " " * len(m.group(0)), work)

        # 1. names the vocabulary or the bank knows: this item must back them
        for canon, _cat, matched in self.v.scan(work, TRUTH_CATEGORIES, self.own):
            if canon not in tech and not self.in_record(matched, record):
                out.append(Violation(where, "tech", f"names '{matched}', which this item's bank entry doesn't back", matched))
            blank(matched)
        # 2. keywords of this posting that name a tool, language, standard, method or certification
        for forms in self.keywords:
            for f in sorted(forms, key=len, reverse=True):
                m = term_regex(f).search(work)
                if m:
                    matched = m.group(0)
                    if not self._keyword_backed(matched, record):
                        out.append(Violation(where, "tech", f"names '{matched}' (asked for by the posting), which this item's "
                                                            "bank entry doesn't back", matched))
                    blank(matched)
        # 3. numbers and quantity words
        for n in sorted(self.numbers(text) - nums):
            out.append(Violation(where, "number", f"number '{n}' does not appear in this item's bank facts"))
        for q in sorted(quantity_words(text) - quantities):
            out.append(Violation(where, "number", f"'{q}' states a quantity that this item's bank facts don't"))
        # 4. everything else that is not ordinary English
        if words:
            for w in self.unbacked_words(work, record):
                out.append(Violation(where, "unbacked", f"'{w}' is not in this item's bank entry (if it is true, add it there)", w))
        return out


def _years(*texts: str) -> set[str]:
    return set(re.findall(r"\b(?:19|20)\d{2}\b", " ".join(texts)))


def check(content: Content, bank: Bank, jd: JDKeywords | None = None, jd_text: str = "") -> list[Violation]:
    out: list[Violation] = []
    v = vocab()
    gate = _Gate(bank, jd, jd_text)
    allow_planned = bool(config().get("allow_planned_projects", False))

    # never-use terms anywhere
    blobs = {"summary": content.summary}
    for sec in ("experience", "projects"):
        for r in getattr(content, sec):
            blobs[f"{sec}[{r.id}]"] = " ".join([r.title or "", *r.bullets])
    for g in content.skills:
        blobs[f"skills[{g.label}]"] = g.label + " " + " ".join(g.items)
    for where, text in blobs.items():
        for term in bank.excluded_terms:
            if contains(term, text):
                out.append(Violation(where, "excluded", f"uses a never-use term '{term}' (bank/excluded.md)"))
        for term in bank.declined_terms:
            if contains(term, text):
                out.append(Violation(where, "declined", f"uses '{term}', which you said you have no experience with"))

    # per-item bullets
    profile = bank.profile_record()
    for sec in ("experience", "projects"):
        for r in getattr(content, sec):
            if r.id not in bank.items:
                out.append(Violation(f"{sec}[{r.id}]", "unknown_item", "id not in bank"))
                continue
            it = bank.items[r.id]
            if it.status == "planned" and not allow_planned:
                out.append(Violation(f"{sec}[{r.id}]", "planned", "planned project (allow_planned_projects is false)"))
            if sec == "experience" and r.title and r.title not in [it.title, *it.title_variants]:
                out.append(Violation(f"{sec}[{r.id}].title", "title", f"'{r.title}' is not the bank title or a title_variant"))
            tech = bank.usable_tech(r.id)
            own_words = " ".join([*(f.text for f in it.usable_facts()), *it.bullets])
            nums = gate.numbers(own_words) | _years(it.start, it.end, it.date_label)
            record = bank.record_text(r.id) + " " + profile
            quantities = quantity_words(own_words)
            if sec == "projects" and r.title:
                out += gate.text(r.title, f"{sec}[{r.id}].title", tech, nums, record, quantities, words=False)
            for i, b in enumerate(r.bullets):
                out += gate.text(b, f"{sec}[{r.id}].bullets[{i}]", tech, nums, record, quantities)

    # summary: anything the bank backs anywhere, plus the title being applied for
    all_tech = bank.all_usable_tech()
    everything = " ".join([profile, *(bank.record_text(i) for i in bank.items), jd.title_core if jd else "", jd.title if jd else ""])
    all_own = " ".join([bank.profile_text(), *(f.text for it in bank.items.values() for f in it.usable_facts()),
                        *(b for it in bank.items.values() for b in it.bullets)])
    all_nums = gate.numbers(all_own) | _years(everything) | extract_numbers(str(bank.profile.years_experience))
    out += gate.text(content.summary, "summary", all_tech, all_nums, everything, quantity_words(all_own))

    # skills: each item must be backed somewhere in the bank
    raw_tech = {normalize(t).lower() for it in bank.items.values() for t in it.tech}

    def backed(s: str) -> bool:
        if v.canon(s) in all_tech or normalize(s).lower() in raw_tech:      # whole term, e.g. 'C/C++'
            return True
        if bank.is_credential(s):                                          # a licence or degree the profile holds
            return True
        hits = v.scan(s)                                                   # composite, e.g. 'REST/GraphQL'
        if hits:
            return all(c in all_tech for c, _cat, _m in hits)
        parts = [p.strip() for p in normalize(s).split("/") if p.strip()]
        if all(v.canon(p) in all_tech or p.lower() in raw_tech for p in parts):
            return True
        if any(contains(s, bank.usable_text(i)) for i in bank.items):      # named in the person's own facts or bullets
            return True
        plain = s[:1].lower() + s[1:] if " " in s.strip() else s           # "Precepting new nurses": ordinary words, any form
        return bool(bank.where_worded(plain))

    for g in content.skills:
        for s in g.items:
            if not backed(s):
                out.append(Violation(f"skills[{g.label}]", "skill", f"'{s}' is not backed by any bank item", s))

    # education selections
    pools = {e.id: e.coursework_pool for e in bank.profile.education}
    for eid, courses in content.coursework.items():
        for c in courses:
            if c not in pools.get(eid, []):
                out.append(Violation(f"coursework[{eid}]", "coursework", f"'{c}' not in coursework_pool"))
    for n in content.education_notes:
        if n not in bank.items or not bank.items[n].compact_line:
            out.append(Violation("education_notes", "note", f"'{n}' has no compact_line"))
    return out
