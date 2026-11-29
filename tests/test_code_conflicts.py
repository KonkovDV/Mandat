"""Коды МЧД, которые противоречат её содержимому: разбор, а не «подтверждено».

``ТипПред`` сверяется с элементом представителя внутри ``Пред`` по таблице файла соответствия (порядок элементов
в XSD: 1 — СведОрг, 2 — СведИП, 3 — СведФизЛ, 4 — СведФилиал, 5 — СведИО). ``ВидДовер = 2`` без номера
родительской МЧД и без блока ``Безотзыв`` противоречит документу при любом прочтении кода.
"""

from __future__ import annotations

import json
import re

import pytest
from conftest import ROOT

from mandat.data import load_json
from mandat.intake.case_loader import load_case_inline
from mandat.intake.emchd import parse_emchd
from mandat.services.verify import verify_case

CASE14 = ROOT / "examples" / "cases" / "14_old_director_charter_cleared"


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.delenv("MANDAT_ENV", raising=False)


def _case14() -> dict:
    m = json.loads((CASE14 / "case.json").read_text(encoding="utf-8"))
    for d in m["documents"]:
        d["content"] = (CASE14 / d.pop("path")).read_text(encoding="utf-8")
    return m


def _poa(m: dict) -> dict:
    return next(d for d in m["documents"] if d["kind"] == "emchd_xml")


def _fmt_review(report) -> list[str]:
    return [f.message for f in report.findings if f.rule_id == "R-FMT-001" and f.effect.value == "needs_review"]


def _with(m: dict, pattern: str, repl: str) -> dict:
    doc = _poa(m)
    doc["content"], n = re.subn(pattern, repl, doc["content"], count=1)
    assert n == 1, pattern
    return m


def test_code_table_follows_the_order_of_elements_in_the_xsd():
    spec = load_json("emchd_003_mapping.json")
    assert spec["representative_type_codes"] == {
        "1": "СведОрг",
        "2": "СведИП",
        "3": "СведФизЛ",
        "4": "СведФилиал",
        "5": "СведИО",
    }
    assert spec["representative_type_codes_verified"] is False
    assert set(spec["representative_type_codes"].values()) == set(spec["representative_kinds"])


def test_consistent_codes_keep_the_demo_case_confirmed():
    m = _case14()
    assert 'ТипПред="3"' in _poa(m)["content"] and 'ВидДовер="1"' in _poa(m)["content"]
    report = verify_case(load_case_inline(m))
    assert report.verdict.value == "confirmed" and _fmt_review(report) == []


@pytest.mark.parametrize("code", ["1", "2", "4", "5"])
def test_representative_type_that_contradicts_the_element_goes_to_review(code):
    m = _with(_case14(), r'ТипПред="3"', f'ТипПред="{code}"')
    poa = parse_emchd(_poa(m)["content"], doc_id="poa")
    assert len(poa.code_conflicts) == 1 and f"ТипПред={code}" in poa.code_conflicts[0]
    assert poa.representative_kinds == ("individual",)  # вид представителя по-прежнему из элемента
    report = verify_case(load_case_inline(m))
    assert report.verdict.value == "needs_review"
    messages = _fmt_review(report)
    assert len(messages) == 1 and "СведФизЛ" in messages[0] and "решает сотрудник" in messages[0]


def test_poa_kind_2_without_a_parent_or_an_irrevocable_block_goes_to_review():
    m = _with(_case14(), r'ВидДовер="1"', 'ВидДовер="2"')
    report = verify_case(load_case_inline(m))
    assert report.verdict.value == "needs_review"
    messages = _fmt_review(report)
    assert len(messages) == 1 and "ВидДовер=2" in messages[0]


def test_poa_kind_2_with_an_irrevocable_block_is_not_a_contradiction():
    m = _with(_case14(), r'ВидДовер="1"', 'ВидДовер="2"')
    doc = _poa(m)
    doc["content"], n = re.subn(
        r"(<СвДов [^>]*?)\s*/>", r'\1><Безотзыв ПрПерБезДов="1" /></СвДов>', doc["content"], count=1
    )
    assert n == 1
    assert parse_emchd(doc["content"], doc_id="poa").code_conflicts == ()


def test_poa_kind_2_of_a_sub_delegation_with_a_parent_is_not_a_contradiction():
    from mandat.eval import synth

    m = synth.build("ok_subdelegation", 1).inline_manifest()
    child = next(d for d in m["documents"] if d["id"] == "poa-child")
    child["content"] = child["content"].replace('ВидДовер="1"', 'ВидДовер="2"', 1)
    assert parse_emchd(child["content"], doc_id="poa-child").code_conflicts == ()
