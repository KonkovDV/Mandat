"""Шлюз цитаты не принимает цитату из одной буквы, одного слова или обрывка слова.

Находка U-10 аудита: ``ground_candidates`` принимал цитату из одной буквы — она стоит почти в любом уставе. Сверка
вида и суммы такую уже отвергает; предел длины и границы слов в самом шлюзе — второй рубеж.
"""

from __future__ import annotations

import hashlib

import pytest

from mandat.advisory.gate import MIN_QUOTE_CHARS, ground_candidates
from mandat.domain.model import TextDocument

TEXT = "Сделки на сумму свыше 300 000 рублей директор совершает только с одобрения общего собрания участников."
DOC = TextDocument("charter", hashlib.sha256(TEXT.encode()).hexdigest(), "charter_text", TEXT)


def _fact(quote: str, kind: str = "approval_threshold", value: int | None = 300000) -> dict:
    return {"kind": kind, "value": value, "quote": quote, "confidence": 0.9}


@pytest.mark.parametrize(
    "quote",
    [
        "С",
        "о",
        "собрания",
        "непосредственно",
        "свыше 300 р",
        "делки на сумму свыше 300 000 рублей директор совершает",
        "Сделки на сумму свыше 300 000 рублей директор соверш",
    ],
)
def test_short_single_word_and_cut_quotes_are_dropped(quote):
    gate = ground_candidates([_fact(quote, "joint_signature", None)], DOC)
    assert gate.accepted == () and len(gate.dropped) == 1
    assert gate.dropped[0].startswith(("цитата короче", "цитата не найдена"))


def test_whole_phrase_still_passes():
    quote = "Сделки на сумму свыше 300 000 рублей директор совершает только с одобрения общего собрания участников."
    assert len(ground_candidates([_fact(quote)], DOC).accepted) == 1
    assert len("свыше 300 000") >= MIN_QUOTE_CHARS
