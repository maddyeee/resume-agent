"""Resume source (LaTeX) -> PDF, plus page measurements.

Two files can be the source of a resume, and whichever one changed last wins:
- content.yaml (the fields the tailor and the browser form write): the template typesets it into the .tex;
- the .tex itself, edited by hand in the browser or any LaTeX editor: it is compiled as it is, and its wording
  is read back into content.yaml so the truth gate and the scorer still see every line.
Either way the PDF comes out of pdfLaTeX, and the checks run on that PDF.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import jinja2
import pymupdf
from pydantic import ValidationError

from . import layout, texparse, tools
from .bank import Bank, _plain, load_bank
from .schemas import Content
from .textmatch import normalize
from .util import TEMPLATES, dump_json, dump_yaml, load_json, load_yaml, rel, slug

PAGE_H = 792.0
MARGIN_TB = 0.43 * 72        # must match templates/resume.tex.j2 geometry
_DATE_RE = re.compile(r"^((Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{4}|\d{4}|Present)", re.I)

_TEX_MAP = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
    "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    "→": " to ", "≈": r"\textasciitilde{}", "—": "--", "–": "--",
    "’": "'", "‘": "`", "“": "``", "”": "''", "×": r"$\times$",
    "≤": r"$\le$", "≥": r"$\ge$", "²": r"\textsuperscript{2}",
}


def tex(s) -> str:
    return "".join(_TEX_MAP.get(ch, ch) for ch in str(s))


def _env() -> jinja2.Environment:
    env = jinja2.Environment(
        block_start_string=r"\BLOCK{", block_end_string="}",
        variable_start_string=r"\VAR{", variable_end_string="}",
        comment_start_string=r"\#{", comment_end_string="}",
        line_comment_prefix="%#", trim_blocks=True, lstrip_blocks=True, autoescape=False,
        undefined=jinja2.StrictUndefined, loader=jinja2.FileSystemLoader(str(TEMPLATES)),
    )
    env.filters["tex"] = tex
    return env


def load_content(app: Path) -> Content:
    p = app / "content.yaml"
    if not p.exists():
        raise SystemExit(f"{rel(p)} not found (the tailor writes it)")
    return Content.model_validate(_plain(load_yaml(p)))


def resume_basename(app: Path, bank: Bank) -> str:
    """File name of the resume (no extension). Fixed once chosen, so later runs never orphan the files."""
    meta_path = app / "meta.json"
    meta = load_json(meta_path, {}) or {}
    if meta.get("resume_base"):
        return meta["resume_base"]
    prefix = bank.profile.file_prefix
    existing = sorted(app.glob(f"{prefix}_Resume_*.tex"))
    if existing:
        base = existing[0].stem
    else:                                     # short enough to upload: AlexRivera_Resume_Acme_Backend_Engineer
        jd = load_json(app / "jd_keywords.json", {}) or {}
        company = slug(meta.get("company") or jd.get("company") or app.parent.name, 30)
        role = slug(jd.get("title_core") or meta.get("role") or app.name, 48)
        base = f"{prefix}_Resume_{company}_{role}"
    if meta_path.exists():
        dump_json(meta | {"resume_base": base}, meta_path)
    return base


def render(app: Path, content: Content, bank: Bank) -> str:
    p = bank.profile
    contact = [tex(x) for x in (p.location, p.phone) if x] + [rf"\href{{mailto:{p.email}}}{{{tex(p.email)}}}"]
    for url in (p.linkedin, p.github, p.website):
        if url:
            bare = re.sub(r"^https?://(www\.)?", "", url).rstrip("/")
            contact.append(rf"\href{{https://{bare}}}{{{tex(bare)}}}")
    education = []
    for i, e in enumerate(p.education):
        detail = []
        if e.gpa:
            detail.append(f"GPA: {e.gpa}")
        cw = content.coursework.get(e.id, [])
        if cw:
            detail.append("Relevant coursework: " + ", ".join(cw))
        notes = [{"id": n, "text": bank.items[n].compact_line} for n in content.education_notes] if i == 0 else []
        education.append({
            "id": e.id, "degree": e.degree, "school": e.school, "location": e.location,
            "date": f"{e.end} (Expected)" if e.expected else e.end,
            "detail": " | ".join(detail), "notes": notes,
        })

    def entries(rows):
        out = []
        for r in rows:
            it = bank.items[r.id]
            ctx = it.org if (it.kind == "project" and r.show_context) else ""
            title = r.title or it.title
            if it.kind == "project" and it.status == "in_progress" and "progress" not in title.lower():
                title += " (in progress)"
            out.append({"id": r.id, "title": title, "org": it.org, "location": it.location, "context": ctx,
                        "dates": it.dates(), "bullets": r.bullets})
        return out

    meta = load_json(app / "meta.json", {}) or {}
    tmpl = _env().get_template("resume.tex.j2")
    return tmpl.render(
        p=p, c=content, contact_line=r" \enspace|\enspace ".join(contact), education=education,
        experience=entries(content.experience), projects=entries(content.projects),
        sections=layout.sections(bool(content.projects), bool(p.certifications)),
        certifications=[{"name": c.name, "issuer": c.issuer,
                         "when": " ".join(x for x in (c.date, f"(expires {c.expires})" if c.expires else "") if x)}
                        for c in p.certifications],
        pdf_title=f"{p.name} Resume {meta.get('company', '')} {meta.get('role', '')}".strip(),
    )


def engine() -> str:
    """e.g. 'pdfTeX 1.40.27 (TeX Live 2025)': shown in the UI so it is clear what produced the PDF.
    "" when pdflatex is not installed. (ra.tools remembers the answer per program file.)"""
    first = tools.version("pdflatex")
    m = re.search(r"pdfTeX [\d.]+-[\d.]+-([\d.]+) \((.+?)\)", first)
    return f"pdfTeX {m.group(1)} ({m.group(2)})" if m else first


def _pdflatex(tex_path: Path) -> tuple[bool, str]:
    """Compile next to the file (aux/log go to .build/). The PDF is only published when the run succeeds."""
    build_dir = tex_path.parent / ".build"
    build_dir.mkdir(exist_ok=True)
    exe = tools.find("pdflatex")          # PATH, then TinyTeX's own folder: a Desktop shortcut has a short PATH
    if not exe:
        return False, tools.MISSING_LATEX
    cmd = [exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", "-no-shell-escape",
           f"-output-directory={build_dir}", tex_path.name]
    try:
        proc = subprocess.run(cmd, cwd=tex_path.parent, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=120, stdin=subprocess.DEVNULL, env=tools.env_beside(exe))
    except OSError:
        return False, tools.MISSING_LATEX
    except subprocess.TimeoutExpired:
        return False, "! pdflatex did not finish within 120 seconds."
    pdf = build_dir / (tex_path.stem + ".pdf")
    if proc.returncode != 0 or not pdf.exists():
        return False, proc.stdout
    shutil.copy2(pdf, tex_path.with_suffix(".pdf"))
    return True, proc.stdout


def compile_errors(log: str) -> list[dict]:
    """pdflatex output -> [{line, message}] (line 0 when TeX doesn't say where)."""
    lines, out = log.splitlines(), []
    for i, ln in enumerate(lines):
        m = re.match(r"^(?:\./)?[^:\s]*\.tex:(\d+): (.+)$", ln)
        if m:
            if not m.group(2).strip().startswith("==>"):         # "==> Fatal error occurred": says nothing new
                out.append({"line": int(m.group(1)), "message": m.group(2).strip()})
        elif ln.startswith("! "):
            where = next((re.match(r"l\.(\d+)", x) for x in lines[i + 1:i + 8] if re.match(r"l\.\d+", x)), None)
            out.append({"line": int(where.group(1)) if where else 0, "message": ln[2:].strip()})
    seen, uniq = set(), []
    for e in out:
        if (e["line"], e["message"]) not in seen:
            seen.add((e["line"], e["message"]))
            uniq.append(e)
    return uniq[:10]


def compile_tex(tex_path: Path) -> tuple[bool, str]:
    ok, log = _pdflatex(tex_path)
    if ok:
        return True, ""
    errs = compile_errors(log)
    return False, "\n".join(f"line {e['line']}: {e['message']}" if e["line"] else e["message"] for e in errs) or log[-1500:]


def measure(pdf_path: Path) -> dict:
    """Pages, how full page 1 is, and body lines holding a single stray word."""
    doc = pymupdf.open(pdf_path)
    page = doc[0]
    usable = PAGE_H - 2 * MARGIN_TB
    max_y = 0.0
    widows = []
    in_body = False
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            max_y = max(max_y, line["bbox"][3])
            # every span, including the whitespace-only ones: some fonts put each word in its own span
            text = normalize("".join(s["text"] for s in line["spans"]))
            if text.isupper() and layout.key_of(text):       # the first section heading: the header above it is not body text
                in_body = True
            bold = all(s["flags"] & 16 or "Bold" in s["font"] for s in spans)
            words = text.replace("•", "").split()
            if in_body and not bold and len(words) == 1 and not _DATE_RE.match(text) and text != "•":
                widows.append(text)
    n_pages = len(doc)
    fill = (max_y - MARGIN_TB) / usable if n_pages == 1 else 1.0 + (n_pages - 1)
    overflow_lines = 0
    if n_pages > 1:
        extra = doc[1].get_text("text").strip().splitlines()
        overflow_lines = len([ln for ln in extra if ln.strip()])
    doc.close()
    return {"pages": n_pages, "fill": round(fill, 3), "widows": widows, "overflow_lines": overflow_lines}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def template_sha() -> str:
    """Changes when templates/resume.tex.j2 does (a new font, new spacing), so old resumes can be re-typeset."""
    return _sha(TEMPLATES / "resume.tex.j2")


def _tex_is_source(tex_path: Path, content_path: Path, prev: dict) -> bool:
    """Which file is the source for this build? Whichever changed since the last one; ties keep the mode."""
    if not tex_path.exists() or "tex_sha" not in prev:
        return False                                   # nothing hand-edited yet: the fields are the source
    if not content_path.exists():
        return True
    tex_changed = _sha(tex_path) != prev.get("tex_sha")
    content_changed = _sha(content_path) != prev.get("content_sha")
    if tex_changed and content_changed:
        return tex_path.stat().st_mtime > content_path.stat().st_mtime
    if tex_changed or content_changed:
        return tex_changed
    return bool(prev.get("manual"))


def use_fields(app: Path) -> bool:
    """Drop a hand-edited layout: the next build typesets content.yaml with the template again.
    Wording edits made in the .tex are already in content.yaml, so only the layout changes are set aside."""
    state_path = app / ".build" / "build.json"
    prev = load_json(state_path, {}) or {}
    was_manual = bool(prev.get("manual"))
    if was_manual:
        tex_path = app / f"{resume_basename(app, load_bank())}.tex"
        if tex_path.exists():
            shutil.copy2(tex_path, app / ".build" / "manual_backup.tex")
    if prev:
        prev.pop("tex_sha", None)
        prev["manual"] = False
        dump_json(prev, state_path)
    return was_manual


def try_source(app: Path, source: str) -> dict:
    """Compile and read a candidate .tex in a scratch folder. The application's real files are not touched."""
    d = app / ".build" / "try"
    d.mkdir(parents=True, exist_ok=True)
    draft = d / "draft.tex"
    draft.write_text(source, encoding="utf-8")
    ok, log = _pdflatex(draft)
    if not ok:
        return {"ok": False, "stage": "compile", "errors": compile_errors(log) or [{"line": 0, "message": log[-400:]}]}
    try:
        Content.model_validate(texparse.parse(source, load_bank()))
    except texparse.TexStructureError as e:
        return {"ok": False, "stage": "structure", "errors": [{"line": e.line, "message": re.sub(r"^Line \d+: ", "", str(e))}]}
    except ValidationError:
        return {"ok": False, "stage": "structure",
                "errors": [{"line": 0, "message": "Every job and project needs at least one bullet, and each skills row at least one skill."}]}
    return {"ok": True, "stage": "", "errors": []}


def _words(pdf: Path) -> list[str]:
    doc = pymupdf.open(pdf)
    text = " ".join(p.get_text("text", sort=True) for p in doc)
    doc.close()
    return re.findall(r"[a-z0-9]+", normalize(text).lower())


def untracked_text(app: Path, content: Content, bank: Bank, pdf: Path) -> list[str]:
    """Words on a hand-edited page that the template would not produce from the fields read back from it.

    The parser only reads the marked blocks. Anything typed outside them (a new section, a line under the
    header) would otherwise reach the page without passing the truth gate. Layout edits change no words, so
    this list is empty for them."""
    ref = app / ".build" / "ref" / "ref.tex"
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text(render(app, content, bank), encoding="utf-8")
    ok, _ = _pdflatex(ref)
    if not ok:
        return []
    want = Counter(_words(ref.with_suffix(".pdf")))
    extra = []
    for w in _words(pdf):
        if want[w] > 0:
            want[w] -= 1
        else:
            extra.append(w)
    return extra


def build(app: Path) -> dict:
    bank = load_bank()
    base = resume_basename(app, bank)
    tex_path, content_path = app / f"{base}.tex", app / "content.yaml"
    state_path = app / ".build" / "build.json"
    state_path.parent.mkdir(exist_ok=True)
    prev = load_json(state_path, {}) or {}
    result = {"ok": False, "tex": rel(tex_path), "pdf": rel(tex_path.with_suffix(".pdf")), "error": "",
              "manual": False, "engine": engine()}

    def done() -> dict:
        result["tex_sha"], result["content_sha"] = _sha(tex_path), _sha(content_path)
        result["template_sha"] = template_sha()
        dump_json(result, state_path)
        return result

    if _tex_is_source(tex_path, content_path, prev):
        source = tex_path.read_text(encoding="utf-8")
        result["manual"] = True
        try:
            parsed = texparse.parse(source, bank)
            content = Content.model_validate(parsed)
        except texparse.TexStructureError as e:
            result["error"] = f"LaTeX structure: {e}"
            return done()
        except ValidationError:
            result["error"] = "LaTeX structure: every job and project needs at least one bullet, and each skills row at least one skill."
            return done()
        current = _plain(load_yaml(content_path)) if content_path.exists() else None
        try:
            same = current is not None and Content.model_validate(current) == content
        except ValidationError:
            same = False
        if not same:
            dump_yaml(parsed, content_path)            # keep the fields in step with the hand-edited wording
        result["manual"] = render(app, content, bank).strip() != source.strip()
    else:
        content = load_content(app)
        unknown = [r.id for r in [*content.experience, *content.projects] if r.id not in bank.items]
        unknown += [n for n in content.education_notes if n not in bank.items]
        if unknown:
            raise SystemExit(f"content.yaml references unknown bank ids: {unknown}")
        if prev.get("manual") and tex_path.exists():
            shutil.copy2(tex_path, state_path.parent / "manual_backup.tex")
        tex_path.write_text(render(app, content, bank), encoding="utf-8")

    ok, err = compile_tex(tex_path)
    result |= {"ok": ok, "error": err}
    if ok:
        result |= measure(tex_path.with_suffix(".pdf"))
    return done()
