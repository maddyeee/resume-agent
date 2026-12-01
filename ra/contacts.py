"""Company-level contact memory.

People found for one role are kept in applications/<Company>/contacts.json, so the next role at the same
company starts from them (fewer searches) and you never message the same person twice by accident.
"""
from __future__ import annotations

from pathlib import Path

from . import tracker
from .util import dump_json, load_json, today


def company_file(app: Path) -> Path:
    return app.parent / "contacts.json"


def _key(c: dict) -> str:
    return (c.get("linkedin_url") or "").split("?")[0].rstrip("/").lower() or c.get("name", "").strip().lower()


def merge(app: Path, found: list[dict]) -> int:
    """Upsert this application's contacts into the company memory. Returns the memory size."""
    if app.parent.name == "_inbox":
        return 0
    path = company_file(app)
    data = load_json(path, {"contacts": []})
    by_key = {_key(c): c for c in data["contacts"]}
    for c in found:
        k = _key(c)
        if not k:
            continue
        old = by_key.get(k, {})
        roles = sorted({*old.get("roles", []), app.name})
        by_key[k] = {**old, **c, "first_seen": old.get("first_seen", today()), "last_seen": today(), "roles": roles}
    data["contacts"] = list(by_key.values())
    dump_json(data, path)
    return len(data["contacts"])


def messaged(app: Path, include_self: bool = True) -> dict[str, list[dict]]:
    """{lowercased name: [{date, channel, role}]} for everyone already contacted at this company."""
    out: dict[str, list[dict]] = {}
    company, me = app.parent.name, tracker.app_id(app) if app.exists() else ""
    for row in tracker._load()["apps"]:
        if row["id"].split("/")[0] != company or (not include_self and row["id"] == me):
            continue
        for c in row.get("contacts", []):
            out.setdefault(c["name"].strip().lower(), []).append(
                {"date": c["date"], "channel": c.get("channel", ""), "role": row.get("role") or row["id"]})
    return out


def known(app: Path) -> list[dict]:
    sent = messaged(app)
    out = []
    for c in load_json(company_file(app), {"contacts": []})["contacts"]:
        out.append({**c, "messaged": sent.get(c.get("name", "").strip().lower(), [])})
    return out


def summary(app: Path) -> str:
    people = known(app)
    if not people:
        return "No known contacts at this company yet. Run the full search."
    lines = [f"KNOWN CONTACTS at {app.parent.name} ({len(people)}); reuse the relevant ones with their original "
             "source_url, and search only for people specific to this role:"]
    for c in people:
        sent = "; ".join(f"messaged {m['date']} about {m['role']}" for m in c["messaged"]) or "not messaged yet"
        lines.append(f"- {c['name']} | {c.get('title', '')} | {c.get('category', '')} | {c.get('confidence', '')} | "
                     f"{c.get('linkedin_url', '')} | source {c.get('source_url', '')} | last seen {c.get('last_seen', '')} | {sent}")
    return "\n".join(lines)
