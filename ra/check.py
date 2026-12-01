"""`ra check`: build (LaTeX -> PDF) -> truth gate -> ATS score -> report. The tailor loop calls this every round."""
from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

from . import build as ra_build
from . import score as scoring
from . import shape as ra_shape
from . import truth
from .bank import load_bank
from .build import build, load_content
from .schemas import JDKeywords
from .util import config, dump_json, load_json, rel


def run_start(app: Path) -> int:
    """History length when the current tailor run began (the web UI writes .build/run.json)."""
    return int((load_json(app / ".build" / "run.json", {}) or {}).get("start_len", 0))


def _rank(rep: dict) -> tuple:
    """Order two reports: all gates passing first, then score."""
    return (bool(rep.get("ok")) and all(rep.get("gates", {}).values()), rep.get("score", 0))


def _remember_best(app: Path, rep: dict, start: int) -> dict:
    """Keep a copy of the best content.yaml seen in this tailor run, so a late round that lowers the score
    (or the round limit) never costs the best version."""
    path = app / ".build" / "best.json"
    best = load_json(path, {}) or {}
    if best.get("run_start") != start:
        best = {}
    if rep.get("ok") and (not best or _rank(rep) > (best["gates_ok"], best["score"])):
        shutil.copy2(app / "content.yaml", app / ".build" / "best_content.yaml")
        best = {"run_start": start, "score": rep["score"], "gates_ok": _rank(rep)[0], "round": rep["run_round"]}
        dump_json(best, path)
    return best


def restore_best(app: Path) -> dict | None:
    """Put back the best version of this run if the current one is worse. Returns the new report, or None."""
    best = load_json(app / ".build" / "best.json", {}) or {}
    cur = load_json(app / "ats_report.json", {}) or {}
    saved = app / ".build" / "best_content.yaml"
    if not best or not saved.exists() or best.get("run_start") != run_start(app):
        return None
    if _rank(cur) >= (best["gates_ok"], best["score"]):
        return None
    shutil.copy2(saved, app / "content.yaml")
    return run(app, record=False)


