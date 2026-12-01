"""Setup, settings and export: the pages a new person meets first.

Until bank/profile.yaml exists every page leads here. Setup checks the computer, takes the person's details and
their resume, starts the import, and shows the result for a look-over. Nothing here needs a terminal.
"""
from __future__ import annotations

import datetime as dt
import io
import zipfile

from flask import flash, redirect, render_template, request, send_file, url_for

from ra import bankedit, layout, onboard, util
from ra.bank import has_bank, load_bank
from ra.util import dump_yaml, load_json

from . import pipeline

# Pages that work before there is a bank.
OPEN_WITHOUT_BANK = {"setup_page", "setup_profile", "setup_upload", "setup_import", "setup_empty", "setup_review", "static",
                     "status_json", "job_page", "job_stream", "job_cancel", "resume_runs", "settings_page", "settings_save"}
FORM_FIELDS = ("name", "email", "phone", "location", "linkedin", "github", "website", "target_roles", "years_experience")
TAILOR_MODELS = (("auto", "Automatic (your plan's default; Sonnet on Pro)"), ("opus", "Opus (best quality, uses the most)"),
                 ("sonnet", "Sonnet (lighter on usage)"))


def checks() -> list[dict]:
    """This computer, checked. Never raises: a broken check is itself a failed line."""
    try:
        from . import system
        return system.preflight()
    except Exception as e:                                  # noqa: BLE001
        return [{"id": "checks", "label": "Checking this computer", "ok": False, "detail": f"{type(e).__name__}: {e}",
                 "fix": "Run the installer again.", "fix_cmd": ""}]


def _form() -> dict:
    return load_json(onboard.import_dir() / "profile_form.json", {}) or {}


def _import_job():
    jobs = [j for j in pipeline.runner.jobs.values() if j.stage == "import_resume"]
    return jobs[-1] if jobs else None


def _profile_yaml(form: dict) -> dict:
    roles = [r.strip() for r in str(form.get("target_roles", "")).split(",") if r.strip()]
    out = {k: str(form.get(k, "")).strip() for k in ("name", "email", "phone", "location", "linkedin", "github", "website")}
    try:
        years = float(form.get("years_experience") or 0)
    except ValueError:
        years = 0
    return out | {"years_experience": years, "target_roles": roles, "facts": [], "education": []}


