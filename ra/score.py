"""Deterministic ATS score (0-100) computed on text extracted from the compiled PDF.

Why the PDF and not content.yaml: an ATS only ever sees the PDF's text layer. If a keyword is lost to a
ligature, a hyphenated line break, or bad reading order, it doesn't count, so it doesn't count here either.
"""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from . import layout
from .bank import Bank
from .schemas import Content, JDKeywords, Keyword
from .textmatch import alnum_key, contains, extract_numbers, normalize, term_regex, vocab
from .words import is_common

IMPORTANCE_W = {"required": 3.0, "preferred": 2.0, "nice": 1.0}
PLACEMENT = {"experience": 1.0, "projects": 0.75, "summary": 0.25, "education": 0.25, "certifications": 0.25, "skills": 0.0}
_SECTIONS = ("experience", "projects", "summary", "education", "certifications", "skills")
WEAK_STARTS = ("responsible", "worked on", "helped", "assisted", "participated", "involved", "tasked",
               "duties", "various", "gained", "exposure")
_STOP = set("a an and the of to for in on with by from as at or via into across using use used be is are this that "
            "will our your you we its their have has had ability strong work working including such other new".split())
_LEVEL = {"HS": 0, "Certificate": 0, "Associate": 1, "Bachelor": 2, "Master": 3, "Doctorate": 4}
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}

# Stuffing thresholds (no industry standard exists; tuned on the honest test resume, adjust after calibration)
STUFF_MAX_PER_BULLET = 2        # "UVM testbench ... UVM RAL model" is honest; a 3rd mention is not
STUFF_PER_BULLET_COST = 1.0     # points per occurrence beyond the per-bullet allowance
STUFF_MAX_TOTAL = 10            # an honest DV resume already has UVM x10
STUFF_TOTAL_COST = 0.5          # points per occurrence beyond the total allowance
STUFF_DENSITY_START = 0.20      # keyword-word share where the density penalty starts...
STUFF_DENSITY_FULL = 0.30       # ...and where it reaches its maximum
STUFF_DENSITY_MAX_PTS = 4.0


# ------------------------------------------------------------------ helpers
def keyword_weight(k: Keyword) -> float:
    """Importance weight, boosted up to 1.5x for terms the JD repeats (ATS rankers weight repetition)."""
    return IMPORTANCE_W[k.importance] * (1 + 0.25 * min(max(k.jd_count - 1, 0), 2))


def _forms(k: Keyword) -> tuple[list[str], list[str]]:
    exact = [k.term]
    alias = [a for a in dict.fromkeys([*k.aliases, *vocab().forms(k.term)]) if a.lower() != k.term.lower()]
    return exact, alias


def _spans(forms: list[str], text: str) -> list[str]:
    """All matches of any form, longest form first, non-overlapping."""
    work = normalize(text)
    found = []
    for f in sorted(forms, key=len, reverse=True):
        rx = term_regex(f)
        for m in rx.finditer(work):
            found.append(m.group(0))
        work = rx.sub(lambda m: " " * len(m.group(0)), work)
    return found


