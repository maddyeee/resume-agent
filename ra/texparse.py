"""Read a resume .tex back into content fields (the reverse of templates/resume.tex.j2).

When the .tex is edited by hand (in the browser or any LaTeX editor), the truth gate and the scorer still
need to know which words belong to which bank item. The template writes a `%% ra:<kind> <id>` comment
above every block; this module walks the document body and rebuilds the content.yaml structure from them.
Layout commands (spacing, fonts, extra packages) are ignored, so they survive untouched in the file.
"""
from __future__ import annotations

import re

from . import layout
from .bank import Bank

MARK = re.compile(r"^%%\s*ra:(\w+)\s*(\S*)\s*$")
_COMMENT = re.compile(r"(?<!\\)%.*$")
_WRAP = re.compile(r"\\(?:textbf|textit|emph|underline|mbox|textsc|texttt|textsf|textrm)\{([^{}]*)\}")
_SPACING = re.compile(r"\\(?:par|noindent|hfill|newline|linebreak|quad|qquad|enspace)(?![A-Za-z])"   # \par, not \partial
                      r"|\\[,;! ]|\\[vh]space\*?\{[^{}]*\}|\\\\(?:\[[^\]]*\])?")
_UNTEX = [(r"\textbackslash{}", "\\"), (r"\textasciitilde{}", "\x00"), (r"\textasciicircum{}", "^"),
          (r"$\times$", "×"), (r"$\le$", "≤"), (r"$\ge$", "≥"), (r"\textsuperscript{2}", "²"),
          (r"\&", "&"), (r"\%", "%"), (r"\$", "$"), (r"\#", "#"), (r"\_", "_"), (r"\{", "{"), (r"\}", "}"),
          ("``", "“"), ("''", "”"), ("--", "–")]
IN_PROGRESS = " (in progress)"


class TexStructureError(ValueError):
    """The file compiles, but a block can't be tied to a bank item. `line` is 1-based in the source."""

    def __init__(self, message: str, line: int = 0):
        super().__init__(message)
        self.line = line


def strip_comment(line: str) -> str:
    return _COMMENT.sub("", line)


def untex(s: str) -> str:
    """LaTeX fragment -> the plain text it typesets (inverse of build.tex for everything build.tex emits)."""
    s = s.replace("~", " ")
    prev = None
    while prev != s:                                  # unwrap nested \textbf{\textit{...}}
        prev, s = s, _WRAP.sub(r"\1", s)
    s = _SPACING.sub(" ", s)
    for a, b in _UNTEX:
        s = s.replace(a, b)
    return " ".join(s.replace("\x00", "~").split())


def _group(s: str, start: int) -> tuple[str, int]:
    """Text of the brace group opening at s[start] == '{', and the index just past its closing brace."""
    depth, i = 0, start
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start + 1:i], i + 1
        i += 1
    raise ValueError("unbalanced braces")


def _entry_title(line: str) -> tuple[str, bool]:
    """\\entry{\\textbf{Title} | \\textit{context}}{dates} -> (title, context shown?)"""
    first, _ = _group(line, line.index("{"))
    k = first.find(r"\textbf{")
    if k < 0:
        raise ValueError(r"no \textbf{title}")
    title, end = _group(first, k + len(r"\textbf"))
    return untex(title), r"\textit{" in first[end:]


