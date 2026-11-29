"""Запрос к модели ограничен, а дневной бюджет работает и без стоимости в ответе провайдера.

Находка U-03 аудита: устав на 131 тысячу знаков уходил в модель почти целиком, у вызова не было ``max_tokens``, а
бюджет в долларах на YandexGPT не срабатывал: Yandex AI Studio стоимость в ответе не присылает.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from mandat.advisory import draft, llm
from mandat.advisory.economy import DailyBudget, Economy, ModelPaused, Settings, Usage
from mandat.console import advisor
from mandat.eval import synth
from mandat.intake.case_loader import load_case_inline

SENTENCE = "Сделки на сумму свыше 300 000 рублей директор совершает только с одобрения общего собрания участников. "


def _case(charter: str):
    manifest = synth.build("ok", 1).inline_manifest()
    for doc in manifest["documents"]:
        if doc["kind"] == "charter_text":
            doc["content"] = charter
    return load_case_inline(manifest)


def test_charter_text_for_the_model_has_a_hard_cap():
    fits = SENTENCE * (llm.MAX_MODEL_CHARS // len(SENTENCE) - 1)
    assert (
        llm.MAX_MODEL_CHARS - len(SENTENCE) < len(llm.charter_messages(fits)[1]["content"]) <= llm.MAX_MODEL_CHARS + 80
    )
    with pytest.raises(llm.ModelInputTooLong) as too_long:
        llm.charter_messages(SENTENCE * 2000)
    assert too_long.value.chars > llm.MAX_MODEL_CHARS
    # Отбор предложений идёт до предела: длинный устав без строк о полномочиях модель получает коротким.
    assert len(llm.charter_messages(SENTENCE + "Общество ведёт учёт. " * 10_000)[1]["content"]) < 300


class NoCall:
    """Клиент модели, которого нельзя вызвать: длинный устав до сети не доходит."""

    model = "local"
    economy = None

    def request_key(self, messages):
        return "k"

    def complete(self, messages, timeout=None):
        raise AssertionError("модель не должна вызываться")


def test_too_long_charter_gets_the_rules_answer_without_a_model_call(monkeypatch):
    case = _case(SENTENCE * 2000)
    advice = advisor.model_advice(case, NoCall())
    assert advice["too_long"] is True and "ответ дают правила" in advice["error"]
    assert advisor.cached_advice(case, NoCall()) is None
    monkeypatch.setattr(llm.OpenAICompatClient, "from_env", classmethod(lambda cls: NoCall()))
    proposal = draft.propose(case)
    assert proposal.origin == "case" and proposal.proposals == () and "знаков" in proposal.note


def test_every_call_carries_max_tokens(monkeypatch):
    sealed = llm.case_charter_messages(_case(SENTENCE))
    client = llm.OpenAICompatClient("http://127.0.0.1:8000/v1", "local")
    assert client.body(sealed)["max_tokens"] == llm.CHARTER_MAX_TOKENS == 600
    monkeypatch.setenv("MANDAT_LLM_EXTRA", json.dumps({"max_tokens": 100}))
    assert client.body(sealed)["max_tokens"] == 100, "настройка может потолок только снизить"
    monkeypatch.setenv("MANDAT_LLM_EXTRA", json.dumps({"max_tokens": 100_000}))
    assert client.body(sealed)["max_tokens"] == llm.CHARTER_MAX_TOKENS


def test_offline_evaluation_calls_carry_their_own_max_tokens(monkeypatch):
    sent: list[dict] = []

    class Response:
        def __init__(self, body: bytes) -> None:
            self.body = body

        def read(self, limit: int) -> bytes:
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

    class Opener:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            return Response(b'{"choices": [{"message": {"content": "{}"}}]}')

    monkeypatch.setenv("MANDAT_LLM_ALLOWED_HOSTS", "127.0.0.1")
    monkeypatch.setattr(llm.urllib.request, "build_opener", lambda *handlers: Opener())
    messages = [{"role": "user", "content": "x"}]
    llm.eval_complete("http://127.0.0.1:8000/v1", "m", "key", messages)
    llm.eval_complete("http://127.0.0.1:8000/v1", "m", "key", messages, max_tokens=llm.EXPLAIN_MAX_TOKENS)
    assert [body["max_tokens"] for body in sent] == [llm.CHARTER_MAX_TOKENS, llm.EXPLAIN_MAX_TOKENS]


# --- бюджет без стоимости в ответе --------------------------------------------------------------------------------


def test_tokens_are_estimated_from_text_length_when_the_provider_sends_none():
    assert Usage.of({"prompt_tokens": 50, "completion_tokens": 5}, sent_chars=9000) == Usage(50, 5, 0.0)
    assert Usage.of(None, sent_chars=300, answer_chars=31) == Usage(100, 11, 0.0)
    assert Usage.of({"cost": 0.002}, sent_chars=3, answer_chars=3).tokens == 2


def test_daily_call_and_token_caps_stop_the_model_without_a_cost():
    calls = Economy(Settings(budget_calls_per_day=2))
    calls.admit()
    calls.admit()
    with pytest.raises(ModelPaused) as paused:
        calls.admit()
    assert paused.value.reason == "budget" and "2 вызовов" in paused.value.note
    tokens = Economy(Settings(budget_tokens_per_day=100))
    tokens.admit()
    tokens.charge(Usage.of(None, sent_chars=300, answer_chars=3))
    with pytest.raises(ModelPaused) as paused:
        tokens.admit()
    assert "100 токенов" in paused.value.note
    today = tokens.snapshot()["today"]
    assert (today["tokens"], today["cap_tokens"], today["calls"], today["exhausted"]) == (101, 100, 1, True)


def test_client_charges_an_estimate_when_the_answer_has_no_usage(monkeypatch):
    meter = Economy(Settings())
    client = llm.OpenAICompatClient("http://127.0.0.1:8000/v1", "local", economy=meter)
    answer = {"choices": [{"message": {"content": "{}"}}]}
    monkeypatch.setattr(llm.OpenAICompatClient, "_post", lambda self, messages, timeout: answer)
    client.complete(llm.case_charter_messages(_case(SENTENCE)))
    snap = meter.snapshot()
    assert snap["prompt_tokens"] > 0 and snap["completion_tokens"] == 1 and snap["today"]["tokens"] > 0


def test_day_counters_survive_a_restart_and_a_new_day_starts_fresh(tmp_path):
    path = tmp_path / "llm-budget.json"
    noon = datetime(2026, 11, 29, 9, 0, tzinfo=UTC).timestamp()
    first = DailyBudget(1.0, 1000, 10, str(path))
    first.call(noon)
    first.add(0.25, noon, tokens=400)
    again = DailyBudget(1.0, 1000, 10, str(path))
    assert (again.calls, again.tokens, again.spent) == (1, 400, 0.25) and not again.exhausted(noon)
    again.add(0.0, noon, tokens=600)
    assert DailyBudget(1.0, 1000, 10, str(path)).exhausted(noon)
    assert not DailyBudget(1.0, 1000, 10, str(path)).exhausted(noon + 24 * 3600)
    path.write_text("{битый", encoding="utf-8")
    assert DailyBudget(1.0, 1000, 10, str(path)).calls == 0


def test_budget_settings_come_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("MANDAT_LLM_BUDGET_TOKENS_PER_DAY", "5000")
    monkeypatch.setenv("MANDAT_LLM_BUDGET_CALLS_PER_DAY", "7")
    monkeypatch.setenv("MANDAT_LLM_BUDGET_FILE", str(tmp_path / "b.json"))
    settings = llm.economy_settings()
    assert (settings.budget_tokens_per_day, settings.budget_calls_per_day) == (5000, 7)
    assert settings.budget_file == str(tmp_path / "b.json")
