"""Create an application folder (and move it once /analyze knows the company and title)."""
from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

from . import tracker
from .util import APPS, dump_json, load_json, rel, slug, today


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while (p.parent / f"{p.name}_{i}").exists():
        i += 1
    return p.parent / f"{p.name}_{i}"


def _role_folder(role: str, req_id: str) -> str:
    """Role (shortened if long) plus the whole req id: the id is what tells two similar roles apart."""
    req = slug(req_id, 24) if req_id.strip() else ""
    return "_".join(x for x in (slug(role, 56), req) if x)


def new(company: str, role: str, link: str, jd_text: str, req_id: str = "") -> Path:
    company, role = (company or "").strip(), (role or "").strip()
    if company and role:
        folder = _unique(APPS / slug(company, 40) / _role_folder(role, req_id))
    else:
        folder = _unique(APPS / "_inbox" / dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True)
    (folder / "jd.md").write_text(
        f"# {role or 'Untitled role'} at {company or 'Unknown company'}\n\n"
        f"- Link: {link or 'n/a'}\n- Req ID: {req_id or 'n/a'}\n- Added: {today()}\n\n"
        f"## Job description\n\n{jd_text.strip()}\n",
        encoding="utf-8",
    )
    meta = {"company": company, "role": role, "link": link, "req_id": req_id, "created": today(),
            "company_slug": folder.parent.name if company else "", "role_slug": folder.name if role else ""}
    dump_json(meta, folder / "meta.json")
    tracker.add(folder, meta)
    return folder


def relocate(app: Path) -> Path:
    """After /analyze: fill company/role from jd_keywords.json and move _inbox folders into place."""
    meta = load_json(app / "meta.json", {})
    jd = load_json(app / "jd_keywords.json", {})
    company = meta.get("company") or jd.get("company", "")
    role = meta.get("role") or jd.get("title", "")
    req_id = meta.get("req_id") or jd.get("req_id", "")
    if not (company and role):
        raise SystemExit("jd_keywords.json has no company/title yet")
    meta |= {"company": company, "role": role, "req_id": req_id}
    old_id = tracker.app_id(app)
    if app.parent.name == "_inbox":
        dest = _unique(APPS / slug(company, 40) / _role_folder(role, req_id))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(app), str(dest))
        app = dest
    meta["company_slug"], meta["role_slug"] = app.parent.name, app.name
    dump_json(meta, app / "meta.json")
    tracker.rename(old_id, tracker.app_id(app), company=company, role=role, req_id=req_id, link=meta.get("link", ""))
    print(rel(app))
    return app
