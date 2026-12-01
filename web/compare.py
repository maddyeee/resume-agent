"""Keywords in context: the posting and the resume text side by side, with every JD keyword marked.

Marks are built on the server with the same matcher the scorer uses, so what lights up here is exactly
what counted. Each <mark> carries data-k (the keyword index); the browser only toggles classes.
"""
from __future__ import annotations

from pathlib import Path

from markupsafe import Markup, escape

from ra.bank import _plain, load_bank
from ra.schemas import JDKeywords
from ra.textmatch import normalize, term_regex, vocab
from ra.util import load_json, load_yaml


def _mark(line: str, forms: list[tuple[str, int]], cls: dict[int, str], counts: dict[int, int]) -> Markup:
    text = normalize(line)
    work, spans = text, []
    for form, k in forms:                                   # longest forms first; matched text is masked out
        rx = term_regex(form)
        for m in rx.finditer(work):
            spans.append((m.start(), m.end(), k))
        work = rx.sub(lambda m: " " * len(m.group(0)), work)
    out, pos = [], 0
    for s, e, k in sorted(spans):
        counts[k] = counts.get(k, 0) + 1
        out += [escape(text[pos:s]), Markup(f'<mark data-k="{k}" class="{cls.get(k, "")}">'), escape(text[s:e]), Markup("</mark>")]
        pos = e
    out.append(escape(text[pos:]))
    return Markup("").join(out)


def _jd_text(app: Path) -> str:
    md = (app / "jd.md").read_text(encoding="utf-8") if (app / "jd.md").exists() else ""
    return md.split("## Job description", 1)[-1].strip()


def _resume_blocks(app: Path) -> list[tuple[str, list[str]]]:
    p = app / "content.yaml"
    if not p.exists():
        return []
    c = _plain(load_yaml(p))
    items = load_bank().items
    blocks = [("Summary", [c.get("summary", "")])]
    for sec in ("experience", "projects"):
        for e in c.get(sec) or []:
            it = items.get(e["id"])
            blocks.append((e.get("title") or (it.title if it else e["id"]), list(e.get("bullets") or [])))
    blocks.append(("Technical skills", [f"{g['label']}: {', '.join(g['items'])}" for g in c.get("skills") or []]))
    return blocks


def build(app: Path) -> dict | None:
    if not (app / "jd_keywords.json").exists():
        return None
    jd = JDKeywords.model_validate(load_json(app / "jd_keywords.json"))
    kws = [k for k in jd.keywords if k.category != "soft"]
    v = vocab()
    forms = sorted({(f, i) for i, k in enumerate(kws) for f in {k.term, *k.aliases, *v.forms(k.term)} if f.strip()},
                   key=lambda x: -len(x[0]))
    blocks = _resume_blocks(app)

    # pass 1 on the resume to learn which keywords are present, then mark both panes with hit/miss classes
    seen: dict[int, int] = {}
    for _title, lines in blocks:
        for ln in lines:
            _mark(ln, forms, {}, seen)
    cls = {i: ("hit" if seen.get(i) else "miss") + (" req" if k.importance == "required" else "") for i, k in enumerate(kws)}

    resume_counts: dict[int, int] = {}
    resume = [{"title": t, "lines": [_mark(ln, forms, cls, resume_counts) for ln in lines]} for t, lines in blocks]
    jd_counts: dict[int, int] = {}
    posting = [_mark(ln, forms, cls, jd_counts) for ln in _jd_text(app).splitlines() if ln.strip()]
    chips = [{"k": i, "term": k.term, "importance": k.importance, "hit": bool(seen.get(i)),
              "on_resume": resume_counts.get(i, 0), "in_posting": jd_counts.get(i, 0)} for i, k in enumerate(kws)]
    order = {"required": 0, "preferred": 1, "nice": 2}
    chips.sort(key=lambda c: (c["hit"], order[c["importance"]]))        # missing first, most important first
    return {"chips": chips, "posting": posting, "resume": resume, "has_resume": bool(blocks)}
