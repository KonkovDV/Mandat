"""Чувствительность модели к допущениям, которые измерит пилот, и точка безубыточности для команды.

1. Эффект для банка: доля юрлиц среди бизнес-клиентов банка (30,6 % — доля юрлиц в реестре МСП) и доля случаев,
   где ущерб связан с полномочиями представителя (0,25 в базовом сценарии).
2. Проект для команды: сколько банков уровня 1, кроме первого, нужно к 2031 году, чтобы NPV базового сценария
   с остаточной стоимостью стал неотрицательным; цены и найм — как в базе.

Каждая строка — полный пересчёт модели build_model.py с одним изменённым параметром базового сценария,
остальные допущения как в базе. Результат — таблицы Markdown для docs/ECONOMICS.md и out/sensitivity.json,
из которого берёт числа слайд A19 презентации.

    python submission/analytics/sensitivity.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out" / "sensitivity.json"


def _model():
    spec = importlib.util.spec_from_file_location("build_model", HERE / "build_model.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_model"] = module
    spec.loader.exec_module(module)
    return module


def _run(bm, effect: dict, inputs: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        bm.OUT, bm.XLSX, bm.VALUES = out, out / "model.xlsx", out / "model_values.json"
        bm.EFFECT_OVERRIDES, bm.INPUT_OVERRIDES = effect, inputs
        values = bm.build()
    b, c = values["bank"], values["calc"][1]["const"]
    return {
        "effect_cash": b["effect_cash"][1],
        "payback_months": b["payback_cash"][1],
        "rub_per_check": b["annual_cost"][1] * 1000 / b["events"][1],
        "npv_tv": c["npv_tv"],
        "irr": c["irr"] if isinstance(c["irr"], (int, float)) else None,
        "funding": c["funding"],
    }


def _ru(x: float, digits: int = 1) -> str:
    return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",").replace("-", "−")


def main() -> int:
    bm = _model()
    effect = json.loads((bm.ROOT / "src" / "mandat" / "data" / "effect_scenarios.json").read_text(encoding="utf-8"))
    inputs = json.loads((HERE / "data" / "inputs.json").read_text(encoding="utf-8"))
    share = effect["authorityShare"]
    t1 = next(d for d in inputs["plan"]["deals"] if d["id"] == "new_t1")["values"]

    def t1_base(row: list[int]) -> dict:
        return {"new_t1": [t1[0], row, t1[2]]}

    assumptions = [
        ("Доля юрлиц среди бизнес-клиентов банка", "20 %", {"legalEntityShare": 0.20}, {}),
        ("", f"{_ru(100 * effect['legalEntityShare'])} % — база", {}, {}),
        ("", "40 %", {"legalEntityShare": 0.40}, {}),
        ("Доля случаев ущерба, связанных с полномочиями", "0,10", {"authorityShare": [share[0], 0.10, share[2]]}, {}),
        ("", f"{_ru(share[1], 2)} — база", {}, {}),
        ("", "0,40", {"authorityShare": [share[0], 0.40, share[2]]}, {}),
    ]
    base_row = t1[1]
    vendor = [
        (sum(base_row), "база: " + ", ".join(str(2027 + i) for i, n in enumerate(base_row) for _ in range(n)), {}),
        (3, "2029, 2030, 2031", t1_base([0, 0, 1, 1, 1])),
        (4, "по одному в год с 2028", t1_base(inputs["plan"]["five_t1"]["values"])),
        (5, "с 2028, в 2031 — два", t1_base([0, 1, 1, 1, 2])),
    ]
    cache: dict[str, dict] = {}

    def run(eff: dict, inp: dict) -> dict:
        key = json.dumps([eff, inp], sort_keys=True)
        if key not in cache:
            cache[key] = _run(bm, eff, inp)
        return cache[key]

    result: dict[str, list] = {"assumptions": [], "vendor": []}
    print(
        "| Допущение | Значение | Денежный эффект банка, млн ₽ в год | Окупаемость, мес. | Проверка с «Мандатом», ₽ |"
    )
    print("|---|---|---|---|---|")
    for name, label, eff, inp in assumptions:
        r = run(eff, inp)
        result["assumptions"].append({"name": name, "label": label, **r})
        cells = [name, label, _ru(r["effect_cash"]), _ru(r["payback_months"]), _ru(r["rub_per_check"], 0)]
        print("| " + " | ".join(cells) + " |")
    print()
    print(
        "| Банков уровня 1 к 2031 году, кроме первого | Когда | NPV с остаточной стоимостью, млн ₽ | IRR "
        "| Внешнее финансирование, млн ₽ |"
    )
    print("|---|---|---|---|---|")
    for banks, when, inp in vendor:
        r = run({}, inp)
        result["vendor"].append({"banks_t1_other": banks, "when": when, **r})
        irr = "не определён" if r["irr"] is None else f"{_ru(100 * r['irr'], 0)} %"
        print(f"| {banks} | {when} | {_ru(r['npv_tv'])} | {irr} | {_ru(r['funding'], 0)} |")
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
