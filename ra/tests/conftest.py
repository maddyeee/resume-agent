"""Every test runs in a sandbox built from a made-up person in examples/. No test ever reads or writes a real
bank/ or applications/ folder, and none depends on who is using this copy of the app.

    def test_x(box): ...                       # box is the sandbox folder (bank/ and applications/ inside)
    @pytest.mark.person("sam")                 # use the marketing analyst instead of the backend engineer
    def test_y(box, example): ...              # example is examples/<person>/ (app/content.yaml, gate_cases.yaml, ...)
"""
from __future__ import annotations

import shutil

import pytest

import ra.bank
import ra.bankedit
import ra.gaps
import ra.insights
import ra.newapp
import ra.textmatch
import ra.tracker
import ra.util

EXAMPLES = ra.util.ROOT / "examples"


def pytest_configure(config):
    config.addinivalue_line("markers", "person(name): which made-up person from examples/ the sandbox is built from")


def _person(request) -> str:
    m = request.node.get_closest_marker("person")
    return m.args[0] if m else "alex"


@pytest.fixture
def example(request):
    """examples/<person>/ : read-only source material (the bank is copied into the sandbox, never used in place)."""
    return EXAMPLES / _person(request)


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch, request):
    """Sandbox: a copy of the person's bank, an empty applications/, and every module pointed at them."""
    bank_dir, apps = tmp_path / "bank", tmp_path / "applications"
    shutil.copytree(EXAMPLES / _person(request) / "bank", bank_dir)
    apps.mkdir()
    import web.app
    import web.pipeline
    for mod in (ra.util, ra.bank, ra.gaps, ra.bankedit, web.app):
        monkeypatch.setattr(mod, "BANK", bank_dir)
    for mod in (ra.util, ra.gaps, ra.tracker, ra.newapp, ra.insights, web.pipeline, web.app):
        monkeypatch.setattr(mod, "APPS", apps)
    monkeypatch.setattr(ra.tracker, "TRACKER_JSON", apps / "tracker.json")
    monkeypatch.setattr(ra.tracker, "TRACKER_MD", apps / "TRACKER.md")
    monkeypatch.setattr(ra.util, "LOCAL_CONFIG_PATH", tmp_path / "config.local.yaml")     # the developer's own settings stay out

    def fresh():
        ra.bank._load_cached.cache_clear()
        ra.textmatch.vocab.cache_clear()
        ra.util._config_cache.clear()
    fresh()
    yield tmp_path
    fresh()


@pytest.fixture
def pipe(box, monkeypatch):
    """The web pipeline with a runner that records submissions instead of starting Claude."""
    import web.pipeline as P
    from web.runner import Job, Runner
    r = Runner()
    r.submitted = []

    def fake_submit(stage, prompt, app=None, app_path=None, on_done=None):
        j = Job(id=f"j{len(r.submitted)}", stage=stage, prompt=prompt, app=app, app_path=app_path, on_done=on_done)
        r.jobs[j.id] = j
        r.submitted.append(stage)
        return j
    r.submit = fake_submit
    monkeypatch.setattr(P, "runner", r)
    P._outreach_started.clear()
    return P
