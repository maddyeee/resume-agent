"""Gap check (JD keywords vs bank), applying the user's answers, and the cross-application skill-gap radar."""
from __future__ import annotations

from pathlib import Path

from .bank import item_path, load_bank
from .schemas import JDKeywords, Keyword
from .textmatch import SWEEP_CATEGORIES, contains, normalize, term_regex, vocab
from .util import APPS, BANK, dump_json, dump_yaml, load_json, load_yaml, rel, today

_CAT_MAP = {"lang": "language", "tool": "tool", "proto": "standard", "std": "standard", "method": "methodology",
            "cert": "certification", "domain": "domain"}


def _jd_count(forms: list[str], text: str) -> int:
    work, n = normalize(text), 0
    for f in sorted(set(forms), key=len, reverse=True):
        rx = term_regex(f)
        n += len(rx.findall(work))
        work = rx.sub(" ", work)
    return n


def gapcheck(app: Path) -> dict:
    bank = load_bank()
    v = vocab()
    jd = JDKeywords.model_validate(load_json(app / "jd_keywords.json"))
    jd_text = (app / "jd.md").read_text(encoding="utf-8")

    # 1. deterministic sweep: names the vocabulary knows that the LLM extraction missed
    known = set()
    for k in jd.keywords:
        known |= {v.canon(k.term), *(v.canon(a) for a in k.aliases)}
    for canon, cat, matched in v.scan(jd_text, SWEEP_CATEGORIES):
        if canon not in known:
            jd.keywords.append(Keyword(term=matched, aliases=[canon] if matched.lower() != canon.lower() else [],
                                       importance="nice", category=_CAT_MAP.get(cat, "other"), source="sweep"))
            known.add(canon)
    # 1b. earlier answers: the analyzer may mark a keyword as the same thing, in other words, as a term the user
    #     already settled. The link only counts if it names such a term exactly, and the user can overrule it.
    meta = load_json(app / "meta.json", {}) or {}
    overruled = {normalize(t).lower() for t in meta.get("not_same", [])}
    same = lambda a, b: normalize(a).lower() == normalize(b).lower()
    for k in jd.keywords:
        s = (k.same_as or "").strip()
        if not s:
            continue
        if normalize(k.term).lower() in overruled:
            k.aliases, k.same_as = [a for a in k.aliases if not same(a, s)], ""
        elif same(s, k.term) or not bank.is_answered(s):
            k.same_as = ""
        elif not any(same(a, s) for a in k.aliases):
            k.aliases.append(s)                    # from here on every check treats it as an alias
    # 2. JD frequency (drives the weight boost in the scorer)
    for k in jd.keywords:
        k.jd_count = max(1, _jd_count([k.term, *k.aliases, *v.forms(k.term)], jd_text))
    dump_json(jd.model_dump(), app / "jd_keywords.json")

    # 3. classify against the bank
    out = {"generated": today(), "verified": [], "unverified": [], "missing": [], "excluded": [], "declined": [], "soft": []}
    listed = _listed_skills()                 # on the person's resume, not yet tied to a job or project
    for k in sorted(jd.keywords, key=lambda k: ("required", "preferred", "nice").index(k.importance)):
        row = {"keyword": k.term, "importance": k.importance, "category": k.category}
        if k.same_as and bank.status_of(k.term, [a for a in k.aliases if not same(a, k.same_as)]) in ("missing", "unverified"):
            row["same_as"] = k.same_as             # settled only because of the earlier answer: shown to the user
        if k.category == "soft":
            out["soft"].append(row)
        elif bank.is_excluded(k.term, k.aliases):
            out["excluded"].append(row)
        elif items := bank.where_usable(k.term, k.aliases):
            out["verified"].append(row | {"items": items})
        elif bank.is_credential(k.term, k.aliases):                  # a degree or certification: never a question
            out["verified"].append(row | {"items": [], "by": "credential"})
        elif unv := bank.where_unverified(k.term, k.aliases):
            for iid, kind, text in unv:
                out["unverified"].append(row | {"item": iid, "kind": kind, "text": text})
        elif bank.is_declined(k.term, k.aliases):
            out["declined"].append(row)
        elif worded := bank.backing(k.term, k.aliases, k.category):   # ordinary words that one of their own facts already says
            out["verified"].append(row | {"items": worded, "by": "wording"})
        else:
            if any(same(x, k.term) or same(x, a) for x in listed for a in [k.term, *k.aliases]) or \
                    any(contains(x, k.term) or contains(k.term, x) for x in listed):
                row["listed"] = True                                   # "your resume lists this: where did you use it?"
            out["missing"].append(row)
    out["needs_answers"] = bool(out["missing"] or out["unverified"])
    out["answered"] = False
    dump_json(out, app / "gaps.json")
    from .fit import compute as compute_fit
    compute_fit(app)                      # free pre-tailor verdict: fit.json
    return out


