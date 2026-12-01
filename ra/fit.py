"""Pre-tailor fit check: is this posting worth a tailor run? Deterministic, takes milliseconds, costs nothing.

The tailor loop is the expensive stage (Opus, several rounds). The honest ceiling only depends on the JD
keywords and the bank, so we can know the best reachable score before spending anything.
"""
from __future__ import annotations

from pathlib import Path

from .bank import load_bank
from .schemas import JDKeywords
from .score import honest_ceiling, keyword_weight, requirement_checks
from .util import config, dump_json, load_json, today

_REQ_LABELS = (("degree_ok", "degree level"), ("field_ok", "degree field"),
               ("grad_ok", "graduation window"), ("years_ok", "years of experience"))


def compute(app: Path) -> dict:
    cfg = config().get("fit") or {}
    strong, weak = float(cfg.get("strong_ceiling", 95)), float(cfg.get("weak_ceiling", 88))
    bank = load_bank()
    jd = JDKeywords.model_validate(load_json(app / "jd_keywords.json"))
    rows = [(k, bank.status_of(k.term, k.aliases, k.category)) for k in jd.keywords if k.category != "soft"]
    total = sum(keyword_weight(k) for k, _ in rows)
    backed = sum(keyword_weight(k) for k, s in rows if s == "verified")
    open_w = sum(keyword_weight(k) for k, s in rows if s in ("unverified", "missing"))
    ceiling = honest_ceiling(backed, total)
    ceiling_if_yes = honest_ceiling(backed + open_w, total)

    required = [(k, s) for k, s in rows if k.importance == "required"]
    missing_required = [k.term for k, s in required if s != "verified"]
    checks = requirement_checks(jd, bank)
    failed = [label for key, label in _REQ_LABELS if not checks[key]]

    if failed or ceiling < weak:
        verdict = "weak"
    elif ceiling >= strong and not jd.blockers:
        verdict = "strong"
    else:
        verdict = "borderline"

    n_backed = sum(1 for _, s in rows if s == "verified")
    req_backed = len(required) - len(missing_required)
    reasons = [f"Your bank backs {n_backed} of {len(rows)} keywords ({req_backed} of {len(required)} required)."]
    if missing_required:
        reasons.append("Required but not backed: " + ", ".join(missing_required) + ".")
    if ceiling_if_yes > ceiling:
        reasons.append(f"The ceiling rises to {ceiling_if_yes} if you can truthfully say yes to every open question.")
    reasons += [f"Stated requirement not met: {label}." for label in failed]
    reasons += [f"Posting flag: {b}" for b in jd.blockers]

    out = {
        "generated": today(), "verdict": verdict, "ceiling": ceiling, "ceiling_if_confirmed": ceiling_if_yes,
        "keywords_total": len(rows), "keywords_backed": n_backed,
        "required_total": len(required), "required_backed": req_backed, "missing_required": missing_required,
        "failed_requirements": failed, "blockers": list(jd.blockers), "posting_rules": list(jd.posting_rules),
        "reasons": reasons, "thresholds": {"strong": strong, "weak": weak},
    }
    dump_json(out, app / "fit.json")
    return out


def summary(fit: dict) -> str:
    return f"FIT {fit['verdict'].upper()}: ceiling {fit['ceiling']}\n" + "\n".join(f"  - {r}" for r in fit["reasons"])
