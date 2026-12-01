"""Small, safe edits to the bank from the web UI (you, not Claude): confirm or reject unverified items,
add a fact or a term, set profile links. Every edit is validated by reloading the bank and logged in facts.md;
a failed validation restores the file."""
from __future__ import annotations

from .bank import BANK, item_path, load_bank
from .gaps import _append_log, _decline
from .textmatch import contains
from .util import dump_yaml, load_yaml, today


class BankEditError(ValueError):
    pass


def _apply(path, mutate, log: str) -> None:
    before = path.read_text(encoding="utf-8")
    y = load_yaml(path)
    mutate(y)
    dump_yaml(y, path)
    try:
        load_bank()
    except Exception as e:                       # schema broke: put the file back
        path.write_text(before, encoding="utf-8")
        raise BankEditError(f"That edit would make the bank invalid: {e}") from e
    _append_log([log])


def _no_excluded(text: str) -> None:
    for term in load_bank().excluded_terms:
        if contains(term, text):
            raise BankEditError(f"'{term}' is on the never-use list (bank/excluded.md). Remove it there first if that's wrong.")


def confirm(item_id: str, kind: str, text: str) -> None:
    def m(y):
        if kind == "tech":
            tu = y.get("tech_unverified") or []
            for i in [i for i, t in enumerate(tu) if str(t) == text][::-1]:
                del tu[i]
            if text.lower() not in (str(t).lower() for t in y.get("tech") or []):
                y.setdefault("tech", []).append(text)
        else:
            for f in y.get("facts") or []:
                if str(f["text"]) == text:
                    f["confidence"] = "confirmed"
                    f["source"] = f"{f.get('source', '')}; confirmed in the app {today()}".strip("; ")
    _apply(item_path(item_id), m, f"Confirmed {kind} on {item_id}: '{text}'")


def reject(item_id: str, kind: str, text: str) -> None:
    def m(y):
        seq = y.get("tech_unverified" if kind == "tech" else "facts") or []
        for i in [i for i, t in enumerate(seq) if str(t if kind == "tech" else t["text"]) == text][::-1]:
            del seq[i]
    _apply(item_path(item_id), m, f"Rejected {kind} on {item_id}: '{text}'")
    if kind == "tech" and not load_bank().where_usable(text):
        _decline(text)


def add_fact(item_id: str, text: str) -> None:
    text = " ".join(text.split())
    if len(text.split()) < 4:
        raise BankEditError("Write the fact as a full sentence: what you did, with what, and any result.")
    _no_excluded(text)
    _apply(item_path(item_id),
           lambda y: y.setdefault("facts", []).append({"text": text, "confidence": "confirmed", "source": f"added in the app {today()}"}),
           f"Added fact to {item_id}: '{text}'")


def add_tech(item_id: str, term: str) -> None:
    term = " ".join(term.split())
    if not term or len(term) > 60:
        raise BankEditError("Enter one tool, language, protocol, or method.")
    _no_excluded(term)

    def m(y):
        if term.lower() not in (str(t).lower() for t in y.get("tech") or []):
            y.setdefault("tech", []).append(term)
    _apply(item_path(item_id), m, f"Added term to {item_id}: '{term}'")


def ask_again(term: str) -> None:
    """Take a term off the no-experience list. Postings that want it will ask about it again."""
    from .gaps import undecline
    if not undecline(term):
        raise BankEditError(f"'{term}' is not on the no-experience list.")


def set_links(linkedin: str, github: str) -> None:
    def clean(u: str) -> str:
        return u.strip().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
    linkedin, github = clean(linkedin), clean(github)
    if linkedin and "linkedin.com/in/" not in linkedin:
        raise BankEditError("The LinkedIn link should look like linkedin.com/in/your-handle.")
    if github and not github.startswith("github.com/"):
        raise BankEditError("The GitHub link should look like github.com/your-handle.")

    def m(y):
        y["linkedin"], y["github"] = linkedin, github
    _apply(BANK / "profile.yaml", m, f"Profile links set: linkedin='{linkedin}' github='{github}'")


_PROFILE_TEXT = ("name", "email", "phone", "location", "linkedin", "github", "website", "resources")
_ITEM_TEXT = ("title", "org", "location", "start", "end", "date_label")


def set_profile(fields: dict) -> None:
    """Name, contact details, links, target roles, years of experience: whatever the form sent."""
    def clean_url(u: str) -> str:
        return u.strip().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")

    def m(y):
        for k in _PROFILE_TEXT:
            if k in fields:
                v = " ".join(str(fields[k]).split())
                y[k] = clean_url(v) if k in ("linkedin", "github", "website") else v
        if "target_roles" in fields:
            roles = fields["target_roles"]
            y["target_roles"] = [r.strip() for r in (roles.split(",") if isinstance(roles, str) else roles) if r.strip()]
        if str(fields.get("years_experience", "")).strip():
            try:
                y["years_experience"] = float(fields["years_experience"])
            except ValueError:
                raise BankEditError("Years of experience must be a number, for example 2 or 2.5.") from None
    if "name" in fields and not str(fields["name"]).strip():
        raise BankEditError("Your name can't be empty.")
    if "email" in fields and "@" not in str(fields["email"]):
        raise BankEditError("That email address doesn't look right.")
    _apply(BANK / "profile.yaml", m, "Profile details updated")


def set_item(item_id: str, fields: dict) -> None:
    """Title, employer or context, place and dates of one job or project."""
    def m(y):
        for k in _ITEM_TEXT:
            if k in fields:
                y[k] = " ".join(str(fields[k]).split())
        if not str(y.get("title", "")).strip():
            raise BankEditError("The title can't be empty.")
    _apply(item_path(item_id), m, f"Details of {item_id} updated")


def set_rules(text: str) -> None:
    """The person's standing instructions for every resume (bank/rules.md), replaced as a whole."""
    (BANK / "rules.md").write_text(text.strip() + "\n", encoding="utf-8")
    _append_log(["Standing rules updated"])


def add_certification(name: str, issuer: str = "", date: str = "") -> None:
    name = " ".join(name.split())
    if not name or len(name) > 90:
        raise BankEditError("Enter the licence or certification as you would write it on a resume.")
    _no_excluded(name)

    def m(y):
        if name.lower() not in (str(c.get("name", "")).lower() for c in y.get("certifications") or []):
            y.setdefault("certifications", []).append({k: v for k, v in (("name", name), ("issuer", " ".join(issuer.split())),
                                                                       ("date", " ".join(date.split()))) if v})
    _apply(BANK / "profile.yaml", m, f"Added certification: '{name}'")


def remove_certification(name: str) -> None:
    def m(y):
        y["certifications"] = [c for c in y.get("certifications") or [] if str(c.get("name")) != name]
    _apply(BANK / "profile.yaml", m, f"Removed certification: '{name}'")
