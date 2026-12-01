"""Outcome analytics: which applications got a response, split by things you can change next time."""
from __future__ import annotations

from . import tracker
from .bank import _plain, load_bank
from .submitted import content_path
from .util import APPS, load_json, load_yaml

MIN_SAMPLE = 10      # below this many submitted applications, patterns are mostly noise


def _group(rows: list[dict], key) -> list[dict]:
    """key(row) -> label or list of labels. Returns [{label, n, positive, rate}] sorted by n."""
    agg: dict[str, list[int]] = {}
    for r in rows:
        labels = key(r)
        for label in ([labels] if isinstance(labels, str) else labels):
            if label:
                a = agg.setdefault(label, [0, 0])
                a[0] += 1
                a[1] += tracker.got_response(r)
    return [{"label": k, "n": n, "positive": p, "rate": round(100 * p / n) if n else 0}
            for k, (n, p) in sorted(agg.items(), key=lambda kv: -kv[1][0])]


def _score_band(r: dict) -> str:
    s = (r.get("submitted") or {}).get("score")          # the version that went out, not later edits
    s = r.get("score") if s is None else s
    if s is None:
        return "no score"
    return "95 and up" if s >= 95 else "90 to 94.9" if s >= 90 else "under 90"


def _projects(r: dict) -> list[str]:
    p = content_path(APPS / r["id"])
    if not p.exists():
        return []
    items = load_bank().items
    content = _plain(load_yaml(p))
    return [items[e["id"]].title if e["id"] in items else e["id"] for e in content.get("projects", [])]


def _first_contact_type(r: dict) -> str:
    if not r.get("contacts"):
        return ""
    rec = load_json(APPS / r["id"] / "recruiters.json", {}) or {}
    cats = {c["name"].strip().lower(): c["category"].replace("_", " ") for c in rec.get("contacts", [])}
    return cats.get(r["contacts"][0]["name"].strip().lower(), "other")


def compute() -> dict:
    rows = tracker.all_rows()
    sent = [r for r in rows if tracker.was_submitted(r)]
    reached = lambda *st: sum(1 for r in sent if r["status"] in st or any(h["status"] in st for h in r["history"]))
    return {
        "enough": len(sent) >= MIN_SAMPLE, "min_sample": MIN_SAMPLE,
        "funnel": [
            {"label": "Tracked", "n": len(rows)},
            {"label": "Skipped after the fit check", "n": sum(1 for r in rows if r["status"] == "skipped")},
            {"label": "Applied", "n": len(sent)},
            {"label": "Got a response", "n": sum(1 for r in sent if tracker.got_response(r))},
            {"label": "Interviewing or further", "n": reached("interviewing", "offer")},
            {"label": "Offers", "n": reached("offer")},
            {"label": "Rejected", "n": reached("rejected")},
        ],
        "groups": [
            {"title": "By ATS score", "rows": _group(sent, _score_band)},
            {"title": "By outreach", "rows": _group(sent, lambda r: "Messaged someone" if r.get("contacts") else "Applied only")},
            {"title": "By first person contacted", "rows": _group(sent, _first_contact_type)},
            {"title": "By project on the resume", "rows": _group(sent, _projects)},
        ],
    }


def text() -> str:
    d = compute()
    out = ["FUNNEL: " + ", ".join(f"{f['label']} {f['n']}" for f in d["funnel"])]
    if not d["enough"]:
        out.append(f"(Fewer than {d['min_sample']} submitted applications: treat the splits below as anecdotes.)")
    for g in d["groups"]:
        out.append(g["title"] + ": " + ("; ".join(f"{r['label']} {r['positive']}/{r['n']} ({r['rate']}%)" for r in g["rows"]) or "no data"))
    return "\n".join(out)