def run(app: Path, record: bool = True) -> dict:
    """record=False is for manual edits in the browser: same checks, but not counted as a tailor round."""
    cfg = config()
    target, fill_min = float(cfg["target_score"]), float(cfg["fill_min"])
    jd_path = app / "jd_keywords.json"
    if not jd_path.exists():
        raise SystemExit(f"{rel(jd_path)} missing; run /analyze first")
    b = build(app)
    hist_path = app / ".build" / "history.json"
    history = load_json(hist_path, [])
    if not b["ok"]:
        rep = {"ok": False, "passed": False, "score": 0, "build": b,
               "fixes": [f"BUILD FAILED (LaTeX):\n{b['error']}"]}
    else:
        bank = load_bank()
        content = load_content(app)
        jd = JDKeywords.model_validate(load_json(jd_path))
        pdf = app / Path(b["pdf"]).name
        jd_text = (app / "jd.md").read_text(encoding="utf-8") if (app / "jd.md").exists() else ""
        viol = truth.check(content, bank, jd, jd_text)
        if b.get("manual"):                       # hand-edited LaTeX: nothing may reach the page unchecked
            extra = ra_build.untracked_text(app, content, bank, pdf)
            if extra:
                shown = " ".join(extra[:30]) + (" ..." if len(extra) > 30 else "")
                viol.append(truth.Violation("latex", "untracked", "the page has text outside the blocks the checker "
                                            f"reads (keep new text under a '%% ra:' block): {shown}"))
        rep = scoring.score(pdf, content, jd, bank, b, target, fill_min)
        # What the posting asks for and the bank does not back must not be on the page, whatever words it is made of.
        # (The gate above catches names; this catches a skill written in ordinary words, such as "wound care".)
        flagged = {v.term.lower() for v in viol if v.term}
        for r in rep["keywords"]:
            if r["count"] and r["bank_status"] in ("missing", "declined", "unverified") and r["category"] != "soft" \
                    and r["term"].lower() not in flagged:
                why = "you said you have no experience with it" if r["bank_status"] == "declined" else "your bank does not back it"
                viol.append(truth.Violation("resume", "tech", f"uses '{r['term']}', which the posting asks for, but {why}", r["term"]))
        shape = ra_shape.check(content, jd, bank, cfg)       # house rule: a few solid projects (config: projects)
        rep["ok"] = True
        rep["gates"]["truth"] = not viol
        rep["gates"]["projects"] = shape["ok"]
        rep["truth_violations"] = [v.as_dict() for v in viol]
        rep["projects"] = {"limits": shape["limits"], "rows": shape["rows"], "bench": shape["bench"],
                           "line": ra_shape.line(shape)}
        rep["unused"] = ra_shape.unused(content, bank)
        short = rep["layout"]["pages"] == 1 and rep["layout"]["fill"] < fill_min
        page_notes: list[str] = []
        if short and rep["unused"]:
            page_notes.append(f"The page is {round(100 * rep['layout']['fill'])}% full and {len(rep['unused'])} usable bank "
                                      "fact(s) are not on it. Use them (listed under 'unused facts') before stopping.")
        elif short:
            # Nothing more to put on the page: the points for a full page are out of reach until the bank grows.
            lost = round(4.0 * (1 - max(0.0, min(1.0, (rep["layout"]["fill"] - 0.75) / (fill_min - 0.75)))), 1)
            rep["ceiling"]["max_attainable"] = round(rep["ceiling"]["max_attainable"] - lost, 1)
            rep["ceiling"]["short_page"] = lost
            page_notes.append(f"The page is {round(100 * rep['layout']['fill'])}% full and every usable fact of these jobs and "
                                      "projects is already on it. The bank is small: do not pad; say so in tailor_notes.md.")
        rep["fixes"] = ([f"GATE truth: {v.where}: {v.detail}" for v in viol] + [f"GATE projects: {m}" for m in shape["gate"]]
                        + [f"NOTE page: {m}" for m in page_notes] + [f"NOTE projects: {m}" for m in shape["advice"]] + rep["fixes"])
        rep["passed"] = rep["score"] >= target and all(rep["gates"].values())
        rep["build"] = b
    if record:
        history.append({"iteration": len(history) + 1, "score": rep["score"], "passed": rep["passed"],
                        "at": dt.datetime.now().isoformat(timespec="seconds")})
        dump_json(history, hist_path)
    start = run_start(app)
    rep["iteration"] = len(history)
    rep["run_round"] = max(len(history) - start, 0)
    rep["max_rounds"] = int(cfg.get("max_iterations", 6))
    rep["history"] = history[start:]
    if record:
        rep["best"] = _remember_best(app, rep, start)
    dump_json(rep, app / "ats_report.json")
    (app / "ats_report.md").write_text(to_markdown(rep), encoding="utf-8")
    try:
        from .tracker import set_fields
        set_fields(app, score=rep["score"], passed=rep["passed"])
    except Exception:
        pass
    return rep


def plateaued(rep: dict, delta: float) -> bool:
    h = rep.get("history", [])
    return len(h) >= 3 and (h[-1]["score"] - h[-3]["score"]) < delta


