"""Is the posting still up? A free check before a follow-up is drafted (no Claude run).

It only ever requests the job link you saved. Job boards differ, so the answer is one of:
open (the board still lists it), closed (the board says it is gone), unknown (the page can't be read by a
script, which is common for JavaScript-only pages). A closed posting is not a rejection: companies often take
the page down once they have enough applicants. It changes how a follow-up should be worded, so it is shown.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path

from .util import dump_json, load_json

UA = "Mozilla/5.0 (compatible; posting-check/1.0)"
TIMEOUT = 10
CLOSED_PHRASES = [
    "no longer accepting applications", "no longer available", "no longer open", "no longer posted",
    "position has been filled", "job has been filled", "this job has expired", "posting has expired",
    "job posting has closed", "this position is closed", "this job is closed", "job not found",
    "the job you are looking for", "the page you are looking for doesn't exist", "this requisition is closed",
]


def _ctx() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _get(url: str, accept: str = "text/html,*/*") -> tuple[int, str, str]:
    """-> (http status, final url, body text). Status 0 means the request itself failed."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept, "Accept-Language": "en-US,en"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_ctx()) as r:
            return r.status, r.geturl(), r.read(600_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, url, ""
    except Exception as e:                       # DNS, TLS, timeout: we simply don't know
        return 0, url, f"{type(e).__name__}"


def _workday(url: str) -> tuple[str, str] | None:
    m = re.match(r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/?]+)/(job/[^?]+?)(?:/apply.*)?(?:\?.*)?$", url)
    if not m:
        return None
    tenant, wd, site, path = m.groups()
    code, _final, body = _get(f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/{path}", "application/json")
    if code in (404, 410):
        return "closed", f"Workday no longer has this job (HTTP {code})"
    if code != 200:
        return None
    try:
        info = json.loads(body).get("jobPostingInfo") or {}
    except json.JSONDecodeError:
        return None
    if not info:
        return None
    if info.get("posted") is False or info.get("canApply") is False:
        return "closed", "Workday lists the job as not open for applications"
    return "open", "Workday still lists the job" + (f" ({info['postedOn']})" if info.get("postedOn") else "")


def _ashby(url: str) -> tuple[str, str] | None:
    m = re.match(r"https://jobs\.ashbyhq\.com/([^/?]+)/([0-9a-f-]{36})", url)
    if not m:
        return None
    code, _final, body = _get(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}", "application/json")
    if code != 200:
        return None
    try:
        ids = {j.get("id") for j in json.loads(body).get("jobs", [])}
    except json.JSONDecodeError:
        return None
    if not ids:
        return None
    return ("open", "Ashby still lists the job") if m.group(2) in ids else ("closed", "the job is no longer on the company's Ashby board")


def classify(url: str, code: int, final: str, body: str, title: str = "") -> tuple[str, str]:
    """Generic page rules, used when no board-specific API answered."""
    if code in (404, 410):
        return "closed", f"the link returns HTTP {code}"
    if code == 0:
        return "unknown", f"couldn't reach the site ({body or 'network error'})"
    if code != 200:
        return "unknown", f"the site answered HTTP {code}"
    if "greenhouse.io" in url and "error=true" in final:
        return "closed", "Greenhouse redirected to the board's 'job not found' page"
    text = re.sub(r"<[^>]+>", " ", body).lower()
    for phrase in CLOSED_PHRASES:
        if phrase in text:
            return "closed", f"the page says “{phrase}”"
    words = [w for w in re.findall(r"[a-z]+", title.lower()) if len(w) > 3]
    if words and all(w in text for w in words):
        return "open", "the page still shows the job title"
    return "unknown", "the page loads, but a script can't read whether the job is still open"


def check(app: Path, force: bool = False, max_age_hours: float = 12) -> dict:
    """Cached in posting.json; re-checked when older than max_age_hours or when force is set."""
    path = app / "posting.json"
    old = load_json(path)
    now = dt.datetime.now()
    if old and not force:
        try:
            if (now - dt.datetime.fromisoformat(old["checked"])).total_seconds() < max_age_hours * 3600:
                return old
        except (KeyError, ValueError):
            pass
    meta = load_json(app / "meta.json", {}) or {}
    jd = load_json(app / "jd_keywords.json", {}) or {}
    url = (meta.get("link") or "").strip()
    if not url.lower().startswith("http"):
        res = ("unknown", "no link was saved for this posting")
    else:
        res = _workday(url) or _ashby(url)
        if res is None:
            res = classify(url, *_get(url), title=jd.get("title_core") or meta.get("role") or "")
    out = {"status": res[0], "evidence": res[1], "checked": now.isoformat(timespec="minutes"), "url": url, "by": "link check"}
    dump_json(out, path)
    return out


def record(app: Path, status: str, evidence: str) -> dict:
    """Set by the follow-up skill after reading a page the script couldn't."""
    if status not in ("open", "closed", "unknown"):
        raise SystemExit("status must be open, closed or unknown")
    out = {"status": status, "evidence": evidence.strip() or "read from the posting page",
           "checked": dt.datetime.now().isoformat(timespec="minutes"),
           "url": (load_json(app / "meta.json", {}) or {}).get("link", ""), "by": "page read"}
    dump_json(out, app / "posting.json")
    return out


def line(p: dict) -> str:
    return f"POSTING {p['status'].upper()}: {p['evidence']} (checked {p['checked'].replace('T', ' ')})"