def _listed_skills() -> list[str]:
    data = load_json(BANK / "_import" / "unplaced_skills.json", {}) or {}
    return [str(s.get("skill", "")).strip() for s in data.get("skills", []) if str(s.get("skill", "")).strip()]


def _unlist(term: str) -> None:
    """A listed skill has a home now (or the person said no): it is no longer waiting to be placed."""
    p = BANK / "_import" / "unplaced_skills.json"
    data = load_json(p, {}) or {}
    keep = [s for s in data.get("skills", []) if normalize(str(s.get("skill", ""))).lower() != normalize(term).lower()
            and not contains(str(s.get("skill", "")), term) and not contains(term, str(s.get("skill", "")))]
    if len(keep) != len(data.get("skills", [])):
        dump_json(data | {"skills": keep}, p)


def _add_certification(name: str, src: str) -> None:
    p = BANK / "profile.yaml"
    y = load_yaml(p)
    have = [str(c.get("name", "")).lower() for c in y.get("certifications") or []]
    if name.lower() not in have:
        y.setdefault("certifications", []).append({"name": name})
        dump_yaml(y, p)


def _append_log(lines: list[str]) -> None:
    p = BANK / "log.md"                    # append-only history of every change to the bank
    with open(p, "a", encoding="utf-8") as f:
        for ln in lines:
            f.write(f"* {today()}: {ln}\n")


def _decline(term: str) -> None:
    p = BANK / "declined.yaml"
    data = list(load_yaml(p) or []) if p.exists() else []
    if term.lower() not in (str(d).lower() for d in data):
        data.append(term)
        dump_yaml(data, p)


def undecline(term: str) -> bool:
    """Forget a 'no', so the next posting that wants this term asks again."""
    p = BANK / "declined.yaml"
    data = list(load_yaml(p) or []) if p.exists() else []
    keep = [d for d in data if str(d).lower() != term.strip().lower()]
    if len(keep) == len(data):
        return False
    dump_yaml(keep, p)
    _append_log([f"Will ask again about '{term.strip()}' (removed from the no-experience list)."])
    return True


