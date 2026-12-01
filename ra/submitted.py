"""A frozen copy of what was actually sent.

The resume stays editable after you apply (browser edits, a re-tailor for a similar role). Without a snapshot,
the PDF in the folder slowly stops being the one the employer has, and that is the one an interviewer will
ask about. Marking an application applied (or messaging someone) copies the sent files into `submitted/`.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from .util import dump_json, load_json, today

DIR = "submitted"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _resume_pdf(app: Path) -> Path | None:
    base = (load_json(app / "meta.json", {}) or {}).get("resume_base")
    if base and (app / f"{base}.pdf").exists():
        return app / f"{base}.pdf"
    return next(iter(sorted(app.glob("*_Resume_*.pdf"))), None)


def info(app: Path) -> dict | None:
    return load_json(app / DIR / "info.json")


def freeze(app: Path, replace: bool = False, date: str | None = None) -> dict | None:
    """Copy the resume (PDF + LaTeX + fields), its report, and the cover letter into submitted/.
    Returns the snapshot info, or None if there is nothing to freeze or a snapshot already exists."""
    pdf = _resume_pdf(app)
    if pdf is None or (info(app) and not replace):
        return None
    dest = app / DIR
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir()
    wanted = [pdf, pdf.with_suffix(".tex"), app / "content.yaml", app / "ats_report.json", app / "ats_report.md",
              *sorted(app.glob("*_CoverLetter_*.pdf"))]
    files = []
    for f in wanted:
        if f.exists():
            shutil.copy2(f, dest / f.name)
            files.append(f.name)
    rep = load_json(app / "ats_report.json", {}) or {}
    data = {"date": date or today(), "resume": pdf.name, "score": rep.get("score"), "passed": bool(rep.get("passed")),
            "sha256": _sha(pdf), "files": files}
    dump_json(data, dest / "info.json")
    return data


def changed_since(app: Path) -> bool:
    """True when the working resume PDF is no longer the one that was sent."""
    snap, pdf = info(app), _resume_pdf(app)
    return bool(snap and pdf and _sha(pdf) != snap.get("sha256"))


def content_path(app: Path) -> Path:
    """The fields behind the resume the employer has, if frozen; otherwise the working copy."""
    p = app / DIR / "content.yaml"
    return p if p.exists() else app / "content.yaml"
