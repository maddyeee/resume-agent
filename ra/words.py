"""Is this an ordinary English word?

The check on a resume line asks, for every word, "is this just English, or is it the name of something?".
Ordinary words are free to use. Names (tools, products, standards, organisations) must come from the person's
bank. This module answers the first half from two word lists in ra/vocab/: english.txt (Webster's Second,
1934, copyright lapsed) and modern.txt (everyday workplace words that list is too old to have).
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

VOCAB_DIR = Path(__file__).with_name("vocab")
_PREFIXES = ("re", "un", "non", "pre", "post", "co", "multi", "cross", "sub", "over", "under", "micro", "macro",
             "auto", "inter", "intra", "self", "out", "up", "de", "mis", "anti", "semi", "mid", "bi", "tri")
# Abbreviations so common in any workplace that they name nothing in particular.
PLAIN_ABBREVIATIONS = frozenset("""
    KPI KPIs ROI OKR OKRs SLA SLAs B2B B2C D2C CEO CFO CTO COO CMO CIO VP SVP EVP HR PR IT QA R&D P&L
    US USA UK EU EMEA APAC LATAM NA GPA PhD MBA MS BS BA MA Q1 Q2 Q3 Q4 FY YoY MoM WoW QoQ H1 H2 SMB SME NGO
    FAQ ID TV AM PM PST EST CST UTC GMT ETA TBD FTE HQ LLC Inc Co Ltd Jr Sr Mr Ms Dr St vs etc
    January February March April May June July August September October November December
    Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec Monday Tuesday Wednesday Thursday Friday Saturday Sunday
    English I API APIs UI UX URL URLs PDF PDFs CSV
""".split())


@functools.lru_cache(maxsize=1)
def _words() -> frozenset[str]:
    out: set[str] = set()
    for name in ("english.txt", "modern.txt"):
        p = VOCAB_DIR / name
        if p.exists():
            out |= {ln.strip().lower() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")}
    return frozenset(out)


def in_dictionary(word: str) -> bool:
    """Exactly this word (lowercased) is in the lists; no endings are tried."""
    return word.lower() in _words()


def _bases(w: str):
    """Likely base forms of an inflected word: managed -> manage, shipped -> ship, studies -> study."""
    if w.endswith("'s") or w.endswith("’s"):
        yield w[:-2]
    for end, repl in (("ies", "y"), ("ied", "y"), ("ily", "y"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("ing", ""),
                      ("ing", "e"), ("ly", ""), ("er", ""), ("er", "e"), ("est", ""), ("est", "e"), ("ers", ""), ("ers", "e"),
                      ("ment", ""), ("ments", ""), ("ness", ""), ("able", ""), ("able", "e"), ("ally", ""), ("ally", "al"),
                      ("ization", "ize"), ("izations", "ize"), ("isation", "ise"), ("ized", "ize"), ("izing", "ize"),
                      ("izes", "ize"), ("ize", ""), ("ize", "e"), ("ise", ""), ("ional", "ion"), ("ions", "ion"),
                      ("ities", "ity"), ("ors", "or"), ("ful", ""), ("less", "")):
        if w.endswith(end) and len(w) - len(end) >= 2:
            base = w[: len(w) - len(end)] + repl
            yield base
            if len(base) >= 3 and base[-1] == base[-2]:        # shipped -> shipp -> ship
                yield base[:-1]


@functools.lru_cache(maxsize=50000)
def is_common(word: str) -> bool:
    """An ordinary English word, in any of its usual forms (plural, past tense, re-/un-/multi- and so on)."""
    w = re.sub(r"[^a-z'’]", "", word.lower())
    if len(w) <= 1:
        return w in ("a", "i") or not w
    words = _words()
    if w in words:
        return True
    seen = {w}
    frontier = [w]
    for _depth in range(2):                                    # two rounds: "prioritizations" -> "prioritization" -> "prioritize"
        nxt = []
        for x in frontier:
            for b in _bases(x):
                if b in words:
                    return True
                if b not in seen and len(b) >= 3:
                    seen.add(b)
                    nxt.append(b)
        frontier = nxt
    for pre in _PREFIXES:
        if w.startswith(pre) and len(w) - len(pre) >= 3:
            rest = w[len(pre):]
            if rest in words or any(b in words for b in _bases(rest)):
                return True
    return False
