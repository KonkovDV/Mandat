"""Сравнение моделей для советника на двух задачах «Мандата» и приёмка модели для контура банка.

1. Устав: ограничения полномочий директора из уставов с эталоном (`examples/advisory/charters.jsonl`, набор v2;
   `--charters` добавляет свои наборы, например уставы пилота). Ответ модели проходит тот же шлюз, что в работе
   (`ground_candidates`): факт без дословной цитаты отбрасывается, факт с цитатой, которая не выражает его вид или
   сумму, отбрасывает сверка вида и суммы. Факт — пара «вид, сумма»: считаем верные, лишние (такого ограничения
   в эталоне нет) и пропущенные; повтор верного факта лишним не считается. Отдельно — сколько неверных фактов
   остановила сверка и сколько верных она отбросила.
2. Пояснение: вердикт и находки 14 демо-кейсов (`examples/cases`) объясняются сотруднику через `explain`;
   считаем, сколько фраз прошло фильтр и сколько отброшено.

Время ответа — медиана и 95-й процентиль по всем вызовам. Итог сверяется с порогами приёмки модели для контура
банка (`ACCEPT`, docs/PILOT.md): ноль лишних фактов, найдено не меньше 95 % ограничений, фильтр принимает не меньше
80 % фраз пояснения, 95-й процентиль ответа не больше 3 с.

Модель вызывается через `mandat.advisory.llm.eval_complete`: единственная точка выхода к модели остаётся
в `advisory/llm.py`, а в защищённых режимах (pilot, prod) оценка не запускается.

    python scripts/eval_advisory.py --models mistralai/mistral-small-3.2-24b-instruct,qwen/qwen3-32b \
        --out var/eval/advisory.json

Адрес и ключ — в EVAL_LLM_BASE_URL и EVAL_LLM_API_KEY, хост модели — в MANDAT_LLM_ALLOWED_HOSTS, например:

    MANDAT_LLM_ALLOWED_HOSTS=openrouter.ai EVAL_LLM_BASE_URL=https://openrouter.ai/api/v1 EVAL_LLM_API_KEY=… \
        python scripts/eval_advisory.py --models …
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mandat.advisory.explainer import explain, facts_of
from mandat.advisory.gate import ground_candidates
from mandat.advisory.llm import CHARTER_MAX_TOKENS, EXPLAIN_MAX_TOKENS, charter_messages, eval_complete, parse_facts
from mandat.domain.model import TextDocument
from mandat.intake.case_loader import load_case_dir
from mandat.intake.charter import CandidateFact
from mandat.services.verify import verify_case

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "Может ли представитель провести эту операцию и что делать сотруднику?"
# Для OpenRouter: только провайдеры без хранения запросов, стоимость вызова в ответе, без рассуждений вслух.
EXTRA = {"provider": {"data_collection": "deny"}, "usage": {"include": True}, "reasoning": {"enabled": False}}
TIMEOUT = 90.0
CHARTERS = "examples/advisory/charters.jsonl"
# Пороги приёмки модели для контура банка (docs/PILOT.md, «Выбор модели для контура банка»). Лишний факт
# ужесточает черновик заключения и снимается юристом, пропуск опаснее: поэтому лишних — доля, полнота — строгая.
ACCEPT = {"false_share": 0.02, "recall": 0.95, "explain_kept": 0.80, "p95_s": 3.0}


def call(
    base: str, key: str, model: str, messages: list[dict[str, str]], max_tokens: int = CHARTER_MAX_TOKENS
) -> dict[str, Any]:
    extra = dict(EXTRA)
    if model.startswith("openai/gpt-oss"):  # у этих моделей рассуждение не выключается, только сокращается
        extra["reasoning"] = {"effort": "low"}
    t0 = time.monotonic()
    try:
        out = eval_complete(base, model, key, messages, extra=extra, timeout=TIMEOUT, max_tokens=max_tokens)
    except Exception as exc:  # noqa: BLE001 — сбой вызова учитывается как ошибка модели
        return {"ok": False, "error": type(exc).__name__, "s": time.monotonic() - t0, "cost": 0.0}
    return {"ok": True, "text": out["text"], "s": time.monotonic() - t0, "cost": float(out["usage"].get("cost") or 0)}


def _key(kind: str, value: object) -> tuple[str, int | None]:
    """Факт для сравнения с эталоном: вид и сумма порога; у подписи и крупной сделки суммы нет."""
    return kind, int(value) if kind == "approval_threshold" and isinstance(value, (int, float)) else None


def _keys(facts: tuple[CandidateFact, ...]) -> set[tuple[str, int | None]]:
    return {_key(f.kind, f.value) for f in facts}


def charter_item(base: str, key: str, model: str, row: dict[str, Any]) -> dict[str, Any]:
    text = row["text"]
    doc = TextDocument(row["id"], hashlib.sha256(text.encode()).hexdigest(), "charter_text", text)
    messages = charter_messages(text)
    want = {_key(e["kind"], e["value"]) for e in row["expected"]}
    res = call(base, key, model, messages)
    if not res["ok"]:
        return {"id": row["id"], **res, "tp": 0, "fp": 0, "fn": len(want), "json": False, "repeats": 0,
                "check_caught": 0, "check_lost": 0}  # fmt: skip
    raw = parse_facts(res["text"])
    gate = ground_candidates(raw, doc, seen=messages[1]["content"])
    got, stopped = _keys(gate.accepted), _keys(gate.mismatched)
    return {
        "id": row["id"], "ok": True, "s": res["s"], "cost": res["cost"], "json": bool(raw) or "{" in res["text"],
        "tp": len(got & want), "fp": len(got - want), "fn": len(want - got),
        "repeats": len(gate.accepted) - len(got),
        # Сверка вида и суммы: неверные факты, которые она остановила, и верные, которые она отбросила.
        "check_caught": len(stopped - want - got), "check_lost": len((stopped & want) - got),
        "got": sorted(got, key=str), "dropped": list(gate.dropped),
        "answer": res["text"][:4000],  # ответ модели: пересчёт без новых вызовов и след для протокола приёмки
    }  # fmt: skip


def explain_item(base: str, key: str, model: str, case_dir: Path) -> dict[str, Any]:
    report = verify_case(load_case_dir(case_dir)).as_dict()
    meta: dict[str, Any] = {}

    def complete(messages: list[dict[str, str]]) -> str:
        meta.update(call(base, key, model, messages, EXPLAIN_MAX_TOKENS))
        return str(meta.get("text") or "")

    kept, dropped = explain(QUESTION, facts_of(report), complete)
    return {"id": case_dir.name, "ok": meta.get("ok", False), "s": meta.get("s", 0.0), "cost": meta.get("cost", 0.0),
            "kept": len(kept), "dropped": dropped}  # fmt: skip


def p95(values: list[float]) -> float:
    """95-й процентиль по ближайшему рангу: не меньше 95 % значений."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)] if ordered else 0.0


