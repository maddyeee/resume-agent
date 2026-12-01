"""The truth gate, in two unrelated fields.

examples/<person>/gate_cases.yaml lists resume lines the gate must accept and lines it must refuse, each tried as
the only bullet of one job or project of that made-up person. If the gate needs a field's vocabulary to get these
right, it is not field-independent; neither person's field has a vocabulary pack.
"""
from __future__ import annotations

import copy

import pytest
import yaml

from ra import truth
from ra.bank import load_bank
from ra.schemas import Content, JDKeywords
from ra.tests.conftest import EXAMPLES
from ra.textmatch import contains, extract_numbers, quantity_words
from ra.util import load_json
from ra.words import is_common


def _cases():
    for person in ("alex", "sam", "jordan"):
        data = yaml.safe_load((EXAMPLES / person / "gate_cases.yaml").read_text(encoding="utf-8"))
        for label in ("pass", "fail"):
            for i, c in enumerate(data[label]):
                yield pytest.param(person, label, c, id=f"{person}-{label}-{i}", marks=pytest.mark.person(person))


def _check(person: str, item: str | None = None, line: str | None = None):
    ex = EXAMPLES / person
    bank = load_bank()
    content = yaml.safe_load((ex / "app" / "content.yaml").read_text(encoding="utf-8"))
    if item:
        sec = "projects" if bank.items[item].kind == "project" else "experience"
        rows = [r for r in content[sec] if r["id"] == item]
        if rows:
            rows[0]["bullets"] = [line]
        else:
            content[sec].append({"id": item, "bullets": [line]})
    jd = JDKeywords.model_validate(load_json(ex / "app" / "jd_keywords.json"))
    return truth.check(Content.model_validate(copy.deepcopy(content)), bank, jd, (ex / "app" / "jd.md").read_text(encoding="utf-8"))


@pytest.mark.parametrize("person", [pytest.param(p, marks=pytest.mark.person(p)) for p in ("alex", "sam", "jordan")])
def test_the_example_resume_is_clean(person):
    assert [f"{v.kind}: {v.where}: {v.detail}" for v in _check(person)] == []


@pytest.mark.parametrize("person, label, case", list(_cases()))
def test_labelled_line(person, label, case):
    found = [v for v in _check(person, case["item"], case["line"]) if f"[{case['item']}]" in v.where]
    if label == "pass":
        assert not found, [f"{v.kind}: {v.detail}" for v in found]
    else:
        assert case["kind"] in {v.kind for v in found}, f"accepted or refused for another reason: {[v.kind for v in found]}"


def test_a_refusal_names_the_word_the_person_could_add():
    v = next(v for v in _check("alex", "northwind-backend", "Used Datadog dashboards to track API latency.") if v.kind == "unbacked")
    assert v.term == "Datadog" and "bank entry" in v.detail and v.as_dict()["term"] == "Datadog"


def test_numbers_are_compared_in_one_written_form():
    assert extract_numbers("5k users, 5,000 rows, 5 thousand items") == {"5000"}
    assert extract_numbers("$1.2M and 1.2 million") == {"1200000"}
    assert extract_numbers("10x faster at 98.7% on S3 and EC2 with OAuth2") == {"10", "98.7"}
    assert extract_numbers("one team, two services") == {"2"}                 # "one" is too common a word to be a claim
    assert quantity_words("doubled revenue and served dozens of clients") == {"double", "dozens"}


def test_ordinary_words_are_free_and_names_are_not():
    for w in ("prioritized", "onboarding", "stakeholders", "containerized", "rearchitected", "microservices", "workflows"):
        assert is_common(w), w
    for w in ("kubernetes", "kubectl", "numpy", "qualtrics", "datadog"):
        assert not is_common(w), w


def test_a_name_that_is_also_a_word_needs_its_capital():
    assert contains("React", "built the page in React") and not contains("React", "we react quickly to incidents")
    assert contains("Go", "services written in Go") and not contains("Go", "a go-to-market plan")
    assert contains("Excel", "models in Excel") and not contains("Excel", "people who excel at analysis")
    assert contains("Kubernetes", "ran it on kubernetes")                      # an unambiguous name matches in any case
