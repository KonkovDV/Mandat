"""ФИО при совпавших ИНН и СНИЛС: тождество решают идентификаторы, а расхождение ФИО отдаёт личность на сверку.

Заявитель с ИНН и СНИЛС представителя под чужим ФИО или подписант МЧД, который в ЕГРЮЛ записан другим ФИО при том
же ИНН, раньше получали «подтверждено» (демо-кейс 14). Теперь такой кейс уходит на разбор с находкой, где названы
оба ФИО. Регистр, «ё», дефисы и лишние пробелы расхождением не считаются.
"""

from __future__ import annotations

import copy
import json

import pytest
from conftest import ROOT

from mandat.domain.identifiers import comparable_name
from mandat.domain.model import Person
from mandat.eval import synth
from mandat.intake.case_loader import load_case_inline
from mandat.services.verify import verify_case

CASE14 = ROOT / "examples" / "cases" / "14_old_director_charter_cleared"
STRANGER = "Сидоров Пётр Ильич"


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.delenv("MANDAT_ENV", raising=False)


def _case14() -> dict:
    m = json.loads((CASE14 / "case.json").read_text(encoding="utf-8"))
    for d in m["documents"]:
        d["content"] = (CASE14 / d.pop("path")).read_text(encoding="utf-8")
    return m


def _review(report, rule: str) -> list[str]:
    return [f.message for f in report.findings if f.rule_id == rule and f.effect.value == "needs_review"]


def test_names_compare_without_case_yo_hyphens_and_spaces():
    assert comparable_name("Петров-Водкин  Пётр Ильич") == comparable_name("ПЕТРОВ ВОДКИН ПЕТР ильич")
    assert comparable_name("Иванов Иван") != comparable_name("Иванов Иван Иванович")
    assert comparable_name(None) is None and comparable_name(" - ") is None
    # Цифра любой записи в ФИО — уже другое написание, а не шум.
    assert comparable_name("Иванов\u0663 Иван") != comparable_name("Иванов Иван")
    same_ids = {"inn": "500100732259", "snils": "112-233-445 95"}
    assert Person(full_name="Петров Пётр", **same_ids).name_differs(Person(full_name=STRANGER, **same_ids))
    # Без ФИО у одной из сторон сравнивать нечего: решают идентификаторы, как раньше.
    assert not Person(full_name=None, **same_ids).name_differs(Person(full_name=STRANGER, **same_ids))


def test_applicant_under_another_name_with_the_same_ids_goes_to_review():
    m = _case14()
    assert verify_case(load_case_inline(m)).verdict.value == "confirmed"
    m["requester"]["full_name"] = STRANGER
    report = verify_case(load_case_inline(m))
    assert report.verdict.value == "needs_review"
    messages = _review(report, "R-ID-003")
    assert len(messages) == 1 and STRANGER in messages[0] and "ФИО расходятся" in messages[0]


@pytest.mark.parametrize("variant", [str.upper, lambda s: s.replace("е", "ё"), lambda s: "  " + s.replace(" ", "  ")])
def test_the_same_name_written_differently_is_still_confirmed(variant):
    m = _case14()
    m["requester"]["full_name"] = variant(m["requester"]["full_name"])
    assert verify_case(load_case_inline(m)).verdict.value == "confirmed"


def test_signer_recorded_in_egrul_under_another_name_goes_to_review():
    m = _case14()
    egrul = next(d for d in m["documents"] if d["kind"] == "egrul_json")
    content = json.loads(egrul["content"]) if isinstance(egrul["content"], str) else egrul["content"]
    for rec in content["executives"]:
        rec["full_name"] = STRANGER
    egrul["content"] = content
    report = verify_case(load_case_inline(m))
    assert report.verdict.value == "needs_review"
    messages = _review(report, "R-EIO-001")
    assert len(messages) == 1 and f"в ЕГРЮЛ он записан как «{STRANGER}»" in messages[0]


def test_director_acting_himself_under_another_name_goes_to_review():
    m = copy.deepcopy(synth.build("ok_director", 1).inline_manifest())
    m["charter_disposition"] = "no_applicable_restriction"
    m["requester"]["full_name"] = STRANGER
    report = verify_case(load_case_inline(m))
    messages = _review(report, "R-EIO-005")
    assert any(STRANGER in text and "совпадает с руководителем по ЕГРЮЛ" in text for text in messages)
    assert report.verdict.value != "confirmed"


def test_sub_delegation_signed_under_another_name_goes_to_review():
    m = copy.deepcopy(synth.build("ok_subdelegation", 1).inline_manifest())
    m["charter_disposition"] = "no_applicable_restriction"
    child = next(d for d in m["documents"] if d["id"] == "poa-child")
    child["content"] = child["content"].replace('Фамилия="Лебедев" Имя="Сергей"', 'Фамилия="Сидоров" Имя="Пётр"', 1)
    assert "Сидоров" in child["content"]
    report = verify_case(load_case_inline(m))
    messages = _review(report, "R-SUB-009")
    assert len(messages) == 1 and "записан как" in messages[0]
    assert report.verdict.value != "confirmed"