def parse(source: str, bank: Bank) -> dict:
    """-> a dict shaped like content.yaml. Raises TexStructureError when a block can't be identified."""
    lines = source.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if r"\begin{document}" in strip_comment(ln))
        end = next(i for i, ln in enumerate(lines) if r"\end{document}" in strip_comment(ln))
    except StopIteration:
        raise TexStructureError(r"The file needs \begin{document} and \end{document}.") from None

    out = {"summary": "", "coursework": {}, "education_notes": [], "experience": [], "projects": [], "skills": []}
    pools = {e.id: e.coursework_pool for e in bank.profile.education}
    summary: list[str] = []
    mode, arg, section = "", "", ""
    entry: dict | None = None          # the item block being read
    has_head = False                   # its \entry line has been seen
    open_bullet = False

    for n in range(start + 1, end):
        raw = lines[n].strip()
        mk = MARK.match(raw)
        if mk:
            mode, arg = mk.group(1), mk.group(2)
            entry, has_head, open_bullet = None, False, False
            if mode in ("edu", "note", "item") and not arg:
                raise TexStructureError(f"Line {n + 1}: '%% ra:{mode}' needs an id after it.", n + 1)
            if mode == "edu" and arg not in pools:
                raise TexStructureError(f"Line {n + 1}: '{arg}' is not a degree in your profile.", n + 1)
            if mode == "note":
                if arg not in bank.items:
                    raise TexStructureError(f"Line {n + 1}: '{arg}' is not an item in your bank.", n + 1)
                if arg not in out["education_notes"]:
                    out["education_notes"].append(arg)
            if mode == "item":
                if arg not in bank.items:
                    raise TexStructureError(f"Line {n + 1}: '{arg}' is not an item in your bank.", n + 1)
                entry = {"id": arg, "bullets": []}
                kind = "projects" if section == "projects" else "experience" if section == "experience" else \
                    ("projects" if bank.items[arg].kind == "project" else "experience")
                out[kind].append(entry)
            continue

        line = strip_comment(raw).strip()
        if not line:
            continue
        sec = re.match(r"\\ressection\{(.+?)\}", line)
        if sec:
            section, mode, entry, open_bullet = layout.key_of(untex(sec.group(1))) or "", "", None, False
            continue

        if line.startswith(r"\entry"):
            if section in ("experience", "projects") and (mode != "item" or entry is None or has_head):
                raise TexStructureError(
                    f"Line {n + 1}: this \\entry has no '%% ra:item <bank id>' line above it, so the checker "
                    "can't tell which job or project it is.", n + 1)
            if mode == "item" and entry is not None:
                try:
                    title, shown = _entry_title(line)
                except ValueError:
                    raise TexStructureError(f"Line {n + 1}: couldn't read this \\entry; keep the form "
                                            r"\entry{\textbf{Title} | ...}{dates}.", n + 1) from None
                it = bank.items[entry["id"]]
                if it.status == "in_progress" and title.endswith(IN_PROGRESS):
                    title = title[: -len(IN_PROGRESS)]      # build adds it back for unfinished projects
                if title != it.title:
                    entry["title"] = title
                if it.kind == "project" and not shown:
                    entry["show_context"] = False
                has_head = True
            continue

        if mode == "summary":
            if not line.startswith("\\") or line.startswith((r"\textbf", r"\textit", r"\emph")):
                summary.append(line)
        elif mode == "edu":
            text = untex(line)
            if "coursework:" in text.lower():
                tail = text[text.lower().index("coursework:") + len("coursework:"):]
                found = sorted(((tail.find(c), c) for c in pools[arg] if c in tail))
                out["coursework"][arg] = [c for _pos, c in found]
        elif mode == "item" and entry is not None:
            if line.startswith(r"\item"):
                entry["bullets"].append(untex(line[len(r"\item"):]))
                open_bullet = True
            elif line.startswith((r"\begin{itemize}", r"\end{itemize}")):
                open_bullet = False
            elif open_bullet and not re.match(r"\\[vh]space|\\(new|clear)page", line):
                entry["bullets"][-1] = (entry["bullets"][-1] + " " + untex(line)).strip()   # a wrapped source line
        elif mode == "skills":
            m = re.match(r"\\textbf\{", line)
            if m:
                label, pos = _group(line, m.end() - 1)
                items = [x.strip() for x in untex(line[pos:]).split(",") if x.strip()]
                out["skills"].append({"label": untex(label).rstrip(":").strip(), "items": items})

    out["summary"] = untex(" ".join(summary))
    if not out["summary"]:
        raise TexStructureError("No summary found: keep the '%% ra:summary' line with the summary text under it.")
    if not out["experience"]:
        raise TexStructureError("No job found: each one needs a '%% ra:item <bank id>' line above its \\entry.")
    for e in [*out["experience"], *out["projects"]]:
        e["bullets"] = [b for b in e["bullets"] if b]
        if not e["bullets"]:
            raise TexStructureError(f"'{e['id']}' has no \\item bullets under it.")
    out["skills"] = [g for g in out["skills"] if g["label"] and g["items"]]
    if not out["skills"]:
        raise TexStructureError(r"No skills rows found: keep '%% ra:skills' and rows like \textbf{Label:} a, b, c\par.")
    return out
