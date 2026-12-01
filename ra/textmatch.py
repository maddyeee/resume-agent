"""Term matching, vocabulary, and number extraction.

Every component that asks "does this text mention X?" goes through here, so the scorer, the truth
gate, and the gap check all agree on what counts as a match.

The vocabulary is data, in three layers that are merged on load:
  ra/vocab/common.txt        names that mean the same thing in any field (K8s = Kubernetes)
  ra/vocab/packs/<name>.txt  a field's own vocabulary, switched on in config (vocab.packs)
  bank/vocab.txt             same-thing pairs this person confirmed
It only ever says which names are one thing. Whether a resume may use a name is decided against the person's
bank, in ra/truth.py.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import util, words

VOCAB_DIR = Path(__file__).with_name("vocab")
TRUTH_CATEGORIES = {"tool", "lang", "proto", "std", "method", "cert"}
SWEEP_CATEGORIES = TRUTH_CATEGORIES | {"domain"}

_SPELLED = {
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}
_SCALE = {"k": 1e3, "K": 1e3, "M": 1e6, "B": 1e9, "thousand": 1e3, "million": 1e6, "billion": 1e9}

# A standalone number: not glued to letters on the left (S3, EC2, B2B are identifiers, not claims).
# On the right it may carry a scale (5k, $1.2M, 3 million) or a multiplier sign (10x) but no other letters (45nm).
_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d[\d,]*(?:\.\d+)?)"
    r"(?:\s?[xX×](?![A-Za-z0-9])|([kKMB])(?![A-Za-z])|\s(thousand|million|billion)\b|(?![A-Za-z0-9]))"
)
# Words that state a quantity without a digit. A resume may use one only if the item's facts do.
_QUANTITY = {
    "double": r"doubl(?:e|ed|es|ing)", "triple": r"tripl(?:e|ed|es|ing)", "quadruple": r"quadrupl(?:e|ed|es|ing)",
    "halve": r"halv(?:e|ed|es|ing)", "dozens": r"dozens?", "hundreds": r"hundreds", "thousands": r"thousands",
    "millions": r"millions", "billions": r"billions", "majority": r"majority", "twofold": r"twofold|two-fold",
    "threefold": r"threefold|three-fold", "tenfold": r"tenfold|ten-fold",
}


def normalize(text: str) -> str:
    """NFKC (splits ligatures like 'ﬁ'), unify dashes/quotes, collapse whitespace."""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("–", "-").replace("—", "-").replace("−", "-")
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = t.replace("˜", "~")
    return re.sub(r"\s+", " ", t).strip()


def alnum_key(text: str) -> str:
    """Aggressive normal form for 'is this bullet present in the PDF text' checks."""
    return re.sub(r"[^a-z0-9]", "", normalize(text).lower())


def case_matters(term: str) -> bool:
    """A one-word name with a capital letter that is very short or is also an ordinary word (Go, R, Excel, React,
    Teams, Lean) is matched with its capitals, so "go-to-market" and "cross-functional teams" are left alone."""
    t = normalize(term)
    if not t or re.search(r"[\s\-/]", t) or not any(c.isupper() for c in t):
        return False
    letters = re.sub(r"[^A-Za-z]", "", t)
    return len(letters) <= 3 or words.in_dictionary(letters)


@functools.lru_cache(maxsize=8192)
def term_regex(term: str) -> re.Pattern:
    """Whole-term; spaces/hyphens interchangeable; optional plural suffix; case-insensitive unless case_matters()."""
    t = normalize(term)
    parts = re.split(r"[\s\-]+", t)
    body = r"[\s\-]?".join(re.escape(p) for p in parts if p)
    if t and t[-1].isalpha():
        body += r"(?:s|es)?"
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9+#])", 0 if case_matters(t) else re.IGNORECASE)


def count(term: str, text: str) -> int:
    return len(term_regex(term).findall(normalize(text)))


def contains(term: str, text: str) -> bool:
    return term_regex(term).search(normalize(text)) is not None


def _plain_number(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def extract_numbers(text: str) -> set[str]:
    """Every standalone number, in one written form: 5k, 5,000 and 5 thousand are all '5000'; $1.2M is '1200000'."""
    t = normalize(text)
    for word, digit in _SPELLED.items():
        t = re.sub(rf"\b{word}\b", digit, t, flags=re.IGNORECASE)
    out = set()
    for m in _NUM_RE.finditer(t):
        try:
            value = float(m.group(1).rstrip(",").replace(",", ""))
        except ValueError:
            continue
        out.add(_plain_number(value * _SCALE.get(m.group(2) or m.group(3) or "", 1)))
    return out


def quantity_words(text: str) -> set[str]:
    """'doubled', 'dozens', 'majority' and the like, as stable keys."""
    t = normalize(text).lower()
    return {key for key, rx in _QUANTITY.items() if re.search(rf"(?<![a-z]){rx}(?![a-z])", t)}


@dataclass
class Vocab:
    canonical_of: dict[str, str] = field(default_factory=dict)   # lower(alias) -> canonical
    category_of: dict[str, str] = field(default_factory=dict)    # canonical -> category
    aliases_of: dict[str, list[str]] = field(default_factory=dict)  # canonical -> [canonical, aliases...]

    def canon(self, term: str) -> str:
        return self.canonical_of.get(normalize(term).lower(), normalize(term))

    def forms(self, term: str) -> list[str]:
        c = self.canon(term)
        return self.aliases_of.get(c, [c])

    def scan(self, text: str, categories: set[str] | None = None,
             extra_terms: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
        """Find vocab terms in text, longest alias first, masking matched spans so a long name is not also
        counted as the shorter name inside it.
        Returns [(canonical, category, matched_text)]. extra_terms: {term: category} added ad hoc."""
        pairs: list[tuple[str, str, str]] = []  # (alias, canonical, category)
        for canon, forms in self.aliases_of.items():
            cat = self.category_of[canon]
            if categories is None or cat in categories:
                pairs += [(f, canon, cat) for f in forms]
        for term, cat in (extra_terms or {}).items():
            pairs.append((normalize(term), self.canon(term) if cat != "excluded" else term, cat))
        pairs.sort(key=lambda p: len(p[0]), reverse=True)
        work = normalize(text)
        found = []
        for alias, canon, cat in pairs:
            rx = term_regex(alias)
            m = rx.search(work)
            while m:
                found.append((canon, cat, m.group(0)))
                work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end():]
                m = rx.search(work)
        return found

    def mask_terms(self, text: str, extra: tuple[str, ...] | list[str] = ()) -> str:
        """Blank out every known term (so 'ISO 27001' or 'Python 3.11' never look like numeric claims)."""
        work = normalize(text)
        names = [f for forms in self.aliases_of.values() for f in forms] + [normalize(x) for x in extra if x]
        for alias in sorted(set(names), key=len, reverse=True):
            work = term_regex(alias).sub(lambda m: " " * len(m.group(0)), work)
        return work


def _read(path: Path, v: Vocab) -> None:
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].strip() if not raw.lstrip().startswith("#") else ""
        if not line or ":" not in line:
            continue
        cat, rest = line.split(":", 1)
        forms = [normalize(f) for f in rest.split("|") if f.strip()]
        if not forms:
            continue
        canon = v.canonical_of.get(forms[0].lower(), forms[0])     # a later file may add names to an earlier entry
        v.category_of.setdefault(canon, cat.strip())
        have = v.aliases_of.setdefault(canon, [canon])
        for f in forms:
            if f.lower() not in v.canonical_of:
                v.canonical_of[f.lower()] = canon
                if f not in have:
                    have.append(f)


def _sources() -> list[Path]:
    packs = (util.config().get("vocab") or {}).get("packs") or []
    return [VOCAB_DIR / "common.txt", *[VOCAB_DIR / "packs" / f"{p}.txt" for p in packs], util.BANK / "vocab.txt"]


@functools.lru_cache(maxsize=4)
def _load(stamp: tuple) -> Vocab:
    v = Vocab()
    for path, _mtime in stamp:
        _read(Path(path), v)
    return v


def vocab() -> Vocab:
    """Cached on the files' modification times, so a pack switched on in settings or a same-thing pair the person
    just confirmed is seen by the long-running web server without a restart."""
    return _load(tuple((str(p), p.stat().st_mtime_ns) for p in _sources() if p.exists()))


vocab.cache_clear = _load.cache_clear          # tests clear it between sandboxes