def acceptance(result: dict[str, Any]) -> dict[str, bool]:
    c, e = result["charter"], result["explain"]
    return {
        "false_facts": c["fp"] <= ACCEPT["false_share"] * (c["tp"] + c["fp"]),
        "recall": c["recall"] >= ACCEPT["recall"],
        "explain_kept": e["kept_share"] >= ACCEPT["explain_kept"],
        "p95_s": result["p95_s"] <= ACCEPT["p95_s"],
    }


def load_rows(paths: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in (p.strip() for p in paths.split(",") if p.strip()):
        path = Path(name) if Path(name).exists() else ROOT / name
        rows += [json.loads(x) for x in path.read_text("utf-8").splitlines() if x.strip()]
    return rows


def run_model(base: str, key: str, model: str, workers: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
    cases = sorted(p for p in (ROOT / "examples/cases").iterdir() if p.is_dir())
    with ThreadPoolExecutor(workers) as pool:
        ch = list(pool.map(lambda r: charter_item(base, key, model, r), rows))
        ex = list(pool.map(lambda c: explain_item(base, key, model, c), cases))
    tp, fp, fn = (sum(x[k] for x in ch) for k in ("tp", "fp", "fn"))
    kept, dropped = (sum(x[k] for x in ex) for k in ("kept", "dropped"))
    calls = ch + ex
    result = {
        "model": model,
        "charter": {"rows": len(ch), "expected": tp + fn, "tp": tp, "fp": fp, "fn": fn,
                    "precision": round(tp / ((tp + fp) or 1), 3), "recall": round(tp / ((tp + fn) or 1), 3),
                    "errors": sum(not x["ok"] for x in ch), "cases_with_false_fact": sum(x["fp"] > 0 for x in ch),
                    "repeats": sum(x["repeats"] for x in ch), "check_caught": sum(x["check_caught"] for x in ch),
                    "check_lost": sum(x["check_lost"] for x in ch)},
        "explain": {"kept": kept, "dropped": dropped, "kept_share": round(kept / ((kept + dropped) or 1), 3),
                    "errors": sum(not x["ok"] for x in ex)},
        "median_s": round(statistics.median(x["s"] for x in calls), 2),
        "p95_s": round(p95([x["s"] for x in calls]), 2),
        "cost_usd": round(sum(x.get("cost", 0.0) for x in calls), 5),
        "calls": len(calls),
        "details": {"charter": ch, "explain": ex},
    }  # fmt: skip
    result["acceptance"] = acceptance(result)
    return result


def _yes(flag: bool) -> str:
    return "да" if flag else "нет"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--out", default="var/eval/advisory.json")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=TIMEOUT, help="предел одного вызова, с")
    ap.add_argument("--extra", help="JSON доп. полей вместо полей OpenRouter; '{}' — без них (Yandex AI Studio)")
    ap.add_argument("--charters", default=CHARTERS, help="наборы уставов с эталоном через запятую (JSONL)")
    args = ap.parse_args()
    globals()["TIMEOUT"] = args.timeout
    if args.extra is not None:
        globals()["EXTRA"] = json.loads(args.extra)
    base = os.environ.get("EVAL_LLM_BASE_URL", "")
    key = os.environ.get("EVAL_LLM_API_KEY", "")
    rows = load_rows(args.charters)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for model in (m.strip() for m in args.models.split(",") if m.strip()):
        results.append(run_model(base, key, model, args.workers, rows))
        # Файл переписывается после каждой модели: долгий прогон, прерванный на середине, не теряет готовое.
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")
    head = ("модель", "устав: верно / лишних / пропущено", "найдено, %", "сверка отбросила: неверных / верных")
    head += ("пояснение: фраз / отброшено", "медиана / p95, с", "цена прогона, $")
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for r in results:
        c, e = r["charter"], r["explain"]
        cells = (r["model"], f"{c['tp']} / {c['fp']} / {c['fn']}", round(100 * c["recall"], 1))
        cells += (f"{c['check_caught']} / {c['check_lost']}", f"{e['kept']} / {e['dropped']}")
        cells += (f"{r['median_s']} / {r['p95_s']}", r["cost_usd"])
        print("| " + " | ".join(map(str, cells)) + " |")
    head = ("модель", "лишних ≤ 2 % фактов", "найдено ≥ 95 %", "фильтр принимает ≥ 80 % фраз", "p95 ≤ 3 с", "принята")
    print("\n| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for r in results:
        a = r["acceptance"]
        cells = (r["model"], *(_yes(a[k]) for k in ("false_facts", "recall", "explain_kept", "p95_s")))
        print("| " + " | ".join((*cells, _yes(all(a.values())))) + " |")


if __name__ == "__main__":
    main()
