"""ra: deterministic half of the resume agent.  Usage: ra <command> ...

Skills call these; the web server calls them too. Every command prints something short and useful
for an LLM to read, and writes its real output to files in the application folder.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .util import app_dir, load_json, rel


def _p(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False) if not isinstance(obj, str) else obj)


def cmd_bank(a):
    from .bank import load_bank
    b = load_bank()
    p = b.profile
    out = ["# BANK: the only source of truth about this person (usable facts = confirmed, consistent or imported)",
           "## PROFILE", f"name: {p.name} | location: {p.location or 'not given'} | years_experience: {p.years_experience:g}",
           "target roles: " + (", ".join(p.target_roles) or "not given"),
           "tools and resources they have access to: " + (p.resources or "not given")]
    out += [f"profile fact: {f.text}" for f in p.facts if f.usable]
    out.append("## EDUCATION")
    for e in p.education:
        out.append(f"education {e.id}: {e.degree} ({e.level}, field: {e.field}), {e.school}, {e.end}"
                   + (" (expected)" if e.expected else "") + (f", GPA {e.gpa}" if e.gpa else "")
                   + f"; coursework_pool={e.coursework_pool}")
    former = sorted({it.org for it in b.items.values() if it.kind == "experience" and it.org})
    out.append("former and current employers (warm paths): " + (", ".join(former) or "none"))
    out.append("schools (warm paths): " + (", ".join(sorted({e.school for e in p.education})) or "none"))
    for it in sorted(b.items.values(), key=lambda i: (i.kind != "experience", i.priority)):
        if a.item and it.id != a.item:
            continue
        out += ["", f"## {it.id}  [{it.kind}, {it.status}, include_by_default={it.include_by_default}, priority={it.priority}]",
                f"title: {it.title}" + (f"  (variants: {it.title_variants})" if it.title_variants else ""),
                f"org/context: {it.org} | {it.location} | {it.dates()}"]
        if it.compact_line:
            out.append(f"compact_line (education_notes): {it.compact_line}")
        out.append("tech (may name): " + ", ".join(it.tech))
        out += ["facts (only source of numbers):", *[f"  - {f.text}" for f in it.usable_facts()]]
        out += ["bullets (pre-verified variants):", *[f"  - {x}" for x in it.bullets]]
        unv = [f.text for f in it.facts if not f.usable] + it.tech_unverified
        if unv:
            out.append("UNVERIFIED (never use): " + " | ".join(unv))
        if it.interview_risks:
            out.append("interview risks: " + " | ".join(it.interview_risks))
    out += ["", "NEVER USE (bank/excluded.md): " + (", ".join(b.excluded_terms) or "nothing listed")]
    if b.declined_terms:
        out.append("SAID NO (no experience; never use, never ask again): " + ", ".join(b.declined_terms))
    out += ["", "## RULES (this person's own standing instructions, bank/rules.md)", b.rules or "none"]
    print("\n".join(out))


def cmd_new(a):
    from .newapp import new
    jd = Path(a.jd_file).read_text(encoding="utf-8") if a.jd_file else sys.stdin.read()
    print(rel(new(a.company or "", a.role or "", a.link or "", jd, a.req_id or "")))


def cmd_relocate(a):
    from .newapp import relocate
    relocate(app_dir(a.app))


def cmd_gapcheck(a):
    from .fit import summary
    from .gaps import gapcheck
    app = app_dir(a.app)
    g = gapcheck(app)
    _p({k: (len(v) if isinstance(v, list) else v) for k, v in g.items()})
    for k in ("missing", "unverified"):
        for row in g[k]:
            print(f"{k.upper()}: {row['keyword']} ({row['importance']})" + (f" -> {row['item']}: {row['text']}" if k == "unverified" else ""))
    print(summary(load_json(app / "fit.json")))


def cmd_fit(a):
    from .fit import compute, summary
    print(summary(compute(app_dir(a.app))))


def cmd_answered(a):
    from .bank import load_bank
    t = load_bank().answered_terms()
    print('ALREADY SETTLED by the user. If a posting keyword is the same thing in other words as one of these, '
          'set its "same_as" to that term, spelled exactly as below.')
    print("said no (no experience): " + (", ".join(t["no"]) or "nothing yet"))
    print("can show (backed by the bank): " + ", ".join(t["yes"]))


def cmd_answer(a):
    from .gaps import apply_answers
    for line in apply_answers(app_dir(a.app)):
        print(line)


def cmd_build(a):
    from .build import build
    _p(build(app_dir(a.app)))


def cmd_check(a):
    from .check import restore_best, run, summary
    app = app_dir(a.app)
    if a.restore_best:
        rep = restore_best(app)
        print("already on the best version of this run" if rep is None else "restored the best version\n" + summary(rep))
        return
    print(summary(run(app)))


def cmd_truth(a):
    from .bank import load_bank
    from .build import load_content
    from .truth import check
    from .schemas import JDKeywords
    app = app_dir(a.app)
    jd = JDKeywords.model_validate(load_json(app / "jd_keywords.json")) if (app / "jd_keywords.json").exists() else None
    jd_text = (app / "jd.md").read_text(encoding="utf-8") if (app / "jd.md").exists() else ""
    vs = check(load_content(app), load_bank(), jd, jd_text)
    print("TRUTH PASS" if not vs else "\n".join(f"{v.kind}: {v.where}: {v.detail}" for v in vs))


def cmd_track(a):
    from . import tracker
    app = app_dir(a.app)
    if a.contacted:
        tracker.contacted(app, a.contacted, a.url or "", a.channel, a.date)
    if a.followed_up:
        tracker.followed_up(app, a.date)
    if a.status:
        tracker.set_status(app, a.status, a.date, a.note or "")
    print(f"tracker updated: {tracker.app_id(app)}")


def cmd_trackinfo(a):
    from . import tracker
    row = tracker.get(app_dir(a.app))
    if not row:
        raise SystemExit("not in tracker")
    print(f"{row['role']} at {row['company']} | status {row['status']} | score {row['score']}")
    print("history: " + ", ".join(f"{h['status']} {h['date']}" for h in row["history"]))
    print("messaged: " + (", ".join(f"{c['name']} via {c['channel']} on {c['date']}" for c in row["contacts"]) or "nobody yet"))
    print(f"follow-ups sent: {len(row.get('followups', []))} | next follow-up due: {row['followup_due'] or 'n/a'}")


def cmd_followups(a):
    from .tracker import followups
    rows = followups()
    print("no follow-ups due" if not rows else "\n".join(f"{r['due']}  {r['company']} / {r['role']}  ({r['status']}; contacts: {', '.join(r['contacts']) or '-'})" for r in rows))


def cmd_tracker(a):
    from .tracker import TRACKER_MD, _load, _save
    _save(_load())
    print(rel(TRACKER_MD))


def cmd_radar(a):
    from .gaps import radar
    for i, r in enumerate(radar(a.top), 1):
        print(f"{i:>2}. {r['term']}  demand={r['score']}  jobs={len(r['apps'])}  required_in={r['required_in']}  [{r['status']}]")


def cmd_recruiters(a):
    from .outreach import recruiters
    r = recruiters(app_dir(a.app))
    print(f"{len(r.contacts)} contacts valid; best first: {r.best_first or '-'}; wrote recruiters.md")


def cmd_contacts(a):
    from .contacts import summary
    print(summary(app_dir(a.app)))


def cmd_outreach(a):
    from .outreach import outreach
    _p(outreach(app_dir(a.app)))


def cmd_followup(a):
    from .outreach import followup
    _p(followup(app_dir(a.app)))


def cmd_prep(a):
    """Deterministic context for the interview-prep skill."""
    from .bank import _plain, load_bank
    from .schemas import Content, JDKeywords
    from .submitted import content_path, info
    from .util import load_yaml
    app = app_dir(a.app)
    bank = load_bank()
    content = Content.model_validate(_plain(load_yaml(content_path(app))))     # the copy the employer has, if frozen
    jd = JDKeywords.model_validate(load_json(app / "jd_keywords.json"))
    snap = info(app)
    out = [f"INTERVIEW PREP CONTEXT: {jd.title} at {jd.company}",
           f"RESUME VERSION: the copy submitted on {snap['date']} (submitted/{snap['resume']})" if snap
           else "RESUME VERSION: the working copy (nothing has been marked as sent yet)",
           "", "ON THE RESUME (expect questions on every line):"]
    for r in [*content.experience, *content.projects]:
        it = bank.items[r.id]
        out += [f"## {it.title} ({it.org})", *[f"  bullet: {b}" for b in r.bullets],
                *[f"  fact: {f.text}" for f in it.usable_facts()], *[f"  RISK: {x}" for x in it.interview_risks]]
    out += ["", "POSTING ASKS FOR (status in your bank):"]
    for k in sorted(jd.keywords, key=lambda k: ("required", "preferred", "nice").index(k.importance)):
        if k.category != "soft":
            out.append(f"  {k.term} [{k.importance}] -> {bank.status_of(k.term, k.aliases)}")
    out += ["", "RESPONSIBILITIES: " + "; ".join(jd.responsibilities)]
    if jd.blockers:
        out.append("FLAGS: " + "; ".join(jd.blockers))
    print("\n".join(out))


def cmd_posting(a):
    from . import posting
    app = app_dir(a.app)
    print(posting.line(posting.record(app, a.set, a.evidence or "") if a.set else posting.check(app, force=a.force)))


def cmd_insights(a):
    from .insights import text
    print(text())


def cmd_schema(a):
    from .onboard import SCHEMA
    print(SCHEMA)


def cmd_import_check(a):
    from .onboard import import_check, summary
    print(summary(import_check()))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ra", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("schema", help="the shape of every bank file, with notes").set_defaults(f=cmd_schema)
    sub.add_parser("import-check", help="validate a freshly imported bank and trace it back to the uploaded text").set_defaults(f=cmd_import_check)

    s = sub.add_parser("bank", help="print the bank compactly (for the tailor)"); s.add_argument("--item"); s.set_defaults(f=cmd_bank)
    s = sub.add_parser("new", help="create an application folder")
    for opt in ("--company", "--role", "--link", "--req-id", "--jd-file"):
        s.add_argument(opt)
    s.set_defaults(f=cmd_new)
    for name, fn, hlp in [("relocate", cmd_relocate, "move an _inbox app into Company/Role after /analyze"),
                          ("gapcheck", cmd_gapcheck, "sweep + JD frequency + classify keywords vs bank -> gaps.json, fit.json"),
                          ("fit", cmd_fit, "pre-tailor fit verdict and honest ceiling -> fit.json"),
                          ("answer", cmd_answer, "apply answers.json to the bank"),
                          ("build", cmd_build, "render + compile the resume"),
                          ("truth", cmd_truth, "truth gate only"),
                          ("contacts", cmd_contacts, "known contacts at this company and who was already messaged"),
                          ("recruiters", cmd_recruiters, "validate recruiters.json -> recruiters.md (+ company memory)"),
                          ("outreach", cmd_outreach, "lint outreach.json -> outreach.md + cover letter PDF"),
                          ("followup", cmd_followup, "lint followup.json -> followup.md"),
                          ("trackinfo", cmd_trackinfo, "print this application's tracker row"),
                          ("prep", cmd_prep, "print interview-prep context (resume lines, facts, risks, gaps)")]:
        s = sub.add_parser(name, help=hlp); s.add_argument("app"); s.set_defaults(f=fn)
    s = sub.add_parser("check", help="LaTeX build + truth gate + ATS score -> ats_report.*")
    s.add_argument("app"); s.add_argument("--restore-best", action="store_true",
                                          help="put back the best-scoring content.yaml of this tailor run")
    s.set_defaults(f=cmd_check)
    s = sub.add_parser("track", help="update tracker status / log a contact or a follow-up")
    s.add_argument("app"); s.add_argument("--status"); s.add_argument("--contacted", metavar="NAME")
    s.add_argument("--followed-up", action="store_true")
    s.add_argument("--url"); s.add_argument("--channel", default="linkedin"); s.add_argument("--date"); s.add_argument("--note")
    s.set_defaults(f=cmd_track)
    s = sub.add_parser("posting", help="is the posting still up? (free link check, cached in posting.json)")
    s.add_argument("app"); s.add_argument("--force", action="store_true", help="check again now")
    s.add_argument("--set", choices=["open", "closed", "unknown"], help="record what you read on the page yourself")
    s.add_argument("--evidence", help="the page's own words, with --set")
    s.set_defaults(f=cmd_posting)
    sub.add_parser("answered", help="terms the user already settled (so postings don't ask again)").set_defaults(f=cmd_answered)
    sub.add_parser("followups", help="list follow-ups due").set_defaults(f=cmd_followups)
    sub.add_parser("tracker", help="re-render TRACKER.md").set_defaults(f=cmd_tracker)
    sub.add_parser("insights", help="outcome analytics across applications").set_defaults(f=cmd_insights)
    s = sub.add_parser("radar", help="skill-gap radar across applications"); s.add_argument("--top", type=int, default=25); s.set_defaults(f=cmd_radar)

    a = ap.parse_args(argv)
    try:
        a.f(a)
    except FileNotFoundError as e:
        if "profile.yaml" in str(e):
            raise SystemExit("There is no bank yet (bank/profile.yaml is missing). Open the app and finish setup first.") from None
        raise


if __name__ == "__main__":
    main()
