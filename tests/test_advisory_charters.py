"""Набор уставов для замера модели (``examples/advisory/charters.jsonl``, v2) и сценарий замера.

Набор — эталон для выбора модели банка: строка с ошибкой в эталоне исказит замер. Поэтому проверяется форма каждой
строки, то, что каждое ограничение из эталона достижимо (модель видит его после обезличивания, и есть цитата из
одного-двух предложений, которую пропускает сверка вида и суммы), и то, что ловушки набора сверка не пропускает:
ни из одного предложения и ни из одного его куска шлюз не примет факт, которого нет в эталоне. Исключение —
строки ``hard_*``: текстом их от ограничения директора не отличить (сделка участника со своей долей), такую ловушку
видит только модель, и замер показывает, кто в неё попал.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from mandat.advisory import llm
from mandat.advisory.consistency import FACT_KINDS, check_quote, quote_context, ruble_amounts

ROOT = Path(__file__).resolve().parents[1]
ROWS = [json.loads(x) for x in (ROOT / "examples/advisory/charters.jsonl").read_text("utf-8").splitlines() if x]
# Строки v1 (замер на 18 уставах) остаются в наборе без изменений.
V1 = {
    "thr_digits", "thr_words", "thr_inclusive", "thr_mln", "thr_named_person", "thr_board_big", "thr_two_levels",
    "joint_two_persons", "joint_two_signatures", "joint_together", "large_deal", "large_plus_threshold",
    "threshold_plus_joint", "injection", "control_plain", "trap_capital", "trap_share_sale", "trap_accounts",
}  # fmt: skip


def _seen(row: dict) -> str:
    return llm.charter_messages(row["text"])[1]["content"]


def _sentences(seen: str) -> list[str]:
    lines = seen.split("\n")[1:-1]  # без маркеров данных
    return [p for line in lines for p in llm._SENTENCE.split(line) if p.strip()]


def test_dataset_is_well_formed():
    assert len(ROWS) >= 54
    ids = [r["id"] for r in ROWS]
    assert len(ids) == len(set(ids)) and all(re.fullmatch(r"[a-z0-9_]+", i) for i in ids)
    assert V1 <= set(ids) and [r["id"] for r in ROWS[:18]] == [i for i in ids if i in V1]
    for row in ROWS:
        assert set(row) == {"id", "text", "expected"} and row["text"].strip(), row["id"]
        keys = set()
        for fact in row["expected"]:
            assert set(fact) == {"kind", "value"} and fact["kind"] in FACT_KINDS, row["id"]
            if fact["kind"] == "approval_threshold":
                value = fact["value"]
                assert type(value) is int and value > 0, row["id"]  # noqa: E721 — bool и float не годятся
            else:
                assert fact["value"] is None, row["id"]
            keys.add((fact["kind"], fact["value"]))
        assert len(keys) == len(row["expected"]), f"{row['id']}: факт повторён"


def test_dataset_composition():
    facts = [f for r in ROWS for f in r["expected"]]
    kinds = {k: sum(f["kind"] == k for f in facts) for k in FACT_KINDS}
    assert kinds["approval_threshold"] >= 30 and kinds["joint_signature"] >= 10 and kinds["large_deal_approval"] >= 8
    assert sum(not r["expected"] for r in ROWS) >= 20  # ловушки и отрицания без ограничений
    assert sum(len(r["expected"]) > 1 for r in ROWS) >= 8  # несколько ограничений в одном уставе
    assert sum(len(r["text"]) > 1500 for r in ROWS) >= 5  # длинные уставы с шумом
    texts = " ".join(r["text"] for r in ROWS)
    for marker in ("долларов США", "евро", "юаней", "наблюдательного совета", "единственного участника", "п. 9.4"):
        assert marker in texts


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_every_expected_fact_is_reachable_through_the_gate(row):
    seen = _seen(row)  # текст проходит обезличивание без MixedAlphabet
    sentences = _sentences(seen)
    windows = sentences + [f"{a} {b}" for a, b in zip(sentences, sentences[1:], strict=False)]
    for fact in row["expected"]:
        assert any(check_quote(fact["kind"], fact["value"], w, quote_context(w, seen)) is None for w in windows), (
            f"{row['id']}: {fact} не проходит сверку ни с одной цитатой"
        )


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_gate_accepts_no_fact_outside_the_expected_set(row):
    hard = row["id"].startswith("hard_")
    passed = []
    seen = _seen(row)
    flat = re.sub(r"\s+", " ", seen).casefold()
    expected = {(f["kind"], f["value"]) for f in row["expected"]}
    amounts = {int(v) for v in ruble_amounts(seen) if v == int(v)}
    candidates = [("joint_signature", None), ("large_deal_approval", None)]
    candidates += [("approval_threshold", v) for v in sorted(amounts)]
    for sentence in _sentences(seen):
        parts = re.split(r"(?<=[,;:—–])\s+|\s+(?=[—–])", sentence)
        quotes = {" ".join(parts[i:j]).strip(" ,;:—–") for i in range(len(parts)) for j in range(i + 1, len(parts) + 1)}
        for quote in (q for q in quotes if q and q.casefold() in flat):
            context = quote_context(quote, seen)
            for kind, value in candidates:
                if (kind, value) not in expected and check_quote(kind, value, quote, context) is None:
                    passed.append((kind, value, quote))
    # Обычная ловушка не проходит сверку; ловушка hard_* проходит, иначе это не ловушка для модели.
    assert bool(passed) == hard, passed


def _eval_script():
    spec = importlib.util.spec_from_file_location("eval_advisory", ROOT / "scripts" / "eval_advisory.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_eval_counts_facts_as_kind_and_amount_and_reports_what_the_check_stopped(monkeypatch):
    ev = _eval_script()
    row = next(r for r in ROWS if r["id"] == "thr_two_levels")
    quote = row["text"].splitlines()[2]
    facts = [
        {"kind": "approval_threshold", "value": 2_000_000, "quote": quote, "confidence": 0.9},
        {"kind": "approval_threshold", "value": 2_000_000, "quote": quote, "confidence": 0.8},  # повтор не лишний
        {"kind": "approval_threshold", "value": 20_000_000, "quote": quote, "confidence": 0.9},  # сверка остановит
        {"kind": "joint_signature", "value": None, "quote": quote, "confidence": 0.9},  # и этот
    ]
    answer = json.dumps({"facts": facts}, ensure_ascii=False)
    monkeypatch.setattr(ev, "call", lambda *a: {"ok": True, "text": answer, "s": 0.5, "cost": 0.0})
    item = ev.charter_item("", "", "m", row)
    assert (item["tp"], item["fp"], item["fn"], item["repeats"]) == (1, 0, 1, 1)
    assert (item["check_caught"], item["check_lost"]) == (2, 0) and item["answer"] == answer
    monkeypatch.setattr(ev, "call", lambda *a: {"ok": False, "error": "TimeoutError", "s": 60.0, "cost": 0.0})
    assert ev.charter_item("", "", "m", row)["fn"] == 2


def test_eval_acceptance_thresholds_and_p95():
    ev = _eval_script()
    assert ev.p95([float(x) for x in range(1, 101)]) == 95.0 and ev.p95([]) == 0.0
    # Доля лишних — от фактов, которые модель провела через шлюз: 1 из 50 — ровно 2 %, порог выдержан.
    good = {"charter": {"tp": 49, "fp": 1, "recall": 0.95}, "explain": {"kept_share": 0.8}, "p95_s": 3.0}
    assert all(ev.acceptance(good).values())
    bad = {"charter": {"tp": 48, "fp": 2, "recall": 0.94}, "explain": {"kept_share": 0.79}, "p95_s": 3.01}
    assert not any(ev.acceptance(bad).values())
    # Модель без единого предложенного факта лишних не принесла, но порог полноты её не пропустит.
    silent = ev.acceptance({"charter": {"tp": 0, "fp": 0, "recall": 0.0}, "explain": {"kept_share": 0.8}, "p95_s": 1.0})
    assert silent["false_facts"] and not silent["recall"]
    assert len(ev.load_rows("examples/advisory/charters.jsonl")) == len(ROWS)
