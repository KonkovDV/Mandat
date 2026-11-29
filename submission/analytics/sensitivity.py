"""Чувствительность эффекта для ВТБ к двум допущениям, которые измерит только пилот.

Доля юрлиц среди бизнес-клиентов ВТБ (30,6 % — доля юрлиц в реестре МСП) и доля случаев, где ущерб связан
с полномочиями представителя (0,25 в базовом сценарии). Каждая строка — полный пересчёт модели build_model.py
с одним изменённым параметром базового сценария; остальные допущения как в базе.

    python submission/analytics/sensitivity.py   # таблица Markdown для docs/ECONOMICS.md
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _model():
    spec = importlib.util.spec_from_file_location("build_model", HERE / "build_model.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_model"] = module
    spec.loader.exec_module(module)
    return module


def _base_effect(bm) -> dict:
    import json

    return json.loads((bm.ROOT / "src" / "mandat" / "data" / "effect_scenarios.json").read_text(encoding="utf-8"))


def _run(bm, overrides: dict) -> tuple[float, float, float]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        bm.OUT, bm.XLSX, bm.VALUES = out, out / "model.xlsx", out / "model_values.json"
        bm.EFFECT_OVERRIDES = overrides
        values = bm.build()
    b = values["bank"]
    per_check = b["annual_cost"][1] * 1000 / b["events"][1]
    return b["effect_cash"][1], b["payback_cash"][1], per_check


def _ru(x: float, digits: int = 1) -> str:
    return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",")


def main() -> int:
    bm = _model()
    base = _base_effect(bm)
    share = base["authorityShare"]
    rows = [
        ("Доля юрлиц среди бизнес-клиентов ВТБ", "20 %", {"legalEntityShare": 0.20}),
        ("", f"{_ru(100 * base['legalEntityShare'])} % — база", {}),
        ("", "40 %", {"legalEntityShare": 0.40}),
        ("Доля случаев ущерба, связанных с полномочиями", "0,10", {"authorityShare": [share[0], 0.10, share[2]]}),
        ("", f"{_ru(share[1], 2)} — база", {}),
        ("", "0,40", {"authorityShare": [share[0], 0.40, share[2]]}),
    ]
    print(
        "| Допущение | Значение | Денежный эффект банка, млн ₽ в год | Окупаемость, мес. "
        "| Проверка с «Мандатом», ₽ |"
    )
    print("|---|---|---|---|---|")
    cache: dict[str, tuple[float, float, float]] = {}
    for name, label, overrides in rows:
        key = repr(sorted(overrides.items()))
        if key not in cache:
            cache[key] = _run(bm, overrides)
        effect, payback, per_check = cache[key]
        print(f"| {name} | {label} | {_ru(effect)} | {_ru(payback)} | {_ru(per_check, 0)} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
