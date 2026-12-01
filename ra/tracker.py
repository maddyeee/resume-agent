"""Application tracker: applications/tracker.json is the source of truth; TRACKER.md is rendered from it."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from .util import APPS, config, dump_json, load_json, today

TRACKER_JSON = APPS / "tracker.json"
TRACKER_MD = APPS / "TRACKER.md"
STATUSES = ["drafting", "ready", "applied", "contacted", "replied", "interviewing", "offer", "rejected",
            "withdrawn", "skipped"]
SUBMITTED = {"applied", "contacted", "replied", "interviewing", "offer", "rejected"}   # the application went out
POSITIVE = {"replied", "interviewing", "offer"}                                        # someone responded


def app_id(app: Path) -> str:
    return str(app.resolve().relative_to(APPS.resolve()))


def _load() -> dict:
    return load_json(TRACKER_JSON, {"apps": []})


def _save(data: dict) -> None:
    APPS.mkdir(exist_ok=True)
    dump_json(data, TRACKER_JSON)
    TRACKER_MD.write_text(render(data), encoding="utf-8")


def _find(data: dict, aid: str) -> dict | None:
    return next((a for a in data["apps"] if a["id"] == aid), None)


def _row(data: dict, app: Path) -> dict:
    row = _find(data, app_id(app))
    if not row:
        raise SystemExit(f"{app_id(app)} not in tracker")
    return row


def add(app: Path, meta: dict) -> None:
    data = _load()
    aid = app_id(app)
    if not _find(data, aid):
        data["apps"].insert(0, {
            "id": aid, "company": meta.get("company", ""), "role": meta.get("role", ""), "link": meta.get("link", ""),
            "req_id": meta.get("req_id", ""), "created": today(), "status": "drafting",
            "history": [{"status": "drafting", "date": today()}], "score": None, "passed": False,
            "contacts": [], "followups": [], "notes": "",
        })
        _save(data)


def find_link(link: str) -> dict | None:
    """An existing application for the same posting link (ignoring trailing slashes and query strings)."""
    def norm(u: str) -> str:
        return (u or "").split("?")[0].rstrip("/").lower()
    if not norm(link):
        return None
    return next((r for r in _load()["apps"] if norm(r.get("link", "")) == norm(link)), None)


def rename(old: str, new: str, **fields) -> None:
    data = _load()
    row = _find(data, old)
    if row:
        row["id"] = new
        row.update({k: v for k, v in fields.items() if v})
        _save(data)


def set_fields(app: Path, **fields) -> None:
    data = _load()
    row = _find(data, app_id(app))
    if row:
        row.update(fields)
        if fields.get("passed") and row["status"] == "drafting":
            row["status"] = "ready"
            row["history"].append({"status": "ready", "date": today()})
        _save(data)


def _freeze(app: Path, row: dict, replace: bool = False, date: str | None = None) -> None:
    """The first time an application goes out, keep a copy of exactly what was sent (see ra/submitted.py)."""
    if row.get("submitted") and not replace:
        return
    from .submitted import freeze
    info = freeze(app, replace=replace, date=date)
    if info:
        row["submitted"] = {"date": info["date"], "score": info["score"]}


def set_status(app: Path, status: str, date: str | None = None, note: str = "") -> None:
    if status not in STATUSES:
        raise SystemExit(f"status must be one of {STATUSES}")
    data = _load()
    row = _row(data, app)
    if row["status"] != status:
        row["status"] = status
        row["history"].append({"status": status, "date": date or today()})
    if note:
        row["notes"] = (row.get("notes", "") + f" [{date or today()}] {note}").strip()
    if status in SUBMITTED:
        _freeze(app, row, date=date)
    _save(data)


def refreeze(app: Path) -> bool:
    """Replace the submitted copy with the current resume (you re-sent a newer version)."""
    data = _load()
    row = _row(data, app)
    _freeze(app, row, replace=True)
    _save(data)
    return bool(row.get("submitted"))


def contacted(app: Path, name: str, url: str = "", channel: str = "linkedin", date: str | None = None) -> None:
    data = _load()
    row = _row(data, app)
    row["contacts"].append({"name": name, "url": url, "channel": channel, "date": date or today()})
    if row["status"] in ("drafting", "ready", "applied"):
        row["status"] = "contacted"
        row["history"].append({"status": "contacted", "date": date or today()})
    _freeze(app, row, date=date)                   # a first message usually carries the resume
    _save(data)


def followed_up(app: Path, date: str | None = None) -> None:
    """Log that a follow-up was sent: restarts the follow-up clock, up to max_followups."""
    data = _load()
    row = _row(data, app)
    row.setdefault("followups", []).append(date or today())
    _save(data)


def _add_business_days(d: dt.date, n: int) -> dt.date:
    while n > 0:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def followup_due(row: dict) -> str | None:
    cfg = config()
    if row["status"] not in ("applied", "contacted"):
        return None
    if len(row.get("followups", [])) >= int(cfg.get("max_followups", 2)):
        return None
    dates = [h["date"] for h in row["history"] if h["status"] in ("applied", "contacted")]
    dates += [c["date"] for c in row.get("contacts", [])] + list(row.get("followups", []))
    if not dates:
        return None
    last = dt.date.fromisoformat(max(dates))
    return _add_business_days(last, int(cfg.get("followup_business_days", 5))).isoformat()


def followups() -> list[dict]:
    out = []
    for row in _load()["apps"]:
        due = followup_due(row)
        if due and due <= today():
            out.append({"id": row["id"], "company": row["company"], "role": row["role"], "due": due,
                        "status": row["status"], "contacts": [c["name"] for c in row.get("contacts", [])],
                        "sent": len(row.get("followups", []))})
    return out


def was_submitted(row: dict) -> bool:
    return row["status"] in SUBMITTED or any(h["status"] in SUBMITTED for h in row.get("history", []))


def got_response(row: dict) -> bool:
    return row["status"] in POSITIVE or any(h["status"] in POSITIVE for h in row.get("history", []))


def render(data: dict | None = None) -> str:
    data = data or _load()
    lines = ["# Application tracker", "", "_Generated from tracker.json by `ra`. Change status in the web UI or with "
             "`ra track`._", "", "| Company | Role | Added | Score | Status | Contacts | Follow-up due | Link |",
             "|---|---|---|---:|---|---|---|---|"]
    for r in data["apps"]:
        score = "" if r.get("score") is None else f"{r['score']}{' ✅' if r.get('passed') else ''}"
        link = f"[posting]({r['link']})" if r.get("link") else ""
        contacts = ", ".join(c["name"] for c in r.get("contacts", []))
        lines.append(f"| {r['company']} | [{r['role']}]({r['id']}) | {r['created']} | {score} | {r['status']} | "
                     f"{contacts} | {followup_due(r) or ''} | {link} |")
    return "\n".join(lines) + "\n"


def get(app: Path) -> dict | None:
    row = _find(_load(), app_id(app))
    if row:
        row["followup_due"] = followup_due(row)
    return row


def all_rows() -> list[dict]:
    rows = _load()["apps"]
    for r in rows:
        r["followup_due"] = followup_due(r)
    return rows
