"""The Projects section rule: a few solid projects that add to Experience (config.yaml -> projects).

Not part of the ATS score. Like the truth gate it is a gate of its own: `ra check` fails it when the page lists
more projects than allowed, or gives a project fewer bullets than its bank facts can carry. It also works out
what each project adds (posting keywords that no Experience bullet shows), which is the reason to list one.
"""
from __future__ import annotations

from .bank import Bank
from .schemas import Content, JDKeywords
from .score import _forms, keyword_weight
from .textmatch import contains

DEFAULTS = {"max": 3, "bullets_min": 2, "bullets_max": 3}


def limits(cfg: dict) -> dict:
    own = dict(cfg.get("projects") or {})
    return {k: int(own.get(k, v)) for k, v in DEFAULTS.items()}


def _span(lo: int, hi: int) -> str:
    return str(lo) if lo == hi else f"{lo} or {hi}" if hi == lo + 1 else f"{lo} to {hi}"


def check(content: Content, jd: JDKeywords, bank: Bank, cfg: dict) -> dict:
    """-> {"ok", "limits", "rows", "gate": [messages that fail the gate], "advice": [messages that don't]}"""
    lim = limits(cfg)
    lo, hi = lim["bullets_min"], lim["bullets_max"]
    hard = [(k.term, keyword_weight(k), [f for group in _forms(k) for f in group])
            for k in jd.keywords if k.category != "soft"]

    def terms_in(text: str) -> dict[str, float]:
        return {t: w for t, w, forms in hard if any(contains(f, text) for f in forms)}

    in_exp = terms_in(" ".join(b for e in content.experience for b in e.bullets))
    shown = []
    for p in content.projects:
        it = bank.items.get(p.id)
        title = p.title or (it.title if it else p.id)
        shown.append((p, it, title, terms_in(" ".join([title, *p.bullets]))))

    rows = []
    for p, it, title, found in shown:
        elsewhere = {t for q, _it, _title, f in shown if q is not p for t in f}
        adds = {t: w for t, w in found.items() if t not in in_exp}          # not shown by any job
        only = {t: w for t, w in adds.items() if t not in elsewhere}        # ...nor by another project
        rows.append({"id": p.id, "title": title, "bullets": len(p.bullets),
                     "facts": len(it.usable_facts()) if it else 0, "status": it.status if it else "",
                     "adds": sorted(adds, key=lambda t: -adds[t]), "only_here": sorted(only, key=lambda t: -only[t]),
                     "weight": round(sum(only.values()), 2), "thin": False})

    # Bank projects that are not on the page and would add something no job and no listed project shows.
    on_page = {t for _p, _it, _title, f in shown for t in f} | set(in_exp)
    listed = {p.id for p in content.projects}
    planned_ok = bool(cfg.get("allow_planned_projects"))
    bench = []
    for iid, it in bank.items.items():
        if it.kind != "project" or iid in listed or (it.status == "planned" and not planned_ok):
            continue
        could = {k.term: keyword_weight(k) for k in jd.keywords
                 if k.category != "soft" and k.term not in on_page and not bank.is_excluded(k.term, k.aliases)
                 and iid in bank.where_usable(k.term, k.aliases)}
        if could:
            bench.append({"id": iid, "title": it.title, "would_add": sorted(could, key=lambda t: -could[t]), "weight": round(sum(could.values()), 2)})
    bench.sort(key=lambda b: -b["weight"])

    gate, advice = [], []
    if len(rows) > lim["max"]:
        extra = sorted(rows, key=lambda r: (r["weight"], len(r["adds"])))[: len(rows) - lim["max"]]
        gate.append(f"{len(rows)} projects, the limit is {lim['max']}: keep the ones that add most to Experience. "
                    f"Adds least: {', '.join(r['id'] for r in extra)}. If a keyword lives only there, move it to a "
                    "project that stays when that project's facts support it.")
    for r in rows:
        n, one = r["bullets"], "bullet" if r["bullets"] == 1 else "bullets"
        if n > hi:
            gate.append(f"{r['id']} has {n} bullets; keep {_span(lo, hi)} (what was built, then the result).")
        elif n < lo and r["facts"] >= lo:
            gate.append(f"{r['id']} has {n} {one} but {r['facts']} facts in the bank: give it {_span(lo, hi)} bullets "
                        "(what was built, then the result), or drop it.")
        elif n < lo:
            r["thin"] = True
            advice.append(f"{r['id']}: the bank has {r['facts']} fact for it, so {n} {one} is all it can carry. Don't "
                          "pad or split it; keep it only if a required keyword has no other truthful home.")
        if hard and not r["adds"]:
            better = f" ({bench[0]['id']} would add: {', '.join(bench[0]['would_add'][:4])})" if bench else ""
            advice.append(f"{r['id']} adds no posting keyword that Experience doesn't already show. If the bank has a "
                          f"project that does, list that one instead{better}.")
    return {"ok": not gate, "limits": lim, "rows": rows, "bench": bench[:3], "gate": gate, "advice": advice}


def line(shape: dict) -> str:
    """One line for the tailor loop."""
    parts = []
    for r in shape["rows"]:
        what = f"{r['bullets']} bullet{'s' if r['bullets'] != 1 else ''}"
        if r["thin"]:
            what += f", bank has {r['facts']} fact"
        parts.append(f"{r['id']} ({what}; adds: {', '.join(r['adds'][:5]) or 'nothing new'})")
    out = f"projects {len(shape['rows'])}/{shape['limits']['max']}: " + (" | ".join(parts) or "none")
    if shape.get("bench"):
        out += "\nnot on the page, would add: " + " | ".join(
            f"{b['id']} ({', '.join(b['would_add'][:5])})" for b in shape["bench"])
    return out


# ------------------------------------------------------------------ what the bank has that the page does not use yet
def _signature(text: str) -> set[str]:
    from .score import _stem
    import re
    return {_stem(w.lower()) for w in re.findall(r"[A-Za-z]{4,}", text)} | set(re.findall(r"\d[\d,.]*", text))


def unused(content: Content, bank: Bank, limit: int = 8) -> list[dict]:
    """Usable facts of the jobs and projects on the page that no bullet reflects (most of the fact's words and
    numbers are absent from that item's bullets). The tailor reaches for these before it stops on a half-empty page."""
    out = []
    for r in [*content.experience, *content.projects]:
        it = bank.items.get(r.id)
        if not it:
            continue
        page = _signature(" ".join(r.bullets))
        for f in it.usable_facts():
            sig = _signature(f.text)
            if sig and len(sig & page) / len(sig) < 0.5:
                out.append({"item": r.id, "fact": f.text})
    return out[:limit]
