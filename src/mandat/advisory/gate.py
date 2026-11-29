"""Шлюз детерминизма: что модели можно и чего нельзя.

Предложения модели становятся находками с происхождением ``advisory`` и эффектом «справка»:
свёртка вердикта их не учитывает. Кандидат без дословной цитаты из источника
отбрасывается («без цитаты нет факта»). Сумма факта тоже должна стоять в этой цитате, а сама цитата —
выражать вид и сумму факта: сверка вида и суммы (``consistency.check_quote``) идёт после шлюза цитаты, и
проект заключения юриста (``draft.py``) получает только сверенные факты.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from mandat.advisory.consistency import FACT_KINDS, check_quote, quote_context, ruble_amounts
from mandat.domain.model import EvidenceRef, ExtractionMethod, Finding, TextDocument
from mandat.domain.verdict import LegalEffect
from mandat.intake.charter import CandidateFact, quote_is_grounded

FORBIDDEN_LLM_ACTIONS = frozenset({"change_verdict", "approve_rule", "grant_right", "call_tool", "send_data"})
# Цитата короче этого — не доказательство: одна буква или одно слово стоят почти в любом уставе.
MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 2
LLM_WRITES_VERDICT = False
LLM_SELECTS_RULES = False


@dataclass(frozen=True)
class GateResult:
    accepted: tuple[CandidateFact, ...]
    dropped: tuple[str, ...]
    # Факты с дословной цитатой и достаточной уверенностью, чьей суммы нет в цитате или которые не прошли сверку вида
    # и суммы. В работу они не идут; замер (scripts/eval_advisory.py) считает по ним, сколько неверных фактов
    # остановила сверка.
    mismatched: tuple[CandidateFact, ...] = ()


def _confidence(raw: object) -> float | None:
    """Уверенность модели: конечное число от 0 до 1, не boolean и не строка. Иначе ``None``."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) and 0.0 <= value <= 1.0 else None


def _on_words(quote: str, source: str) -> bool:
    """Цитата стоит в источнике дословно и целыми словами: не начинается и не кончается посреди слова."""

    def norm(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip().casefold()

    needle, hay = norm(quote), norm(source)
    start = hay.find(needle) if needle else -1
    while start >= 0:
        end = start + len(needle)
        if (start == 0 or not hay[start - 1].isalnum()) and (end == len(hay) or not hay[end].isalnum()):
            return True
        start = hay.find(needle, start + 1)
    return False


def _amount(raw: object) -> int | None:
    """Сумма из ответа модели: только целое неотрицательное число без потери точности, не boolean."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float) and math.isfinite(raw) and raw.is_integer() and raw >= 0:
        return int(raw)
    return None


def ground_candidates(
    raw: list[dict[str, Any]], doc: TextDocument, *, min_confidence: float = 0.5, seen: str | None = None
) -> GateResult:
    """Оставляем только кандидатов с цитатой из документа, достаточной уверенностью и видом и суммой из цитаты.

    ``seen`` — обезличенный текст, который получила модель: ФИО в нём заменены метками, и цитата с меткой
    «[ФИО]» дословно стоит там, а не в исходном уставе. Такая цитата тоже считается найденной.
    """
    if not (isinstance(min_confidence, (int, float)) and math.isfinite(min_confidence) and 0 <= min_confidence <= 1):
        # NaN в пороге сделал бы сравнение всегда ложным: факт с любой уверенностью прошёл бы.
        raise ValueError("min_confidence: конечное число от 0 до 1")
    accepted: list[CandidateFact] = []
    dropped: list[str] = []
    mismatched: list[CandidateFact] = []
    for item in raw:
        quote = str(item.get("quote") or "")
        kind = str(item.get("kind") or "")
        confidence = _confidence(item.get("confidence"))
        if kind not in FACT_KINDS:
            dropped.append(f"неизвестный вид факта {kind!r}")
            continue
        if len(quote.strip()) < MIN_QUOTE_CHARS or len(quote.split()) < MIN_QUOTE_WORDS:
            dropped.append(f"цитата короче {MIN_QUOTE_CHARS} знаков или двух слов: факт не на чем проверить")
            continue
        in_doc = quote_is_grounded(quote, doc.text) and _on_words(quote, doc.text)
        if not (in_doc or (seen is not None and quote_is_grounded(quote, seen) and _on_words(quote, seen))):
            dropped.append("цитата не найдена в документе")
            continue
        if confidence is None:
            dropped.append("уверенность не число от 0 до 1: кейс уходит человеку")
            continue
        if confidence < min_confidence:
            dropped.append("низкая уверенность: кейс уходит человеку")
            continue
        value = _amount(item.get("value"))
        start = doc.text.find(quote.strip()[:40])
        locator = f"text:{start}-{start + len(quote)}" if start >= 0 else "text"
        fact = CandidateFact(
            kind,
            value,
            quote,
            EvidenceRef(doc.doc_id, doc.sha256, locator, quote=quote[:400]),
            ExtractionMethod.LLM_ADVISORY,
            confidence,
        )
        if value is not None and Decimal(value) not in ruble_amounts(quote):
            # Цитата дословная, а сумма — слова модели: «свыше 100 000 руб.» с порогом 900 000 000 не факт устава.
            # Текст устава может сам велеть модели вернуть такую сумму (проверено на стенде 28.11.2026). Сумма
            # прописью («десять миллионов рублей») и нижняя граница диапазона в цитате тоже считаются.
            dropped.append("суммы нет в цитате: сумма — слова модели, а не устава")
            mismatched.append(fact)
            continue
        # Сверка вида и суммы: цитата должна сама выражать факт, а фраза, из которой она взята, — не быть командой.
        reason = check_quote(kind, value, quote, quote_context(quote, doc.text if in_doc else seen or ""))
        if reason is not None:
            dropped.append(reason)
            mismatched.append(fact)
            continue
        accepted.append(fact)
    return GateResult(tuple(accepted), tuple(dropped), tuple(mismatched))


def as_advisory_findings(candidates: tuple[CandidateFact, ...]) -> list[Finding]:
    return [
        Finding(
            rule_id="ADVISORY-LLM",
            check="charter",
            effect=LegalEffect.INFO,
            message=f"Модель предлагает факт «{c.kind}» по цитате; решение — за правилами и сотрудником",
            norm_ref="—",
            refs=(c.ref,),
            rule_status="advisory",
            origin="advisory",
        )
        for c in candidates
    ]