def summary(rep: dict) -> str:
    """Compact text for the tailor loop (what Claude reads each round)."""
    if not rep.get("ok"):
        return "\n".join(rep["fixes"])
    b, rnd, max_r = rep["build"], rep.get("run_round", 0), rep.get("max_rounds", 6)
    lines = [f"SCORE {rep['score']} / target {rep['target']}  passed={rep['passed']}  round={rnd}/{max_r}",
             f"latex: {Path(b['tex']).name} -> {b.get('engine') or 'pdflatex'} -> PDF, pages={rep['layout']['pages']} "
             f"fill={rep['layout']['fill']} widows={rep['layout']['widows']}",
             "gates: " + ", ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in rep["gates"].items()),
             (rep.get("projects") or {}).get("line", "projects: not checked"),
             "categories: " + ", ".join(f"{k} {c['points']}/{c['max']}" for k, c in rep["categories"].items()),
             f"penalty: -{rep['penalty']['points']} (keyword density {rep['penalty']['density']})",
             f"ceiling with bank-backed keywords only: {rep['ceiling']['max_attainable']}"]
    blocked = [f"{x['term']} ({x['importance']}, {x['bank_status']})" for x in rep["ceiling"]["blocked_keywords"]]
    if blocked:
        lines.append("not backed by bank (do NOT add): " + "; ".join(blocked))
    if rep.get("unused"):
        lines.append("unused facts (in the bank, on no bullet): " + " | ".join(f"{u['item']}: {u['fact'][:120]}" for u in rep["unused"]))
    lines.append("fixes (highest gain first):")
    lines += [f"  {i + 1}. {f}" for i, f in enumerate(rep["fixes"][:15])]
    cfg = config()
    best = rep.get("best") or {}
    behind = bool(best) and _rank(rep) < (best["gates_ok"], best["score"])
    if rep["passed"]:
        lines.append("PASSED: stop here. Run another round only to correct something that is wrong on the page.")
    elif rnd >= max_r:
        lines.append(f"LIMIT: that was round {rnd} of {max_r}. Stop editing and write tailor_notes.md with the ceiling.")
    elif plateaued(rep, float(cfg.get("plateau_delta", 1.0))):
        lines.append("PLATEAU: score gained < plateau_delta over 2 rounds; stop and explain the ceiling.")
    if behind:
        lines.append(f"NOTE: round {best['round']} scored {best['score']}, better than this one. If you stop now, run "
                     "`ra check <folder> --restore-best` to put that version back.")
    return "\n".join(lines)


def to_markdown(rep: dict) -> str:
    if not rep.get("ok"):
        return "# ATS report\n\nBuild failed:\n\n```\n" + rep["build"].get("error", "") + "\n```\n"
    out = [f"# ATS report: {rep['score']}/100 ({'PASS' if rep['passed'] else 'not yet'})", "",
           f"Target {rep['target']} · iteration {rep['iteration']} · honest ceiling {rep['ceiling']['max_attainable']}", "",
           "| Category | Points | Max |", "|---|---:|---:|"]
    for k, c in rep["categories"].items():
        out.append(f"| {k.replace('_', ' ')} | {c['points']} | {c['max']} |")
    out.append(f"| stuffing penalty | -{rep['penalty']['points']} | |")
    out += ["", "**Gates:** " + ", ".join(f"{k} {'✅' if v else '❌'}" for k, v in rep["gates"].items()), ""]
    if rep.get("truth_violations"):
        out += ["## Truth violations", *[f"- `{v['where']}`: {v['detail']}" for v in rep["truth_violations"]], ""]
    rows = (rep.get("projects") or {}).get("rows") or []
    if rows:
        out += [f"## Projects ({len(rows)} of at most {rep['projects']['limits']['max']})", "",
                "| Project | Bullets | Bank facts | Adds to Experience |", "|---|---:|---:|---|"]
        out += [f"| {r['id']} | {r['bullets']} | {r['facts']} | {', '.join(r['adds']) or 'nothing new'} |" for r in rows]
        out.append("")
    out += ["## Keywords", "", "| Keyword | Importance | Match | Where | Count | Bank |", "|---|---|---|---|---:|---|"]
    for r in sorted(rep["keywords"], key=lambda r: (-r["weight"], r["term"])):
        out.append(f"| {r['term']} | {r['importance']} | {r['match']} | {', '.join(r['sections']) or '-'} | {r['count']} | {r['bank_status']} |")
    if rep.get("soft_skills"):
        out += ["", "Soft skills in JD (not scored): " + ", ".join(rep["soft_skills"])]
    out += ["", "## Fixes", *[f"- {f}" for f in rep["fixes"]], ""]
    return "\n".join(out)