def register(app) -> None:
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024      # a resume, not a video

    @app.get("/setup")
    def setup_page():
        bank = load_bank() if has_bank() else None
        job = _import_job()
        form = _form()
        ups = onboard.uploads()
        step = ("review" if bank else "import" if job and job.active else "material" if form.get("name") else "you")
        return render_template("setup.html", checks=checks(), form=form, uploads=ups, job=job, bank=bank, step=step,
                               pending=onboard.pending() if bank else {}, layouts=list(layout.PRESETS),
                               layout_now=(util.config().get("resume") or {}).get("layout", "student"),
                               readable=[u for u in ups if not u["problem"]])

    @app.post("/setup/profile")
    def setup_profile():
        f = request.form
        form = {k: " ".join(f.get(k, "").split()) for k in FORM_FIELDS}
        if not form["name"] or "@" not in form["email"]:
            flash("Your name and a working email address are needed: they go at the top of every resume.")
            return redirect(url_for("setup_page"))
        onboard.save_form(form)
        if f.get("layout") in layout.PRESETS:
            util.save_local_config({"resume": {"layout": f.get("layout")}})
        return redirect(url_for("setup_page") + "#material")

    @app.post("/setup/upload")
    def setup_upload():
        saved = [onboard.save_upload(x.filename, x.read()) for x in request.files.getlist("files") if x and x.filename]
        for s in saved:
            flash(f"{s['file']}: {s['problem']}" if s["problem"] else f"{s['file']} read: {s['chars']:,} characters.")
        notes = request.form.get("notes", "").strip()
        if notes:
            onboard.save_notes(notes)
        if not saved and not notes:
            flash("Choose a file or paste some text first.")
        return redirect(url_for("setup_page") + "#material")

    @app.post("/setup/import")
    def setup_import():
        if not _form().get("name"):
            flash("Fill in the About you step first.")
        elif not any(not u["problem"] for u in onboard.uploads()):
            flash("Upload a readable resume or paste its text first.")
        elif not (j := _import_job()) or not j.active:
            pipeline.start_import()
        return redirect(url_for("setup_page") + "#import")

    @app.post("/setup/empty")
    def setup_empty():
        """No resume to upload: start with just the profile and add jobs and projects by describing them."""
        form = _form()
        if not form.get("name"):
            flash("Fill in the About you step first.")
            return redirect(url_for("setup_page"))
        if not has_bank():
            for sub in ("experience", "projects"):
                (util.BANK / sub).mkdir(parents=True, exist_ok=True)
            dump_yaml(_profile_yaml(form), util.BANK / "profile.yaml")
        flash("Your bank is started. Add each job and project by describing it; nothing can be tailored until there is at least one job.")
        return redirect(url_for("bank_page"))

    @app.post("/setup/review")
    def setup_review():
        f = request.form
        act = f.get("action")
        try:
            if act == "accept":
                n = onboard.accept_imported(f.get("item") or None)
                flash(f"{n} line{'s' if n != 1 else ''} marked as looked over.")
            elif act == "place" and f.get("item"):
                bankedit.add_tech(f["item"], f.get("skill", ""))
                onboard.drop_unplaced(f.get("skill", ""))
            elif act == "skip":
                onboard.drop_unplaced(f.get("skill", ""))
            elif act == "place_all":                       # one form for every listed skill: a job, "leave it out", or not yet
                placed = 0
                for i in range(200):
                    skill, where = f.get(f"skill{i}"), f.get(f"item{i}", "")
                    if skill is None:
                        break
                    if where == "-":
                        onboard.drop_unplaced(skill)
                    elif where:
                        bankedit.add_tech(where, skill)
                        onboard.drop_unplaced(skill)
                        placed += 1
                flash(f"{placed} skill{'s' if placed != 1 else ''} tied to a job or project.")
                pipeline.refresh_waiting()                 # postings waiting on a question about one of them see it now
        except (bankedit.BankEditError, KeyError) as e:
            flash(str(e) if isinstance(e, bankedit.BankEditError) else "That job or project no longer exists.")
        return redirect(url_for("setup_page") + "#review")

    @app.get("/settings")
    def settings_page():
        cfg = util.config()
        packs = sorted(p.stem for p in (util.ROOT / "ra" / "vocab" / "packs").glob("*.txt"))
        return render_template("settings.html", cfg=cfg, packs=packs, on=(cfg.get("vocab") or {}).get("packs") or [],
                               layouts=list(layout.PRESETS), layout_now=(cfg.get("resume") or {}).get("layout", "student"),
                               models=TAILOR_MODELS, model_now=str((cfg.get("models") or {}).get("tailor", "auto")),
                               checks=checks(), has_bank=has_bank())

    @app.post("/settings")
    def settings_save():
        f = request.form
        changes: dict = {"vocab": {"packs": f.getlist("packs")}}
        if f.get("layout") in layout.PRESETS:
            changes["resume"] = {"layout": f["layout"]}
        if f.get("tailor_model") in dict(TAILOR_MODELS):
            changes["models"] = {"tailor": f["tailor_model"]}
        try:
            changes["target_score"] = max(60, min(100, int(float(f.get("target_score", 95)))))
        except ValueError:
            pass
        util.save_local_config(changes)
        flash("Settings saved. Resumes are re-typeset with the new layout the next time you open them.")
        return redirect(url_for("settings_page"))

    @app.get("/export.zip")
    def export_zip():
        """Everything that is yours (bank, applications, your settings) in one file, for a backup or a new laptop."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for root in (util.BANK, util.APPS):
                for p in sorted(root.rglob("*")) if root.exists() else []:
                    if p.is_file() and ".build" not in p.parts:
                        z.write(p, p.relative_to(root.parent).as_posix())
            if util.LOCAL_CONFIG_PATH.exists():
                z.write(util.LOCAL_CONFIG_PATH, util.LOCAL_CONFIG_PATH.name)
        buf.seek(0)
        return send_file(buf, mimetype="application/zip", as_attachment=True,
                         download_name=f"resume-agent-data-{dt.date.today().isoformat()}.zip")