def apply_answers(app: Path) -> list[str]:
    """answers.json -> bank edits. Every change is logged in bank/log.md."""
    ans = load_json(app / "answers.json")
    if not ans:
        raise SystemExit(f"{rel(app / 'answers.json')} not found")
    src = f"gap answer {today()} ({rel(app)})"
    log: list[str] = []

    for a in ans.get("missing", []):
        kw = a["keyword"].strip()
        _unlist(kw)
        if not a.get("has"):
            _decline(kw)
            log.append(f"No experience with '{kw}' (asked for {rel(app)}).")
            continue
        if a.get("certification"):                   # a licence or certification is held, not "used" in one job
            _add_certification(kw, src)
            log.append(f"Holds '{kw}' (added to certifications).")
            continue
        p = item_path(a["item"])
        y = load_yaml(p)
        if kw.lower() not in (str(t).lower() for t in y.get("tech") or []):
            y.setdefault("tech", []).append(kw)
        how = a.get("how", "").strip()
        if how and normalize(kw).lower() not in normalize(how).lower():
            how = f"{how} ({kw})"
        fact = how or f"Used {kw}."
        if fact not in (str(f["text"]) for f in y.get("facts") or []):      # the same answer given twice is one fact
            y.setdefault("facts", []).append({"text": fact, "confidence": "confirmed", "source": src})
        dump_yaml(y, p)
        log.append(f"Confirmed '{kw}' under {a['item']}: {how}")

    for a in ans.get("unverified", []):
        p = item_path(a["item"])
        y = load_yaml(p)
        action, kind, text = a["action"], a.get("kind", "fact"), a["text"]
        if kind == "tech":
            tu = y.get("tech_unverified") or []
            for idx in [i for i, t in enumerate(tu) if str(t) == text][::-1]:
                del tu[idx]                      # in place, so ruamel keeps comments on the other entries
            if action in ("confirm", "reword"):
                y.setdefault("tech", []).append(text)
                if action == "reword" and a.get("new_text"):
                    y.setdefault("facts", []).append({"text": a["new_text"], "confidence": "confirmed", "source": src})
        else:
            facts = y.get("facts") or []
            for f in list(facts):
                if str(f["text"]) == text:
                    if action == "reject":
                        facts.remove(f)
                    else:
                        f["confidence"] = "confirmed"
                        f["source"] = f"{f.get('source', '')}; {src}".strip("; ")
                        if action == "reword" and a.get("new_text"):
                            f["text"] = a["new_text"]
        if action == "reject" and not load_bank().where_usable(a["keyword"]):
            _decline(a["keyword"])
        dump_yaml(y, p)
        log.append(f"{action.capitalize()} {kind} on {a['item']}: '{text}'" + (f" -> '{a['new_text']}'" if a.get("new_text") else ""))

    _append_log(log)
    asked = load_json(app / "gaps.json", {}) or {}
    g = gapcheck(app)                     # the bank changed: reclassify and refresh fit.json
    g["answered"] = True
    g["asked"] = len(asked.get("missing", [])) + len(asked.get("unverified", []))
    dump_json(g, app / "gaps.json")
    return log


def radar(top: int = 25) -> list[dict]:
    """Rank keywords the bank can't back, across every application's latest ATS report."""
    agg: dict[str, dict] = {}
    w = {"required": 3, "preferred": 2, "nice": 1}
    bank = load_bank()
    for rep_path in APPS.glob("*/*/ats_report.json"):
        rep = load_json(rep_path, {})
        app_name = str(rep_path.parent.relative_to(APPS))
        for r in rep.get("keywords", []):
            if r.get("bank_status") == "verified":
                continue
            status = bank.status_of(r["term"])          # the bank as it is now: a gap you closed since then is gone
            if status == "verified":
                continue
            key = vocab().canon(r["term"]).lower()
            row = agg.setdefault(key, {"term": r["term"], "score": 0, "apps": [], "required_in": 0, "status": status})
            row["score"] += w[r["importance"]]
            row["apps"].append(app_name)
            row["required_in"] += r["importance"] == "required"
    ranked = sorted(agg.values(), key=lambda r: (-r["score"], -len(r["apps"])))[:top]
    md = ["# Skill-gap radar", "", "Keywords your bank can't back, ranked by how often (and how strongly) jobs ask for them.",
          "", "| # | Keyword | Weighted demand | Jobs | Required in | Status |", "|---:|---|---:|---:|---:|---|"]
    for i, r in enumerate(ranked, 1):
        md.append(f"| {i} | {r['term']} | {r['score']} | {len(r['apps'])} | {r['required_in']} | {r['status']} |")
    (APPS / "GAP_RADAR.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return ranked