def _stem(w: str) -> str:
    """Light stemmer for phrase overlap. The only requirement is that forms of one word agree:
    translate/translated -> translat, verify/verifies/verified -> verify, debug/debugging -> debug."""
    if len(w) < 4 or not w.isalpha():
        return w
    for suf, rep in (("ies", "y"), ("ied", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3 and not (suf == "s" and w.endswith(("ss", "us", "is"))):
            w = w[: -len(suf)] + rep
            break
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiouls":      # debugg -> debug, runn -> run
        w = w[:-1]
    if len(w) > 3 and w.endswith("e"):                                # translate -> translat, cache -> cach
        w = w[:-1]
    return w


def _tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9+/#.-]+", normalize(text).lower()):
        w = w.strip(".-/")
        if w and w not in _STOP:
            out.add(_stem(w))
    return out


def _ym(text: str) -> tuple[int, int] | None:
    m = re.search(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", text or "")
    if m and m.group(1).lower() in _MONTHS:
        return int(m.group(2)), _MONTHS[m.group(1).lower()]
    m = re.search(r"(\d{4})-(\d{2})", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def pdf_text(pdf: Path) -> tuple[str, dict[str, str], list[str], int]:
    doc = pymupdf.open(pdf)
    raw = "\n".join(p.get_text("text", sort=True) for p in doc)
    n_pages = len(doc)
    doc.close()
    lines = [normalize(ln) for ln in raw.splitlines()]
    found: dict[str, tuple[int, str]] = {}                  # section key -> (line number, heading as printed)
    for i, ln in enumerate(lines):
        key = layout.key_of(ln) if ln.isupper() else None
        if key and key not in found:
            found[key] = (i, ln)
    order = sorted(found.items(), key=lambda kv: kv[1][0])
    sections = {"header": " ".join(lines[: order[0][1][0]] if order else lines)}
    for k, (key, (i, _text)) in enumerate(order):
        end = order[k + 1][1][0] if k + 1 < len(order) else len(lines)
        sections[key] = " ".join(lines[i + 1:end])
    return raw, sections, [text for _key, (_i, text) in order], n_pages


def requirement_checks(jd: JDKeywords, bank: Bank) -> dict:
    """Hard requirements the posting states, checked against the profile. Shared with the fit check."""
    edu, req = bank.profile.education, jd.education
    degree_ok = True
    if req.degree_levels:
        degree_ok = max((_LEVEL[e.level] for e in edu), default=-1) >= min(_LEVEL[x] for x in req.degree_levels)
    field_ok = True
    if req.fields:
        generic = {"engineer", "engineering", "related", "field", "degree", "equivalent", "discipline", "studies", "similar"}
        mine = _tokens(" ".join(e.field for e in edu)) - generic
        field_ok = any((_tokens(f) - generic) & mine for f in req.fields)
    grad_ok = True
    if req.grad_window_start or req.grad_window_end:
        grad = max((g for g in (_ym(e.end) for e in edu) if g), default=None)      # the latest degree, wherever it is listed
        lo, hi = _ym(req.grad_window_start or "") or (0, 0), _ym(req.grad_window_end or "") or (9999, 12)
        grad_ok = bool(grad and lo <= grad <= hi)
    years_ok = jd.years_experience_min is None or bank.profile.years_experience >= jd.years_experience_min
    return {"degree_ok": degree_ok, "field_ok": field_ok, "grad_ok": grad_ok, "years_ok": years_ok}


def honest_ceiling(backed_weight: float, total_weight: float) -> float:
    """Best reachable score if every other category were perfect and only bank-backed keywords are used."""
    return round(65 + 35 * backed_weight / (total_weight or 1.0), 1)


# ------------------------------------------------------------------ stuffing penalty
def stuffing_penalty(counts: dict[str, int], max_in_one_bullet: dict[str, int],
                     density: float) -> tuple[float, list[str]]:
    """Penalty points (0 to 10) for keyword stuffing, plus one fix note per problem found.

    counts:            total occurrences of each matched JD keyword in the whole PDF text
                       (summary + bullets + skills), e.g. {"UVM": 6, "SystemVerilog": 4, "CHI-E": 2}
    max_in_one_bullet: highest number of times each keyword appears inside a single bullet
    density:           share of resume words that are JD-keyword matches (0.0 to 1.0). An honest, well-matched
                       resume measures around 0.09 to 0.20 (no published industry norm exists)

    Return (penalty, notes). The caller subtracts `penalty` from the score and puts `notes` in the fix list.
    No ATS vendor publishes a stuffing rule; this models the recruiter's "this reads gamed" reaction.
    Thresholds are set so an honest resume in a keyword-heavy field scores zero; adjust after calibration.
    """
    pen, notes = 0.0, []
    for term, n in max_in_one_bullet.items():
        if n > STUFF_MAX_PER_BULLET:
            pen += (n - STUFF_MAX_PER_BULLET) * STUFF_PER_BULLET_COST
            notes.append(f"'{term}' appears {n}x in one bullet; keep at most {STUFF_MAX_PER_BULLET}")
    for term, n in counts.items():
        if n > STUFF_MAX_TOTAL:
            pen += (n - STUFF_MAX_TOTAL) * STUFF_TOTAL_COST
            notes.append(f"'{term}' appears {n}x overall; cut to {STUFF_MAX_TOTAL} or fewer")
    if density > STUFF_DENSITY_START:
        frac = min(1.0, (density - STUFF_DENSITY_START) / (STUFF_DENSITY_FULL - STUFF_DENSITY_START))
        pen += STUFF_DENSITY_MAX_PTS * frac
        notes.append(f"Keyword density {density:.2f} is above {STUFF_DENSITY_START}; swap repeated keywords for concrete detail")
    return pen, notes


# ------------------------------------------------------------------ main scorer
def score(pdf: Path, content: Content, jd: JDKeywords, bank: Bank, page: dict,
          target: float, fill_min: float) -> dict:
    raw, sec, found_headings, n_pages = pdf_text(pdf)
    body = " ".join(sec.get(s, "") for s in ("summary", "education", "certifications", "experience", "projects", "skills"))
    full = normalize(raw)
    bullets = [b for r in [*content.experience, *content.projects] for b in r.bullets]
    fixes: list[tuple[float, str]] = []      # (expected gain, message) -> sorted at the end
    cats: dict[str, dict] = {}

    # ---- keyword analysis
    hard = [k for k in jd.keywords if k.category != "soft"]
    kw_rows = []
    for k in hard:
        exact, alias = _forms(k)
        m_exact = any(contains(f, body) for f in exact)
        m_alias = (not m_exact) and any(contains(f, body) for f in alias)
        where = [s for s in _SECTIONS if any(contains(f, sec.get(s, "")) for f in exact + alias)]
        spans = _spans(exact + alias, body)
        per_bullet = max((len(_spans(exact + alias, b)) for b in bullets), default=0)
        backed = bank.backing(k.term, k.aliases, k.category)
        status = bank.status_of(k.term, k.aliases, k.category)
        credential = bank.is_credential(k.term, k.aliases)       # a degree or certification belongs in its own section
        kw_rows.append({
            "term": k.term, "importance": k.importance, "category": k.category, "weight": round(keyword_weight(k), 2),
            "match": "exact" if m_exact else "alias" if m_alias else "none", "sections": where,
            "count": len(spans), "max_in_bullet": per_bullet, "span_words": sum(len(s.split()) for s in spans),
            "bank_status": status, "bank_items": backed, "credential": credential,
            "alias_used": next((f for f in alias if contains(f, body)), None) if m_alias else None,
        })

    # 1. hard-skill coverage (35)
    tot_w = sum(r["weight"] for r in kw_rows) or 1.0
    got = sum(r["weight"] * (1.0 if r["match"] == "exact" else 0.7 if r["match"] == "alias" else 0) for r in kw_rows)
    cats["keyword_coverage"] = {"max": 35, "points": 35 * got / tot_w}
    for r in kw_rows:
        gain = 35 * r["weight"] / tot_w
        if r["match"] == "none" and r["bank_status"] == "verified":
            fixes.append((gain, f"Add {r['importance']} keyword '{r['term']}' to a bullet; backed by: {', '.join(r['bank_items'])}"))
        elif r["match"] == "alias":
            fixes.append((gain * 0.3, f"Use the JD's exact wording '{r['term']}' (resume says '{r['alias_used']}')"))

    # 2. keyword context (15): matched required/preferred keywords should live in bullets, not just Skills
    ctx_rows = [r for r in kw_rows if r["match"] != "none" and r["importance"] in ("required", "preferred")]
    ctx_w = sum(r["weight"] for r in ctx_rows)
    def placed(r) -> float:
        if r["credential"] and r["sections"]:          # held, not "shown in a bullet": any mention is the right place
            return 1.0
        return max([PLACEMENT[s] for s in r["sections"]] or [0])

    ctx_got = sum(r["weight"] * placed(r) for r in ctx_rows)
    cats["keyword_context"] = {"max": 15, "points": 15 * ctx_got / ctx_w if ctx_w else 15}
    for r in ctx_rows:
        best = placed(r)
        if best < 1.0 and ctx_w:
            items = ", ".join(r["bank_items"]) or "a relevant item"
            fixes.append((15 * r["weight"] * (1 - best) / ctx_w,
                          f"'{r['term']}' appears only in {'/'.join(r['sections'])}; work it into an Experience bullet ({items})"))

    # 3. title & intro alignment (10)
    summary = sec.get("summary", "")
    if contains(jd.title_core, summary):
        t_pts = 6.0
    else:
        tt = _tokens(jd.title_core)
        t_pts = 3.0 if tt and len(tt & _tokens(summary)) / len(tt) >= 0.6 else 0.0
        fixes.append((6 - t_pts, f"Put the target title '{jd.title_core}' verbatim in the Summary"))
    top = sorted([r for r in kw_rows if r["importance"] == "required"], key=lambda r: -r["weight"])[:5]
    in_sum = [r for r in top if r["match"] != "none" and "summary" in r["sections"]]
    k_pts = 4.0 * (len(in_sum) / len(top)) if top else 4.0
    for r in top:
        if r not in in_sum and r["bank_status"] == "verified":
            fixes.append((4.0 / max(len(top), 1), f"Mention top required keyword '{r['term']}' in the Summary"))
    cats["title_alignment"] = {"max": 10, "points": t_pts + k_pts}

    # 4. responsibility overlap (8)
    cands = [summary, *bullets]
    resp_scores = []
    for phrase in jd.responsibilities:
        pt = _tokens(phrase)
        best = max((len(pt & _tokens(c)) / len(pt) for c in cands), default=0) if pt else 1
        s = 1.0 if best >= 0.6 else 0.5 if best >= 0.4 else 0.0
        resp_scores.append(s)
        if s < 1.0:
            fixes.append((8 * (1 - s) / len(jd.responsibilities), f"Reflect responsibility '{phrase}' in a bullet if truthful"))
    cats["responsibility_overlap"] = {"max": 8, "points": 8 * (sum(resp_scores) / len(resp_scores)) if resp_scores else 8}

    # 5. education & hard requirements (7)
    rc = requirement_checks(jd, bank)
    misc = 2.0 - (0.0 if rc["grad_ok"] else 1.0) - (0.0 if rc["years_ok"] else 1.0)
    if jd.years_experience_min is not None and rc["years_ok"] and not re.search(r"\d+(\.\d+)?\+?\s*years?", summary):
        misc -= 0.5
        fixes.append((0.5, "State years of experience in the Summary (the JD sets a minimum)"))
    edu_pts = (3.0 if rc["degree_ok"] else 0.0) + (2.0 if rc["field_ok"] else 0.0) + misc
    cats["education_requirements"] = {"max": 7, "points": max(edu_pts, 0)}

    # 6. parseability (10)
    expected = layout.headings(bool(content.projects), bool(bank.profile.certifications))
    head_pts = 3.0 if found_headings == expected else 0.0
    hdr = sec.get("header", "") + " " + full[:600]
    c_checks = [bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", hdr))]
    if bank.profile.phone:                                   # any country's format: a run of digits with the usual separators
        c_checks.append(bool(re.search(r"\+?\d[\d\s().-]{7,}\d", hdr)))
    if bank.profile.linkedin:
        c_checks.append("linkedin.com/in/" in hdr.lower())
    contact_pts = 2.0 * sum(c_checks) / len(c_checks)
    fkey = alnum_key(raw)
    present = [alnum_key(b) in fkey for b in bullets]
    fid_pts = 3.0 * (sum(present) / len(present)) if present else 3.0
    glyph_ok = "�" not in raw and not re.search(r"[a-z]-\n\s*[a-z]", raw)
    full_months = re.findall(r"\b(January|February|March|April|June|July|August|September|October|November|December)\s+\d{4}", raw)
    abbr_months = re.findall(r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}", raw)
    dates_ok = not (full_months and abbr_months)
    cats["parseability"] = {"max": 10, "points": head_pts + contact_pts + fid_pts + (1.0 if glyph_ok else 0) + (1.0 if dates_ok else 0)}
    if head_pts == 0:
        fixes.append((3, f"Section headings extracted as {found_headings}, expected {expected}"))
    if not all(present):
        fixes.append((3 * present.count(False) / len(present), "Some bullets don't extract cleanly from the PDF (check special characters)"))

    # 7. impact & writing (5)
    quant = [b for b in bullets if extract_numbers(vocab().mask_terms(b))]
    weak = [b for b in bullets if normalize(b).lower().startswith(WEAK_STARTS)]
    pron = re.search(r"\b(I|me|my|we|our|us)\b", " ".join(bullets))
    long_b = [b for b in bullets if len(b) > 240]
    n = len(bullets) or 1
    imp = 2.0 * min(1.0, (len(quant) / n) / 0.6) + 1.5 * (1 - len(weak) / n) + (0.0 if pron else 0.5) + 1.0 * (1 - len(long_b) / n)
    cats["impact_writing"] = {"max": 5, "points": imp}
    for b in weak:
        fixes.append((1.5 / n, f"Start with a strong action verb: '{b[:60]}...'"))
    for b in long_b:
        fixes.append((1.0 / n, f"Bullet over 2 lines ({len(b)} chars); tighten: '{b[:60]}...'"))

    # 8. skills integrity (5 + gate): every listed skill is shown in Experience/Projects
    shown_text = sec.get("experience", "") + " " + sec.get("projects", "")
    skills = [s for g in content.skills for s in g.items]

    def shown(s: str) -> bool:
        if any(contains(f, shown_text) for f in vocab().forms(s)):
            return True
        parts = [p.strip() for p in normalize(s).split("/") if p.strip()]
        if len(parts) > 1 and all(any(contains(f, shown_text) for f in vocab().forms(p)) for p in parts):
            return True
        # Ordinary words in another form: "Precepting new graduate nurses" is shown by "Precepted 6 new graduate nurses".
        # A one-word capitalised skill (Excel, React) is a name and must appear as written.
        plain = s[:1].lower() + s[1:] if " " in s.strip() else s
        words = re.findall(r"[A-Za-z']+", normalize(plain))
        if not words or not all(w.islower() and is_common(w) for w in words):
            return False
        need = {_stem(w) for w in words}
        return any(need <= {_stem(w.lower()) for w in re.findall(r"[A-Za-z']+", normalize(b))} for b in bullets)

    unshown = [s for s in skills if not shown(s)]
    cats["skills_integrity"] = {"max": 5, "points": 5 * (1 - len(unshown) / len(skills)) if skills else 5}
    for s in unshown:
        fixes.append((10, f"GATE: skill '{s}' is not shown in any Experience/Projects bullet; add it to a bullet or remove it"))

    # 9. length & format (5 + gate)
    fill = page.get("fill", 0)
    fill_pts = 4.0 * max(0.0, min(1.0, (fill - 0.75) / (fill_min - 0.75))) if n_pages == 1 else 0.0
    widows = page.get("widows", [])
    cats["length_format"] = {"max": 5, "points": fill_pts + max(0.0, 1 - 0.34 * len(widows))}
    if n_pages > 1:
        fixes.append((20, f"GATE: {n_pages} pages ({page.get('overflow_lines', '?')} lines over); cut the least relevant bullet(s)"))
    elif fill < fill_min:
        fixes.append((4 - fill_pts, f"Page fill {fill:.2f} < {fill_min}; add a relevant bank bullet to Experience or to a project already listed"))
    for w in widows:
        fixes.append((0.34, f"Tighten the bullet whose last line is just '{w}'"))

    # ---- stuffing penalty
    counts = {r["term"]: r["count"] for r in kw_rows if r["count"]}
    per_bullet = {r["term"]: r["max_in_bullet"] for r in kw_rows if r["count"]}
    words = len(body.split()) or 1
    density = sum(r["span_words"] for r in kw_rows) / words
    pen, pen_notes = stuffing_penalty(counts, per_bullet, density)
    pen = max(0.0, min(10.0, float(pen)))
    for note in pen_notes:
        fixes.append((pen / max(len(pen_notes), 1), note))

    total = sum(c["points"] for c in cats.values()) - pen
    for c in cats.values():
        c["points"] = round(c["points"], 2)

    # ---- honest ceiling: what's reachable with only bank-backed keywords
    backed_w = sum(r["weight"] for r in kw_rows if r["bank_status"] == "verified")
    ceiling = honest_ceiling(backed_w, tot_w)
    blocked = [{"term": r["term"], "importance": r["importance"], "bank_status": r["bank_status"]}
               for r in kw_rows if r["bank_status"] != "verified"]

    gates = {"one_page": n_pages == 1, "skills_integrity": not unshown}
    return {
        "score": round(total, 1), "target": target,
        "categories": cats, "penalty": {"points": round(pen, 2), "notes": pen_notes, "density": round(density, 3)},
        "gates": gates, "keywords": kw_rows,
        "soft_skills": [k.term for k in jd.keywords if k.category == "soft"],
        "layout": {"pages": n_pages, "fill": fill, "widows": widows},
        "ceiling": {"max_attainable": ceiling, "blocked_keywords": blocked},
        "fixes": [m for _g, m in sorted(fixes, key=lambda x: -x[0])],
    }
