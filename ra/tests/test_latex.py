"""The resume is LaTeX: the .tex is typeset from the fields, compiled by pdfLaTeX, and can be edited by hand.
These tests cover reading a hand-edited .tex back, and that no edit path gets around the gates."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from ra import build, check, texparse, tools
from ra.bank import load_bank
from ra.schemas import Content
from ra.util import load_json
from test_features import STRONG, _new_app, _with_resume
from test_ra import NOTE, sample_app

pytestmark = pytest.mark.skipif(tools.find("pdflatex") is None, reason="pdflatex not installed")


@pytest.fixture
def app(box):
    d = sample_app(box)
    check.run(d, record=False)                       # first build: fields -> .tex -> PDF
    return d


def _tex(app: Path) -> Path:
    return app / (build.resume_basename(app, load_bank()) + ".tex")


def _rewrite(app: Path, old: str, new: str) -> dict:
    t = _tex(app)
    src = t.read_text(encoding="utf-8")
    assert old in src
    time.sleep(0.01)
    t.write_text(src.replace(old, new), encoding="utf-8")
    return check.run(app, record=False)


def test_untex_inverts_every_escape_the_template_writes():
    for text in ["R&D at 100% of 5_000 #1 {x}", "5.2 hours → 38 minutes", "8 × 8 ≤ 64", "area ~2 mm²", "a “quoted” word", "2023 – 2025"]:
        assert texparse.untex(build.tex(text)) == texparse.untex(build.tex(texparse.untex(build.tex(text))))
    assert texparse.untex(r"Cut \textbf{5.2~hours} to 38\,minutes \& saved 40\%") == "Cut 5.2 hours to 38 minutes & saved 40%"


def test_generated_tex_reads_back_to_the_same_fields(app):
    src = _tex(app).read_text(encoding="utf-8")
    fields = build.load_content(app)
    assert src.count("%% ra:item") == len(fields.experience) + len(fields.projects)
    assert f"%% ra:note {NOTE}" in src and r"Maps \& Route Search" in src       # the line under Education, an escaped title
    assert fields.education_notes == [NOTE] and fields.projects[0].title and fields.coursework
    assert Content.model_validate(texparse.parse(src, load_bank())) == fields
    assert load_json(app / ".build" / "build.json")["manual"] is False


def test_layout_edit_in_the_tex_is_kept_and_changes_no_words(app):
    words = lambda cats: {k: v for k, v in cats.items() if k != "length_format"}     # page fill may move; words may not
    before = load_json(app / "ats_report.json")["categories"]
    rep = _rewrite(app, r"\vspace{-8pt}", r"\vspace{-9pt}")
    assert rep["ok"] and rep["build"]["manual"] is True and rep["gates"]["truth"] is True
    assert words(rep["categories"]) == words(before)
    assert r"\vspace{-9pt}" in _tex(app).read_text(encoding="utf-8")   # a later check must not re-typeset over it
    assert check.run(app, record=False)["build"]["manual"] is True


def test_wording_edit_in_the_tex_reaches_the_fields(app):
    first = build.load_content(app).experience[0].bullets[0]
    word = first.split()[0]
    rep = _rewrite(app, f"\\item {build.tex(first)}", f"\\item {build.tex(first)} Reviewed with the team.")
    assert rep["ok"]
    assert build.load_content(app).experience[0].bullets[0] == first + " Reviewed with the team." and word


def test_invented_number_typed_into_the_tex_fails_the_truth_gate(app):
    first = build.load_content(app).experience[0].bullets[0]
    rep = _rewrite(app, f"\\item {build.tex(first)}", f"\\item {build.tex(first)} Cut errors by 73\\%.")
    assert rep["gates"]["truth"] is False and not rep["passed"]
    assert any(v["kind"] == "number" and "73" in v["detail"] for v in rep["truth_violations"])


def test_text_typed_outside_the_marked_blocks_is_caught(app):
    rep = _rewrite(app, r"\ressection{SKILLS}", "\\ressection{AWARDS}\nWon the Turing Award\\par\n\\ressection{SKILLS}")
    assert rep["gates"]["truth"] is False
    assert any(v["kind"] == "untracked" and "turing" in v["detail"] for v in rep["truth_violations"])


def test_a_block_without_its_marker_is_reported_not_guessed(app):
    src = _tex(app).read_text(encoding="utf-8")
    marker = next(ln for ln in src.splitlines() if ln.startswith("%% ra:item"))
    res = build.try_source(app, src.replace(marker + "\n", "", 1))
    assert res == {"ok": False, "stage": "structure", "errors": res["errors"]} and res["errors"][0]["line"] > 0
    assert "ra:item" in res["errors"][0]["message"]


def test_a_latex_error_comes_back_with_its_line_and_touches_nothing(app):
    tex, pdf = _tex(app), _tex(app).with_suffix(".pdf")
    src, stamp = tex.read_text(encoding="utf-8"), pdf.stat().st_mtime
    line = next(i for i, ln in enumerate(src.splitlines(), 1) if ln.startswith(r"\item"))
    res = build.try_source(app, src.replace(r"\item", r"\itemm", 1))
    assert not res["ok"] and res["stage"] == "compile" and res["errors"][0]["line"] == line
    assert tex.read_text(encoding="utf-8") == src and pdf.stat().st_mtime == stamp


def test_editing_the_fields_afterwards_returns_to_the_template(app):
    _rewrite(app, r"\vspace{-8pt}", r"\vspace{-9pt}")
    time.sleep(0.01)
    c = (app / "content.yaml").read_text(encoding="utf-8")
    (app / "content.yaml").write_text(c.replace("summary:", "summary:  ", 1), encoding="utf-8")   # any change to the fields file
    rep = check.run(app, record=False)
    assert rep["build"]["manual"] is False and r"\vspace{-8pt}" in _tex(app).read_text(encoding="utf-8")
    assert r"\vspace{-9pt}" in (app / ".build" / "manual_backup.tex").read_text(encoding="utf-8")   # the hand-made layout is kept


def test_two_pages_typed_into_the_tex_fails_the_one_page_gate(app):
    rep = _rewrite(app, r"\end{document}", "\\newpage\\mbox{}\n\\end{document}")     # a second, empty page
    assert rep["ok"] and rep["gates"]["one_page"] is False and not rep["passed"]


# ---------------------------------------------------------------- through the web pipeline
def test_browser_latex_edit_compiles_and_locks_the_fields(pipe):
    aid = _new_app(pipe, STRONG)
    content = _with_resume(pipe, aid)
    st = pipe.latex_state(aid)                       # first look builds the .tex
    assert st and "%% ra:summary" in st["source"] and st["manual"] is False and st["engine"].startswith("pdfTeX")
    res = pipe.save_latex(aid, st["source"].replace(r"\vspace{-8pt}", r"\vspace{-9pt}"))
    assert res["ok"] and res["report"]["build"]["manual"] is True
    locked = pipe.save_content(aid, {"summary": content["summary"]})
    assert not locked["ok"] and "LaTeX" in locked["error"]
    pipe.reset_layout(aid)
    assert pipe.latex_state(aid)["manual"] is False


def test_browser_latex_edit_that_does_not_compile_is_kept_as_a_draft(pipe):
    aid = _new_app(pipe, STRONG)
    _with_resume(pipe, aid)
    good = pipe.latex_state(aid)["source"]
    res = pipe.save_latex(aid, good.replace(r"\begin{itemize}", r"\begin{itemise}", 1))
    assert not res["ok"] and res["stage"] == "compile" and res["errors"]
    st = pipe.latex_state(aid)
    assert st["draft"] and "itemise" in st["source"]
    assert "itemise" not in (pipe.app_path(aid) / st["name"]).read_text(encoding="utf-8")   # the real file still compiles
    pipe.discard_draft(aid)
    assert pipe.latex_state(aid)["source"] == good
