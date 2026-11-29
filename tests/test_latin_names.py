"""ФИО латиницей до модели не доходит; форма загрузки консоли предупреждает о ПДн.

Находка U-11 аудита: словарь ФИО знает только кириллицу, и «Kuznetsov Ivan» в строке устава о полномочиях уходил в
модель как есть.
"""

from __future__ import annotations

import pytest
from conftest import ROOT

from mandat.advisory import llm
from mandat.eval import synth
from mandat.intake.case_loader import load_case_inline
from mandat.privacy.unknown_names import mask_latin_names, mask_unknown_names


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Директор Kuznetsov Ivan подписывает", "Директор [ФИО] подписывает"),
        ("директор Ivan P. Kuznetsov вправе", "директор [ФИО] вправе"),
        ("подпись I. Kuznetsov", "подпись [ФИО]"),
        ("подпись Kuznetsov I.P.", "подпись [ФИО]"),
        ("KUZNETSOV IVAN", "[ФИО]"),
        ("O'Brien-Smith и Jean-Luc Martin", "[ФИО] и [ФИО]"),
        ("сделки свыше 100 000 USD одобряет совет", "сделки свыше 100 000 USD одобряет совет"),
        ("Глава IX, ст. 46", "Глава IX, ст. 46"),
        ("ООО «Romashka» в лице директора", "ООО «[ФИО]» в лице директора"),
        ("Директор Иванов Иван", "Директор Иванов Иван"),
    ],
)
def test_latin_names_are_masked_and_short_abbreviations_stay(text, expected):
    assert mask_latin_names(text) == expected


def test_latin_names_never_reach_the_model():
    manifest = synth.build("ok", 1).inline_manifest()
    sentence = (
        "Генеральный директор Kuznetsov Ivan Petrovich совершает сделки свыше 300 000 рублей с одобрения собрания."
    )
    for doc in manifest["documents"]:
        if doc["kind"] == "charter_text":
            doc["content"] = sentence
    sent = llm.case_charter_messages(load_case_inline(manifest)).messages[-1]["content"]
    assert "Kuznetsov" not in sent and "Ivan" not in sent and "Petrovich" not in sent
    assert "[ФИО] совершает сделки свыше 300 000 рублей" in sent
    assert "Kuznetsov" not in mask_unknown_names("Подписывает KUZNETSOV вместе с Petrov")


def test_upload_form_warns_about_personal_data():
    page = (ROOT / "src" / "mandat" / "console" / "static" / "index.html").read_text(encoding="utf-8")
    form = page[page.index('id="upload-pane"') : page.index('id="up-go"')]
    assert "вымышленных данных" in form and "персональные данные настоящих людей" in form
