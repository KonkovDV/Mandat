"""Сайт проекта для GitHub Pages: девять страниц, у каждой свои данные из настоящего прогона.

Страницы — шаблоны ``site/*.html``. Числа подставляются из ``evidence.json``, деньги — из пересчитанной модели пакета
аналитики, календарь норм — из пакета правил, доказательства — из таблиц ``submission/README.md`` и ``README.md``,
слайды — из ``site/slides`` (их выгружает ``submission/deck/export_slides.py`` после сборки колоды), фото амбассадора
и 3D-значки — из ``site/img`` (их пишет ``submission/deck/import_visuals.py`` из файлов Figma, docs/VISUALS.md).
Кейсы, удостоверение, журнал и сценарий захвата берутся из ``mandat demo``, ``mandat monitor`` и ``mandat showcase``
этого же коммита. На сайт уходят HTML-отчёты, выдержки из отчётов JSON, одно удостоверение со списками статусов,
открытый ключ стенда и доказательство одной записи журнала. Закрытые ключи стенда и журнал целиком остаются
во временном каталоге. Внешних запросов у страниц нет: шрифт, скрипты и стили лежат рядом, политика CSP
разрешает только свой адрес.

    python scripts/build_site.py --out _site
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from string import Template
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mandat import __version__  # noqa: E402
from mandat.audit import journal, merkle  # noqa: E402
from mandat.data import load_json  # noqa: E402
from mandat.rules.pack import default_pack  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
import effect_model  # noqa: E402

SITE = ROOT / "site"
# Шрифты сайта — WOFF2 (site/fonts), в разы легче TTF из колоды: Golos Text для текста, Manrope для заголовков
# и чисел, курсив Cormorant Garamond для акцентного слова.
FONTS = (
    "GolosText-Regular.woff2",
    "GolosText-SemiBold.woff2",
    "GolosText-Bold.woff2",
    "Manrope-cyrillic.woff2",
    "Manrope-latin.woff2",
    "CormorantGaramond-SemiBoldItalic-cyrillic.woff2",
)
LICENSES = ("OFL.txt", "OFL-Manrope.txt", "OFL-CormorantGaramond.txt")  # Golos Text, Manrope, Cormorant Garamond
STATIC = (
    "style.css",
    "favicon.svg",
    "manifest.webmanifest",
    "apple-touch-icon.png",
    "icon-192.png",
    "icon-512.png",
    "og.jpg",
)
MATERIALS = {
    "Mandat.pdf": ROOT / "submission" / "slides" / "Mandat.pdf",
    "Mandat.pptx": ROOT / "submission" / "slides" / "Mandat.pptx",
    "Mandat_Tochka.pdf": ROOT / "submission" / "slides" / "Mandat_Tochka.pdf",
    "Mandat_Tochka.pptx": ROOT / "submission" / "slides" / "Mandat_Tochka.pptx",
    "Mandat_analytics_all.pdf": ROOT / "submission" / "analytics" / "out" / "Mandat_analytics_all.pdf",
    "Mandat_financial_model.xlsx": ROOT / "submission" / "analytics" / "out" / "Mandat_financial_model.xlsx",
    "Mandat_demo.mp4": ROOT / "submission" / "video" / "out" / "Mandat_demo.mp4",
}
VERDICTS = {
    "confirmed": ("подтверждено", "ok"),
    "refuted": ("опровергнуто", "no"),
    "needs_review": ("на разбор", "review"),
    "insufficient_data": ("недостаточно данных", "gap"),
}
REPO = "https://github.com/KonkovDV/Mandat"
# Адрес страницы на GitHub Pages: нужен метаданным Open Graph и ссылкам в колоде, браузер по нему ничего не грузит.
SITE_URL = "https://konkovdv.github.io/Mandat/"
# Описание кода для поисковиков (schema.org) на главной: что это, где исходники, лицензия и версия релиза.
SOFTWARE = {
    "@context": "https://schema.org",
    "@type": "SoftwareSourceCode",
    "name": "Мандат",
    "description": "Проверка полномочий представителя компании для банка: МЧД, ЕГРЮЛ и устав на дату операции",
    "url": SITE_URL,
    "codeRepository": REPO,
    "license": "https://opensource.org/license/mit",
    "programmingLanguage": "Python",
    "inLanguage": "ru",
    "version": __version__,
}
# Страницы в порядке меню. Главная в меню не входит: на неё ведёт знак в шапке.
PAGES = (
    ("index", "Главная"),
    ("cases", "Кейсы"),
    ("showcase", "Захват"),
    ("verify", "Проверка"),
    ("economics", "Экономика"),
    ("pilot", "Пилот"),
    ("law", "Закон"),
    ("criteria", "Доказательства"),
    ("pitch", "Слайды"),
)
# Страницы по прямой ссылке: в меню, «Назад» и «Дальше» и маршруты они не входят. Инвестиционная презентация
# для программы Точки открывается из заявки в Точку; колода — submission/deck/tochka_slides.js, make deck-tochka.
DIRECT = (("tochka", "Инвестиционная презентация для программы Точки"),)
# Политика страниц: скрипты, стили, шрифты и картинки — только со своего адреса; встроенных скриптов и стилей нет.
# 'inline-speculation-rules' разрешает только JSON правил предзагрузки (SPECULATION), а не встроенный код.
CSP = (
    "default-src 'self'; script-src 'self' 'inline-speculation-rules'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'self'; form-action 'none'"
)
# Страница, на ссылку которой навели курсор, готовится заранее (Speculation Rules в Chrome и Edge) и открывается
# мгновенно. Только страницы сайта: файлы для скачивания, отчёты, слайды и шрифты не трогаем.
SPECULATION = (
    '<script type="speculationrules">{"prerender":[{"where":{"and":[{"href_matches":"/Mandat/*"},'
    '{"not":{"href_matches":"/Mandat/materials/*"}},{"not":{"href_matches":"/Mandat/reports/*"}},'
    '{"not":{"href_matches":"/Mandat/slides/*"}},{"not":{"href_matches":"/Mandat/assets/*"}}]},'
    '"eagerness":"moderate"}]}</script>'
)
# Сценарий показа: события захвата для mandat monitor и кейс, удостоверение которого проверяется в браузере.
TAKEOVER = ROOT / "examples" / "events" / "takeover.json"
VERIFY_CASE = "14_old_director_charter_cleared"
EFFECT_ORDER = {"refutes": 0, "needs_review": 1, "not_verified": 2, "info": 3, "supports": 4}
CHECK_MARK = {
    "ok": "ok",
    "refuted": "no",
    "review": "review",
    "not_verified": "gap",
    "info_only": "skip",
    "not_applicable": "skip",
    "waived": "skip",
}
CHECK_WORD = {
    "ok": "сходится",
    "refuted": "опровергает",
    "review": "нужен человек",
    "not_verified": "не проверено",
    "info_only": "справка",
    "not_applicable": "не применимо",
    "waived": "не требуется на стенде",
}


def _num(value: float, digits: int = 0) -> str:
    """Число по-русски: узкий неразрывный пробел между разрядами и запятая."""
    text = f"{value:,.{digits}f}".replace(",", "\u202f").replace(".", ",")
    return text


def _plural(n: int, one: str, few: str, many: str) -> str:
    tail = n % 100
    if 11 <= tail <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def _day(value: date | None) -> str:
    return f"{value:%d.%m.%Y}" if value is not None else "—"


def _ru(iso: str | None) -> str:
    return "—" if not iso else f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}"


def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _json_block(payload: Any) -> str:
    """JSON для <script type="application/json">: «<», «>» и «&» экранированы, блок нельзя закрыть данными."""
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    for char, code in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), (" ", "\\u2028"), (" ", "\\u2029")):
        text = text.replace(char, code)
    return text


def _cli(*args: str) -> str:
    """Команда mandat в этом же процессе; вывод перехватывается, ненулевой код — ошибка сборки."""
    from mandat.cli import main

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(list(args))
    if code != 0:
        raise SystemExit(f"mandat {' '.join(args)} завершился с кодом {code}")
    return buffer.getvalue()


# ---------- Стенд: демо, событие захвата, сценарий ----------


def _stand(tmp: Path, demo_dir: Path | None) -> dict[str, Path]:
    """Каталоги прогона: демо, его копия после события захвата и сценарий mandat showcase."""
    demo = tmp / "demo"
    if demo_dir is None:
        _cli("demo", "--out", str(demo))
    else:
        shutil.copytree(demo_dir, demo)
    after = tmp / "after"
    shutil.copytree(demo, after)
    _cli("monitor", str(TAKEOVER), "--status-dir", str(after / "status"))
    showcase = tmp / "showcase"
    _cli("showcase", "--out", str(showcase))
    return {"demo": demo, "after": after, "showcase": showcase}


# ---------- Данные страниц ----------


def _cases(evidence: dict, demo: Path) -> list[dict[str, Any]]:
    """Выдержка из отчётов демо: вердикт, проверки, находки с нормой и даты для оси времени."""
    out = []
    for case_id, result in evidence["demo_cases"]["results"].items():
        folder = ROOT / "examples" / "cases" / case_id
        manifest = json.loads((folder / "case.json").read_text(encoding="utf-8"))
        egrul = json.loads((folder / "egrul.json").read_text(encoding="utf-8"))
        report = json.loads((demo / f"{case_id}.json").read_text(encoding="utf-8"))
        label, css = VERDICTS[report["verdict"]]
        if report["verdict"] != result["verdict"]:
            raise SystemExit(f"{case_id}: в evidence.json {result['verdict']}, а демо дало {report['verdict']}")
        findings = sorted(report["findings"], key=lambda f: (EFFECT_ORDER.get(f["effect"], 9), f["rule_id"]))
        registry = manifest.get("registry", {})
        out.append(
            {
                "id": case_id,
                "title": manifest.get("title", case_id),
                "verdict": report["verdict"],
                "label": label,
                "css": css,
                "operation": {
                    "name": report["operation"]["name"],
                    "date": report["operation"]["date"],
                    "amount": report["operation"].get("amount_rub"),
                },
                "org": report["organization"]["name"],
                "requester": report["requester"]["full_name"],
                "objection": report.get("objection") or "",
                "checks": [
                    {
                        "label": check["label"],
                        "status": check["status"],
                        "mark": CHECK_MARK.get(check["status"], "skip"),
                        "word": CHECK_WORD.get(check["status"], check["status"]),
                    }
                    for check in report["checks"].values()
                ],
                "findings": [
                    {
                        "rule": f["rule_id"],
                        "effect": f["effect"],
                        "message": f["message"],
                        "norm": f.get("norm_ref") or "",
                        "step": f.get("next_step") or "",
                        "unit": f.get("unit") or "",
                        "loc": "; ".join(ref.get("locator") or "" for ref in f.get("refs", []) if ref.get("locator")),
                    }
                    for f in findings
                ],
                "next_steps": [{"action": s["action"], "unit": s.get("unit") or ""} for s in report["next_steps"]],
                "routing": report["routing"],
                "chain_kind": report["chain"]["kind"],
                "timeline": {
                    "executives": [
                        {
                            "name": e["full_name"],
                            "from": e.get("valid_from"),
                            "to": e.get("valid_to"),
                            "unreliable": bool(e.get("unreliable")),
                        }
                        for e in egrul.get("executives", [])
                    ],
                    "documents": [
                        {
                            "number": d["number"],
                            "issue": d.get("issue_date"),
                            "until": d.get("effective_until") or d.get("valid_until"),
                            "by_law": bool(d.get("term_by_law")),
                            "signer": d.get("signer") or "",
                            "to": ", ".join(d.get("representatives") or []),
                            "parent": d.get("parent_number"),
                            "status": registry.get(d["number"], "no_answer"),
                        }
                        for d in report["chain"].get("documents", [])
                    ],
                    "op": report["operation"]["date"],
                    "extracted": egrul.get("extracted_at"),
                },
                "report": f"reports/{case_id}.html",
            }
        )
    return out


# ---------- Ядро на сборке: ответ на каждый день и на каждое сочетание фактов ----------

LAB_CASE = "14_old_director_charter_cleared"
DECIDES = {
    "refuted": "refutes",
    "needs_review": "needs_review",
    "insufficient_data": "not_verified",
    "confirmed": "info",
}
# Звено цепочки, которое называет правило: по нему страница подсвечивает схему.
LINK_OF = {"R-EIO": "eio", "R-BNK": "org", "R-ID": "org", "R-SUB": "sub", "R-CHR": "charter", "R-JNT": "poa"}


def _lab_case() -> tuple[dict[str, Any], dict[str, Any], dict[str, bytes]]:
    folder = ROOT / "examples" / "cases" / LAB_CASE
    manifest = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    egrul = json.loads((folder / "egrul.json").read_text(encoding="utf-8"))
    files = {d["id"]: (folder / d["path"]).read_bytes() for d in manifest["documents"]}
    return manifest, egrul, files


def _answer(manifest: dict[str, Any], egrul: dict[str, Any], files: dict[str, bytes]) -> dict[str, Any]:
    """Вердикт ядра и находки, которые его решили. Проверки, отключённые на стенде (waived), не решают."""
    from mandat.intake.case_loader import load_case_from_manifest
    from mandat.services.verify import verify_case

    docs = {**files, "egrul": json.dumps(egrul, ensure_ascii=False).encode("utf-8")}
    report = verify_case(load_case_from_manifest(manifest, lambda d: docs[d["id"]]), profile="demo").as_dict()
    waived = {k for k, v in report["checks"].items() if v["status"] == "waived"}
    want = DECIDES[report["verdict"]]
    deciding = [f for f in report["findings"] if f["effect"] == want and f["check"] not in waived]
    label, css = VERDICTS[report["verdict"]]
    return {
        "verdict": report["verdict"],
        "label": label,
        "css": css,
        "why": [
            {
                "rule": f["rule_id"],
                "message": f["message"],
                "norm": f.get("norm_ref") or "",
                "step": f.get("next_step") or "",
                "link": LINK_OF.get(f["rule_id"].rsplit("-", 1)[0], "poa"),
            }
            for f in deciding[:3]
        ],
    }


def _scrub() -> dict[str, Any]:
    """Кейс 14 на каждый день: тот же пакет документов, меняется только дата операции."""
    from datetime import timedelta

    manifest, egrul, files = _lab_case()
    start, end = date(2026, 1, 15), date(2027, 4, 15)
    segments: list[dict[str, Any]] = []
    day = start
    while day <= end:
        probe = json.loads(json.dumps(manifest))
        probe["operation"]["date"] = day.isoformat()
        answer = _answer(probe, egrul, files)
        key = (answer["verdict"], tuple(w["rule"] for w in answer["why"]))
        if segments and segments[-1]["key"] == key:
            segments[-1]["to"] = day.isoformat()
        else:
            segments.append({"key": key, "from": day.isoformat(), "to": day.isoformat(), **answer})
        day += timedelta(days=1)
    for s in segments:
        del s["key"]
    root = (ROOT / "examples" / "cases" / LAB_CASE / "poa-root.xml").read_text(encoding="utf-8")
    issued = re.search(r'ДатаВыдДовер="([^"]+)"', root)
    until = re.search(r'СрокДейст="([^"]+)"', root)
    executives = egrul["executives"]
    marks = [
        {"date": issued.group(1) if issued else None, "text": "выдана МЧД"},
        {"date": executives[1]["valid_from"], "text": "новый директор в ЕГРЮЛ"},
        {"date": egrul.get("extracted_at"), "text": "выписка ЕГРЮЛ"},
        {"date": until.group(1) if until else None, "text": "срок МЧД"},
    ]
    return {
        "case": LAB_CASE,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "op": manifest["operation"]["date"],
        "amount": manifest["operation"]["amount_rub"],
        "segments": segments,
        "marks": [m for m in marks if m["date"]],
    }


def _whatif() -> dict[str, Any]:
    """Кейс 14 и сочетания фактов: реестр МЧД (действует, отменена, молчит) и четыре переключателя."""
    from datetime import timedelta
    from itertools import product

    manifest, egrul, files = _lab_case()
    op = date.fromisoformat(manifest["operation"]["date"])

    def fresh(m: dict[str, Any], e: dict[str, Any]) -> None:
        e["executives"][0]["valid_to"] = (op - timedelta(days=11)).isoformat()
        e["executives"][1]["valid_from"] = e["executives"][1]["record_date"] = (op - timedelta(days=10)).isoformat()

    def charter(m: dict[str, Any], e: dict[str, Any]) -> None:
        m.pop("charter_disposition", None)
        m.pop("charter_disposition_note", None)

    def bankrupt(m: dict[str, Any], e: dict[str, Any]) -> None:
        m["bankruptcy"] = {m["organization"]["inn"]: "bankruptcy_proceedings"}

    def stale(m: dict[str, Any], e: dict[str, Any]) -> None:
        e["extracted_at"] = (op - timedelta(days=45)).isoformat()

    toggles = (("fresh", fresh), ("charter", charter), ("bankrupt", bankrupt), ("stale", stale))
    answers: dict[str, Any] = {}
    for registry in ("active", "revoked", "silent"):
        for bits in product((0, 1), repeat=len(toggles)):
            m, e = json.loads(json.dumps(manifest)), json.loads(json.dumps(egrul))
            m["registry"] = {} if registry == "silent" else {k: registry for k in m["registry"]}
            for on, (_name, change) in zip(bits, toggles, strict=True):
                if on:
                    change(m, e)
            answers[f"{registry}-{''.join(map(str, bits))}"] = _answer(m, e, files)
    if answers["active-0000"]["verdict"] != "confirmed":
        raise SystemExit("кейс 14 без изменений должен давать «подтверждено»")
    return {"case": LAB_CASE, "toggles": [name for name, _ in toggles], "answers": answers}


def _verify(stand: dict[str, Path]) -> dict[str, Any]:
    """Удостоверение кейса 14, списки статусов до и после события захвата, ключ стенда и запись журнала."""
    demo, after = stand["demo"], stand["after"]
    attestation = json.loads((demo / "attestations" / f"{VERIFY_CASE}.json").read_text(encoding="utf-8"))
    lists = {
        moment: {
            purpose: json.loads((folder / "status" / f"{purpose}.json").read_text(encoding="utf-8"))
            for purpose in ("revocation", "suspension")
        }
        for moment, folder in (("before", demo), ("after", after))
    }
    records = journal.read_journal(demo / "journal.jsonl")
    leaves = merkle.journal_leaves(records)
    index = next(i for i, r in enumerate(records) if r.get("case_id") == VERIFY_CASE)
    proof = merkle.inclusion_proof(index, leaves)
    root = merkle.root(leaves)
    if not merkle.verify_inclusion(leaves[index], index, len(leaves), proof, root):
        raise SystemExit("доказательство включения записи журнала не сходится")
    return {
        "case": VERIFY_CASE,
        "attestation": attestation,
        "public_key": (demo / "public_key.txt").read_text(encoding="utf-8").strip(),
        "lists": lists,
        "journal": {
            "seq": index + 1,
            "size": len(leaves),
            "record": records[index],
            "leaf": leaves[index].hex(),
            "proof": [h.hex() for h in proof],
            "root": root.hex(),
        },
    }


def _showcase(stand: dict[str, Path]) -> dict[str, Any]:
    """Шаги mandat showcase и записи журнала, которые оставил каждый шаг."""
    data = json.loads((stand["showcase"] / "showcase.json").read_text(encoding="utf-8"))
    want = "ПОДТВЕРЖДЕНО → ВЫПУЩЕНО → ДОПУЩЕНО → ОТКАЗ → ОТКАЗ → ПРИЗНАКИ ЗАХВАТА → ОТКАЗ"
    got = " → ".join(step["outcome"] for step in data["steps"])
    if got != want or not data["journal"]["intact"] or not data["refusal_inclusion_proof_verified"]:
        raise SystemExit(f"mandat showcase дал «{got}», а страница рассчитана на «{want}»")
    records = journal.read_journal(stand["showcase"] / "journal.jsonl")
    # Проверка кейса пишет verify, выпуск удостоверения журнал не трогает, каждый запрос ДБО — authorize_operation,
    # событие захвата — status_change на каждое приостановленное удостоверение.
    action = {"ПОДТВЕРЖДЕНО": "verify", "ДОПУЩЕНО": "authorize_operation", "ОТКАЗ": "authorize_operation"}
    queue = list(records)
    for step in data["steps"]:
        mine: list[dict[str, Any]] = []
        if step["outcome"] == "ПРИЗНАКИ ЗАХВАТА":
            while queue and queue[0]["action"] == "status_change":
                mine.append(queue.pop(0))
        elif step["outcome"] in action:
            if not queue or queue[0]["action"] != action[step["outcome"]]:
                raise SystemExit(f"журнал mandat showcase не совпал с шагом «{step['title']}»")
            mine.append(queue.pop(0))
        step["records"] = [
            {"seq": r["seq"], "action": r["action"], "role": r.get("role"), "details": r.get("details") or {}}
            for r in mine
        ]
    if queue or len(records) != data["journal"]["records"]:
        raise SystemExit("в журнале mandat showcase остались записи без шага")
    return data


def _months(value: float) -> str:
    """Срок окупаемости, как в колоде и пакете аналитики: до года — с десятыми («7,5 месяца»)."""
    rounded = round(value) if value >= 12 else round(value, 1)
    if float(rounded).is_integer():
        n = int(rounded)
        return f"{n} {_plural(n, 'месяц', 'месяца', 'месяцев')}"
    return f"{_num(rounded, 1)} месяца"


def _model() -> dict[str, Any]:
    return json.loads((ROOT / "submission" / "analytics" / "out" / "model_values.json").read_text(encoding="utf-8"))


# Входы модели банка, которые калькулятор читает из пакета аналитики (лист «Банк», три сценария).
ECON_INPUTS = (
    "clients",
    "event_share",
    "minutes",
    "hours_fte",
    "incidents_q",
    "loss_q",
    "bank_share",
    "authority_share",
    "salary_ops",
    "bank_contrib",
    "overhead",
    "realization",
    "bank_loss_share",
    "ramp",
    "fixed_t1",
    "price_client",
    "impl_t1",
    "vat",
    "bank_it_cost",
    "bank_integration_py",
    "bank_infra",
    "bank_security",
    "bank_support_py",
)
# Выходы, по которым калькулятор при загрузке сверяет себя с моделью: расхождение — ошибка в консоли.
ECON_OUTPUTS = (
    "events",
    "fte",
    "cost_fte",
    "capacity",
    "cash_saving",
    "prevented",
    "bank_loss",
    "effect_cash",
    "sub_bank",
    "one_off",
    "annual_cost",
    "y1_cash",
    "y2_cash",
    "roi_cash",
    "payback_cash",
)


def _economics(model: dict[str, Any]) -> dict[str, Any]:
    bank = model["bank"]
    unit = effect_model.unit_economics()
    return {
        "scenarios": model["scenarios"],
        "inputs": {key: bank[key] for key in ECON_INPUTS},
        "outputs": {key: bank[key] for key in ECON_OUTPUTS},
        "unit": [
            {
                "manual": float(u["manual_check_rub"]),
                "mandat": float(u["mandat_cost_per_check_rub"]),
            }
            for u in unit
        ],
        "as_of": model["as_of"],
        "version": model["version"],
    }


def economics() -> dict[str, str]:
    """Ценность для банка в базовом сценарии: те же значения, что в колоде, анкете и пакете аналитики.

    Юнит-экономика — ``scripts/effect_model.py --unit`` (C-21), окупаемость, эффект и ставки — модель пакета
    аналитики, операции без согласия у юрлиц — обзоры Банка России в ``effect_scenarios.json`` (M-07, M-15).
    """
    unit = effect_model.unit_economics()[1]
    bank = _model()["bank"]
    effect = load_json("effect_scenarios.json")
    fte = int(bank["fte_round"][1])
    return {
        "unit_manual": _num(round(float(unit["manual_check_rub"]) / 10) * 10),
        "unit_mandat": _num(float(unit["mandat_cost_per_check_rub"])),
        "unit_ratio": _num(float(unit["manual_to_mandat"]), 1),
        "payback": _months(float(bank["payback_cash"][1])),
        "prevented": _num(float(bank["prevented_round"][1])),
        "fte": str(fte),
        "fte_word": _plural(fte, "ставка", "ставки", "ставок"),
        # База эффекта — среднее за квартал I–III кварталов 2026 года, итог за девять месяцев — трижды среднее.
        "incidents_9m": _num(3 * float(effect["incidentsPerQuarter"])),
        "loss_9m_bln": _num(3 * float(effect["lossPerQuarterMln"]) / 1000, 1),
    }


def _scale(model: dict[str, Any]) -> dict[str, str]:
    """Масштаб в базовом сценарии модели: банки с договором, годовая подписка, команда и потребность в деньгах."""
    base = model["calc"][1]
    series, const = base["series"], base["const"]
    years = model["years"]
    return {
        "scale_banks_first": str(series["banks"][0]),
        "scale_banks_last": str(int(const["banks_2031"])),
        "scale_year_first": str(years[0]),
        "scale_year_last": str(years[-1]),
        "scale_arr_last": _num(round(float(const["arr_2031"]))),
        "scale_team_first": str(series["hc"][0]),
        "scale_team_last": str(int(const["hc_2031"])),
        "scale_funding": _num(round(float(const["funding"]))),
        "scale_ebitda_year": str(const["year_ebitda"]),
    }


def _econ_rows(model: dict[str, Any]) -> str:
    """Таблица трёх сценариев: она видна и без скриптов, и рядом с калькулятором как его табличный двойник."""
    bank = model["bank"]
    rows = (
        ("Ручная проверка сегодня, ставок в год", [_num(v) for v in bank["fte_round"]]),
        ("Предотвращённый ущерб, млн ₽ в год", [_num(v) for v in bank["prevented_round"]]),
        ("Разовые затраты банка, млн ₽", [_num(v, 1) for v in bank["one_off"]]),
        ("Ежегодные затраты банка, млн ₽", [_num(v, 1) for v in bank["annual_cost"]]),
        ("Окупаемость разовых затрат", [_months(float(v)) for v in bank["payback_cash"]]),
        ("Отдача за три года на рубль затрат", [f"{_num(v, 1)}×" for v in bank["roi_cash"]]),
    )
    lines = []
    for name, vals in rows:
        cells = "".join(f'<td class="n">{_esc(v)}</td>' for v in vals)
        lines.append(f'<tr><th scope="row">{_esc(name)}</th>{cells}</tr>')
    return "\n".join(lines)


def _law() -> list[dict[str, Any]]:
    return [
        {
            "title": norm.title,
            "url": norm.url,
            "from": norm.in_force_from.isoformat() if norm.in_force_from else None,
            "until": norm.in_force_until.isoformat() if norm.in_force_until else None,
            "rules": list(norm.rules),
        }
        for norm in default_pack().norms
    ]


def _law_rows() -> str:
    rows = []
    for norm in default_pack().norms:
        rules = ", ".join(f'<span class="rule">{html.escape(rule)}</span>' for rule in norm.rules)
        rows.append(
            f'<tr data-rules="{_esc(" ".join(norm.rules))}"><td><a href="{html.escape(norm.url)}">'
            f"{html.escape(norm.title)}</a></td>"
            f"<td>{_day(norm.in_force_from)}</td><td>{_day(norm.in_force_until)}</td><td>{rules}</td></tr>"
        )
    return "\n".join(rows)


# ---------- Доказательства: таблицы README — один источник для сайта и пакета материалов ----------

LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
CODE = re.compile(r"`([^`]+)`")


def _href(target: str, base: Path) -> str:
    """Ссылка из Markdown репозитория — на файл в GitHub; внешние адреса как есть."""
    if target.startswith(("http://", "https://", "mailto:")):
        return target
    path, _, anchor = target.partition("#")
    if not path:
        return f"{REPO}/blob/main/{base.as_posix()}" + (f"#{anchor}" if anchor else "")
    resolved = (ROOT / base.parent / path).resolve().relative_to(ROOT).as_posix()
    kind = "tree" if (ROOT / resolved).is_dir() else "blob"
    return f"{REPO}/{kind}/main/{resolved}" + (f"#{anchor}" if anchor else "")


def _inline(text: str, base: Path) -> str:
    """Строчная разметка Markdown → HTML: ссылки и код; остальной текст экранируется."""
    out, last = [], 0
    for m in LINK.finditer(text):
        out.append(_code(text[last : m.start()]))
        out.append(f'<a href="{_esc(_href(m.group(2), base))}">{_code(m.group(1))}</a>')
        last = m.end()
    out.append(_code(text[last:]))
    return "".join(out)


def _code(text: str) -> str:
    parts, last = [], 0
    for m in CODE.finditer(text):
        parts.append(html.escape(text[last : m.start()]))
        parts.append(f"<code>{html.escape(m.group(1))}</code>")
        last = m.end()
    parts.append(html.escape(text[last:]))
    return "".join(parts)


EV_MARK = re.compile(r"<!--/?ev(?::.*?)?-->")


def _table(markdown: str, heading: str) -> list[list[str]]:
    """Строки первой таблицы после заголовка; ячейки без внешних пробелов, шапка и разделитель отброшены."""
    # Метки чисел из evidence.json (scripts/sync_evidence_marks.py) — HTML-комментарии: в ячейку идёт только число.
    lines = EV_MARK.sub("", markdown).splitlines()
    try:
        start = lines.index(heading)
    except ValueError as exc:
        raise SystemExit(f"нет раздела «{heading}»") from exc
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split(" | ")])
        elif rows:
            break
    if len(rows) < 3:
        raise SystemExit(f"в разделе «{heading}» нет таблицы")
    return rows[2:]


def _criteria() -> dict[str, Any]:
    plan = ROOT / "submission" / "README.md"
    text = plan.read_text(encoding="utf-8")
    base = plan.relative_to(ROOT)

    proof = [
        {"name": name, "answer": _inline(answer, base), "lack": _inline(lack, base) if lack.strip("— ") else ""}
        for name, answer, lack in _table(text, "## Доказательства перед пилотом")
    ]
    readme = ROOT / "README.md"
    conditions = [
        {"name": _inline(cond, readme.relative_to(ROOT)), "answer": _inline(how, readme.relative_to(ROOT))}
        for cond, how in _table(readme.read_text(encoding="utf-8"), "## Что нужно банку")
    ]
    upcoming = [
        {"name": _inline(want, base), "ready": _inline(ready, base), "next": _inline(nxt, base)}
        for want, ready, nxt in _table(text, "## Следующий этап: пилот")
    ]
    return {"proof": proof, "next": upcoming, "conditions": conditions}


def _criteria_html(criteria: dict[str, Any]) -> dict[str, str]:
    def proof(rows: list[dict[str, Any]]) -> str:
        items = []
        for row in rows:
            lack = f'<p class="lack"><b>Что решает пилот:</b> {row["lack"]}</p>' if row["lack"] else ""
            head = f"<b>{_esc(row['name'])}</b>"
            items.append(f'<li><div class="head">{head}</div><p class="where">{row["answer"]}</p>{lack}</li>')
        return "\n".join(items)

    upcoming = "\n".join(
        f'<li><div class="head"><b>{row["name"]}</b></div><p class="where"><b>Готово:</b> {row["ready"]}</p>'
        f'<p class="lack"><b>Следующий шаг:</b> {row["next"]}</p></li>'
        for row in criteria["next"]
    )
    conditions = "\n".join(
        f'<li><div class="head"><b>{row["name"]}</b></div><p class="where">{row["answer"]}</p></li>'
        for row in criteria["conditions"]
    )
    return {
        "crit_proof": proof(criteria["proof"]),
        "crit_next": upcoming,
        "crit_conditions": conditions,
    }


# ---------- Слайды ----------


def _slides(sub: str = "") -> dict[str, Any]:
    """Слайды колоды из slides.json, который пишет submission/deck/export_slides.py. sub — папка другой колоды
    внутри site/slides (tochka — колода для программы Точки); адреса картинок считаются от site/slides."""
    folder = SITE / "slides" / sub if sub else SITE / "slides"
    where = f"site/slides/{sub}/" if sub else "site/slides/"
    path = folder / "slides.json"
    if not path.exists():
        raise SystemExit(f"нет {where}slides.json: соберите колоду и выполните submission/deck/export_slides.py")
    slides = json.loads(path.read_text(encoding="utf-8"))
    prefix = f"{sub}/" if sub else ""
    for slide in slides["slides"]:
        for key in ("image", "thumb"):
            if not (folder / slide[key]).is_file():
                raise SystemExit(f"нет картинки слайда {where}{slide[key]}: выполните submission/deck/export_slides.py")
        # Слайды при пересборке колоды меняются под теми же именами: версия в адресе, как у стилей и скриптов.
        slide["src"] = f"{prefix}{slide['image']}?v={_version(folder / slide['image'])}"
        slide["thumb_src"] = f"{prefix}{slide['thumb']}?v={_version(folder / slide['thumb'])}"
    return slides


def _slide_items(slides: dict[str, Any]) -> str:
    return "\n".join(
        f'<li id="slide-{s["n"]}"><figure><a href="slides/{_esc(s["src"])}"><img src="slides/{_esc(s["thumb_src"])}" '
        f'srcset="slides/{_esc(s["thumb_src"])} 400w, slides/{_esc(s["src"])} 1600w" '
        f'sizes="(max-width: 600px) calc(100vw - 32px), 360px" '
        f'alt="Слайд {s["n"]}: {_esc(s["title"])}" width="{s["width"]}" height="{s["height"]}" loading="lazy" '
        f'decoding="async"></a><figcaption>{s["n"]}. {_esc(s["title"])}</figcaption></figure></li>'
        for s in slides["slides"]
    )


# ---------- Шапка, подвал, сборка ----------

THEME_ICON = (
    '<svg class="sun" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.2" fill="none" '
    'stroke="currentColor" stroke-width="1.8"/><path d="M12 2.5v2.2M12 19.3v2.2M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6'
    'M2.5 12h2.2M19.3 12h2.2M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round"/></svg><svg class="moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.6A8.2 '
    '8.2 0 0 1 9.4 4a8.2 8.2 0 1 0 10.6 10.6z" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linejoin="round"/></svg>'
)


def _logo() -> str:
    """Логотип из README (docs/assets/logo.svg) прямо в разметке: цвета задаёт CSS, в тёмной теме он светлый."""
    svg = (ROOT / "docs" / "assets" / "logo.svg").read_text(encoding="utf-8")
    view = re.search(r'viewBox="([^"]+)"', svg)
    paths = re.findall(r'<path[^>]*?\sd="([^"]+)"', svg)
    if view is None or len(paths) != 4:
        raise SystemExit(
            "docs/assets/logo.svg: ожидались viewBox и четыре контура (грани, нижняя грань, диагональ, надпись)"
        )
    navy, deep, blue, word = paths
    return (
        f'<svg class="logo" viewBox="{view.group(1)}" width="130" height="26" role="img" aria-label="Мандат">'
        f'<path class="lg-n" d="{navy}"/><path class="lg-d" d="{deep}"/><path class="lg-b" d="{blue}"/>'
        f'<path class="lg-w" fill-rule="evenodd" d="{word}"/></svg>'
    )


def _header(active: str, menu: bool = True) -> str:
    """Шапка: знак, меню сайта и смена темы. Страница по прямой ссылке (menu=False) живёт сама по себе:
    знак ведёт на сайт, а меню чужих ей страниц нет."""
    current = ' aria-current="page"'
    links = "\n      ".join(
        f'<a href="{name}.html"{current if name == active else ""}>{title}</a>' for name, title in PAGES[1:]
    )
    home = current if active == "index" else ""
    nav = f'\n    <nav class="nav" aria-label="Страницы сайта">\n      {links}\n    </nav>' if menu else ""
    return f"""<a class="skip-link" href="#main">К содержанию</a>
<header class="top" id="top">
  <div class="wrap bar">
    <a class="brand" href="index.html"{home}>{_logo()}</a>{nav}
    <button class="theme" type="button" aria-label="Сменить тему">{THEME_ICON}</button>
  </div>
</header>"""


TEXT_NODE = re.compile(r"(<script\b.*?</script|<code>.*?</code)|>([^<]+)(?=<)", re.S | re.I)


def _typo(page: str) -> str:
    """Русская типографика в тексте страницы, как в колоде: «315‑ФЗ» не рвётся на дефисе,
    «№ 856» — на пробеле, тире не начинает строку, предлог и союз из одной-двух букв не висят в конце строки,
    число не отрывается от единицы. Скрипты, данные, код и атрибуты не трогаются."""
    nb = "\u00a0"

    def text(m: re.Match[str]) -> str:
        if m.group(1):
            return m.group(1)
        t = re.sub(r"(\d)-(ФЗ|П|У|И)\b", "\\1\u2011\\2", m.group(2))
        t = re.sub(r"№ (?=\d)", "№\u00a0", t)
        t = re.sub(r" +—", nb + "—", t)
        t = re.sub(r"(?<![\w&;-])([А-ЯЁа-яё]{1,2}) +(?=[\w«„(№])", "\\1" + nb, t)
        # Число держится за единицу («5 рабочих», «95 %»), но не за предлог: «№ 857 о классификаторе» иначе
        # склеится в цепочку шире узкого экрана.
        t = re.sub(r"(?<![\d.,])(\d+(?:,\d+)?) +(?=[а-яё]{3}|[₽%])", "\\1" + nb, t)
        t = re.sub(r"(?<=[≈≤≥×]) +(?=\d)", nb, t)
        return f">{t}"

    return TEXT_NODE.sub(text, page)


def _commit() -> tuple[str, str]:
    """Коммит сборки: в CI — GITHUB_SHA и номер прогона, локально — HEAD из git."""
    sha = os.environ.get("GITHUB_SHA", "")
    if not sha:
        try:
            sha = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            sha = ""
    return sha, os.environ.get("GITHUB_RUN_ID", "")


def _footer(as_of: str, engine: str, direct: bool = False) -> str:
    """Подвал: карта сайта, оговорка о демо и строка сборки. У страницы по прямой ссылке (direct) карты сайта нет,
    а оговорка своя: на слайдах настоящие люди и компании, вымышлены только демо-кейсы."""
    sha, run = _commit()
    built = (
        f'из коммита <a href="{REPO}/commit/{_esc(sha)}"><code>{_esc(sha[:7])}</code></a>'
        if sha
        else "из рабочей копии"
    )
    ci = f', <a href="{REPO}/actions/runs/{_esc(run)}">прогон CI</a>' if run else ""
    note = (
        "Это демо «Мандата», а не юридическое заключение. Все правила — черновики, пока юрист банка не утвердит "
        "их подписью. Организации, люди и документы на страницах и в отчётах вымышлены."
    )
    links = f'<a href="{REPO}">Код на GitHub</a> · <a href="#top">Наверх</a>'
    site_map = f"\n    {_site_map()}"
    if direct:
        note = "Компании и люди в демо-кейсах вымышлены."
        links = f'<a href="index.html">Сайт «Мандата»</a> · {links}'
        site_map = ""
    return f"""<footer class="foot">
  <div class="wrap">{site_map}
    <p>{note}</p>
    <div class="row"><span>Сборка {as_of} {built}{ci}, {engine}</span><span class="foot-links">{links}</span></div>
  </div>
</footer>"""


# Навигация. Страницы идут в порядке истории (PAGES): внизу каждой, кроме главной, «Назад» и «Дальше» с полосой
# хода, у длинных в начале — оглавление разделов, в подвале — карта сайта. Маршруты по ролям ведут по тем же
# страницам в своём порядке, и у каждого шага написано, что на этой странице смотреть. js/nav.js показывает ход
# маршрута и ставит его следующий шаг в «Дальше»; без скриптов работают обычные ссылки в порядке сайта.
PAGE_NOTES = {
    "index": ("Вопрос, ответ на дату и весь «Мандат» на одной странице", None),
    "cases": ("Демо-кейсы: на чём держится каждый ответ", "cases"),
    "showcase": ("Признаки захвата останавливают платёж до списания денег", "showcase"),
    "verify": ("Подпись, статус и запись журнала проверяет ваш браузер", "verify"),
    "economics": ("Сколько стоит проверка и когда окупается «Мандат»", "economics"),
    "pilot": ("Шесть недель в тени, ворота до второго банка и роли сторон", "pilot"),
    "law": ("Какие акты действуют на дату и какие правила на них опираются", "law"),
    "criteria": ("Что показываем перед пилотом и где это проверить", "criteria"),
    "pitch": ("Презентация и текст выступления под каждым слайдом", "search"),
}
# Маршруты: шаг — страница (или раздел главной) и что на ней смотреть именно этой роли; в конце — документы глубже.
ROUTES: tuple[dict[str, Any], ...] = (
    {
        "id": "experts",
        "title": "Эксперты и инвесторы",
        "short": "Эксперты",
        "time": "10 минут",
        "lead": "По шести вопросам перед пилотом: ответ с доказательством, захват, проверка, деньги и где что лежит.",
        "steps": (
            ("cases", "Поменяйте факты кейса 14: ответ даёт ядро, у каждого вывода — норма"),
            ("showcase", "Семь шагов: допуск платежа, отказ повтору, остановка после признаков захвата"),
            ("verify", "Подпись и статус удостоверения проверяет ваш браузер, без доступа к базе"),
            ("economics", "Проверка вручную и с «Мандатом»: стоимость и окупаемость на ваших допущениях"),
            ("criteria", "Шесть вопросов перед пилотом: что показываем, что даст пилот и где проверить"),
        ),
        "docs": (
            ("docs/EXPERTS.md", "Для экспертов: питч, демо и трудные вопросы"),
            ("docs/CRITERIA.md", "Доказательства по шести вопросам перед пилотом"),
        ),
    },
    {
        "id": "bank",
        "title": "Банк: бизнес и владелец процесса",
        "short": "Банк",
        "time": "7 минут",
        "lead": "Что меняется для клиента и сотрудника, сколько стоит проверка и как пройти пилот без риска.",
        "steps": (
            ("showcase", "Платёж проходит, а признаки захвата останавливают следующий — до списания денег"),
            ("economics", "Стоимость одной проверки, эффект и окупаемость — на ваших цифрах"),
            ("pilot", "Шесть недель в тени на одной операции, стоп-критерий и ворота до второго банка"),
            ("pitch", "Презентация с текстом выступления: её можно показать руководству"),
        ),
        "docs": (
            ("docs/ECONOMICS.md", "Экономика: где деньги банка"),
            ("docs/PILOT.md", "План пилота"),
            ("docs/BANK_PRACTICE.md", "Мировая практика и боль банка"),
        ),
    },
    {
        "id": "law",
        "title": "Юрист и правовед",
        "short": "Юрист",
        "time": "15 минут",
        "lead": "На какой норме держится каждый вывод, как правила следят за сроками актов и кто их утверждает.",
        "steps": (
            ("cases", "Каждый вывод — с нормой, полем документа и следующим шагом сотрудника"),
            ("law", "Какие акты действуют на выбранную дату и какие правила на них опираются"),
            ("pilot", "Правило «утверждено» только подписью юриста; кто за что отвечает в пилоте"),
        ),
        "docs": (
            ("docs/legal/README.md", "Карточка нормы на каждое правило"),
            ("docs/LEGAL_REVIEW.md", "Вопросы юристу банка"),
            ("docs/REGULATORY.md", "Нормативная база и сроки"),
        ),
    },
    {
        "id": "it",
        "title": "ИТ: архитектор и разработчик",
        "short": "ИТ",
        "time": "15 минут",
        "lead": "Как ДБО спрашивает допуск, что внутри удостоверения и как поставить «Мандат» в контур банка.",
        "steps": (
            ("showcase", "ДБО спрашивает допуск перед каждым платежом: шаги сценария и ответы"),
            ("verify", "W3C VC 2.0, Ed25519 и списки статусов: проверка своими средствами"),
            ("cases", "Ядро на демо-кейсах: проверки, вердикт и отчёт сотрудника"),
            ("pilot", "Docker и пилотный compose, общий Redis, готовность /readyz"),
        ),
        "docs": (
            ("docs/ARCHITECTURE.md", "Архитектура"),
            ("docs/RUN.md", "Запуск, команды и API"),
        ),
    },
    {
        "id": "sec",
        "title": "ИБ и безопасность",
        "short": "ИБ",
        "time": "10 минут",
        "lead": "Что уходит в модель, где ключи, чем подписан ответ и что пишется в журнал.",
        "steps": (
            ("index#data", "Данные в контуре банка: псевдонимизация, хранилище и журнал"),
            ("verify", "Подпись, статус и целостность журнала проверяются независимо от «Мандата»"),
            ("pilot", "Установка в контур банка и роли сторон в пилоте"),
        ),
        "docs": (
            ("docs/THREAT_MODEL.md", "Модель угроз"),
            ("docs/TRUST_BOUNDARIES.md", "Потоки данных и доверенные границы"),
            ("SECURITY.md", "Безопасность и уязвимости"),
        ),
    },
)
# Значки ролей — контуры в стиле значков схемы на главной: медаль, банк, весы, код, щит.
ROLE_ICON = {
    "experts": '<circle cx="12" cy="8" r="6"/><path d="M15.48 12.89 17 22l-5-3-5 3 1.52-9.11"/>',
    "bank": '<path d="M3 22h18M6 18v-7M10 18v-7M14 18v-7M18 18v-7"/><path d="M12 2l8 5H4z"/>',
    "law": (
        '<path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/>'
        '<path d="m2 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/>'
        '<path d="M7 21h10M12 3v18M3 7h2c2 0 5-1 7-2 2 1 5 2 7 2h2"/>'
    ),
    "it": '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
    "sec": (
        '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 '
        '6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>'
    ),
}
ARROW_LEFT = '<svg class="ar" viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5M12 19l-7-7 7-7"/></svg>'
ARROW_RIGHT = '<svg class="ar" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M12 5l7 7-7 7"/></svg>'
TOC_ITEM = re.compile(r'<(?:h2|section)\b[^>]*\bid="([\w-]+)"[^>]*\bdata-toc="([^"]+)"')


def _step_url(step: str, route: str | None = None, prefix: str = "") -> str:
    page, _, anchor = step.partition("#")
    query = f"?route={route}" if route else ""
    return f"{prefix}{page}.html{query}" + (f"#{anchor}" if anchor else "")


def _page_icon(name: str, prefix: str = "", cls: str = "pager-art") -> str:
    icon = PAGE_NOTES[name][1]
    if icon is None:
        return ""
    return (
        f'<img class="{cls}" src="{prefix}img/icon-{icon}-160.webp" width="160" height="160" alt="" '
        'loading="lazy" decoding="async">'
    )


def _role_icon(route_id: str) -> str:
    return f'<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">{ROLE_ICON[route_id]}</svg>'


def _steps_word(n: int) -> str:
    return f"{n} {_plural(n, 'шаг', 'шага', 'шагов')}"


def _pager(name: str) -> str:
    """«Назад» и «Дальше» по порядку сайта и полоса хода: где эта страница среди девяти. С последней — в начало."""
    names = [n for n, _ in PAGES]
    titles = dict(PAGES)
    i = names.index(name)
    prev, nxt = names[i - 1], names[(i + 1) % len(names)]
    track = []
    for k, n in enumerate(names):
        state = ' class="done"' if k < i else ' class="now"' if k == i else ""
        current = ' aria-current="step"' if k == i else ""
        track.append(
            f'<li{state}><a href="{n}.html"{current} title="{_esc(titles[n])}">'
            f'<span class="sr-only">{k + 1}. {_esc(titles[n])}</span></a></li>'
        )
    ahead = "В начало" if nxt == "index" else "Дальше"
    back_card = (
        f'<a class="pager-card prev" href="{prev}.html" rel="prev"><span class="pager-dir">{ARROW_LEFT}Назад</span>'
        f'<b>{_esc(titles[prev])}</b><span class="pager-sub">{_esc(PAGE_NOTES[prev][0])}</span></a>'
    )
    next_card = (
        f'<a class="pager-card next" href="{nxt}.html" rel="next">{_page_icon(nxt)}'
        f'<span class="pager-dir">{ahead}{ARROW_RIGHT}</span><b>{_esc(titles[nxt])}</b>'
        f'<span class="pager-sub">{_esc(PAGE_NOTES[nxt][0])}</span></a>'
    )
    more = '<a href="index.html#routes">Маршруты по ролям</a><a href="index.html#try">Все страницы</a>'
    return f"""<section class="sec pager-sec" id="pager">
  <div class="wrap">
    <nav class="pager" aria-label="Порядок страниц" data-page="{name}">
      <div class="pager-head">
        <p class="pager-pos">Страница {i + 1} из {len(names)}</p>
        <ol class="pager-track">{"".join(track)}</ol>
      </div>
      <div class="pager-cards">
        {back_card}
        {next_card}
      </div>
      <p class="pager-all">{more}</p>
    </nav>
  </div>
</section>
"""


def _audience(name: str) -> str:
    """Кому страница полезна: роли, в маршрут которых она входит. Ссылка начинает маршрут роли с этой страницы."""
    roles = [r for r in ROUTES if any(step.partition("#")[0] == name for step, _ in r["steps"])]
    if not roles:
        return ""
    links = "".join(
        f'<a href="{_step_url(name, r["id"])}" data-route="{r["id"]}" '
        f'aria-label="Маршрут «{_esc(r["title"])}» с этой страницы">{_role_icon(r["id"])}{_esc(r["short"])}</a>'
        for r in roles
    )
    return f'<p class="audience"><span class="audience-h">Кому полезно</span>{links}</p>'


def _toc(page: str) -> str:
    """Оглавление длинной страницы: разделы с id и коротким именем в data-toc, в порядке страницы."""
    items = TOC_ITEM.findall(page)
    if len(items) < 3:
        return ""
    links = "".join(f'<a href="#{anchor}">{_esc(label)}</a>' for anchor, label in items)
    return f'<nav class="toc" aria-label="Разделы страницы"><span class="toc-h">На странице</span>{links}</nav>'


def _route_cards() -> str:
    """Маршруты на главной: роль, сколько шагов и минут, шаги с тем, что смотреть, и документы глубже."""
    cards = []
    for r in ROUTES:
        steps = "".join(
            f'<li><a href="{_step_url(step, r["id"])}"><b>{_esc(dict(PAGES)[step.partition("#")[0]])}'
            f"{' · данные' if step == 'index#data' else ''}</b><span>{_esc(text)}</span></a></li>"
            for step, text in r["steps"]
        )
        docs = " · ".join(f'<a href="{REPO}/blob/main/{path}">{_esc(text)}</a>' for path, text in r["docs"])
        featured = " featured" if r["id"] == "experts" else ""
        meta = f"{_steps_word(len(r['steps']))} · {r['time']}"
        head = f'<div><h3>{_esc(r["title"])}</h3><p class="route-meta">{meta}</p></div>'
        cards.append(
            f"""<article class="route{featured} reveal" id="route-{r["id"]}">
        <div class="route-head">{_role_icon(r["id"])}{head}</div>
        <p class="route-lead">{_esc(r["lead"])}</p>
        <ol class="route-steps">{steps}</ol>
        <p class="route-docs"><span>Глубже:</span> {docs}</p>
        <a class="btn primary route-go" href="{_step_url(r["steps"][0][0], r["id"])}">Начать маршрут{ARROW_RIGHT}</a>
      </article>"""
        )
    return "\n      ".join(cards)


def _route_pills() -> str:
    """Строка в первом экране главной: маршрут для своей роли в одно касание."""
    pills = "".join(
        f'<a href="{_step_url(r["steps"][0][0], r["id"])}" data-route="{r["id"]}">'
        f"{_role_icon(r['id'])}{_esc(r['short'])}</a>"
        for r in ROUTES
    )
    return (
        f'<p class="roles"><span class="roles-h">Маршрут для</span>{pills}'
        '<a class="roles-more" href="#routes">Что в маршрутах</a></p>'
    )


def _site_map(prefix: str = "") -> str:
    """Карта сайта в подвале: страницы, маршруты, материалы и документы."""
    pages = "".join(f'<li><a href="{prefix}{n}.html">{_esc(t)}</a></li>' for n, t in PAGES)
    routes = "".join(
        f'<li><a href="{_step_url(r["steps"][0][0], r["id"], prefix)}">{_esc(r["title"])}</a></li>' for r in ROUTES
    )
    materials = (
        f'<li><a href="{prefix}materials/Mandat.pdf">Презентация, PDF</a></li>'
        f'<li><a href="{prefix}materials/Mandat_demo.mp4">Видео-демо</a></li>'
        f'<li><a href="{prefix}materials/Mandat_analytics_all.pdf">Пакет аналитики</a></li>'
        f'<li><a href="{prefix}materials/Mandat_financial_model.xlsx">Финансовая модель</a></li>'
    )
    docs = (
        f'<li><a href="{REPO}#readme">README и запуск</a></li>'
        f'<li><a href="{REPO}/blob/main/docs/CRITERIA.md">Доказательства перед пилотом</a></li>'
        f'<li><a href="{REPO}/blob/main/LIMITS.md">Границы MVP</a></li>'
        f'<li><a href="{REPO}/blob/main/SECURITY.md">Безопасность</a></li>'
    )
    return f"""<nav class="foot-map" aria-label="Карта сайта">
      <div><p class="foot-h">Страницы</p><ul>{pages}</ul></div>
      <div><p class="foot-h">Маршруты</p><ul>{routes}</ul></div>
      <div><p class="foot-h">Материалы</p><ul>{materials}</ul></div>
      <div><p class="foot-h">Документы</p><ul>{docs}</ul></div>
    </nav>"""


def _lost_map() -> str:
    """Страница 404 отдаётся по любому адресу, поэтому её ссылки — от корня сайта /Mandat/."""
    cards = "".join(
        f'<li><a href="/Mandat/{n}.html">{_page_icon(n, "/Mandat/", "tour-art") if PAGE_NOTES[n][1] else ""}'
        f"<b>{_esc(t)}</b><span>{_esc(PAGE_NOTES[n][0])}</span></a></li>"
        for n, t in PAGES
    )
    return f'<ul class="tour lost">{cards}</ul>'


def _icon_src(icon: str | None) -> str | None:
    """Адрес значка для js/nav.js — с версией файла, как у картинок в разметке."""
    if icon is None:
        return None
    name = f"icon-{icon}-160.webp"
    return f"img/{name}?v={_version(SITE / 'img' / name)}"


def _routes_data() -> dict[str, Any]:
    """Маршруты и страницы для js/nav.js: те же тексты, что в разметке, без повторного набора."""
    return {
        "pages": {
            n: {
                "title": t,
                "note": PAGE_NOTES[n][0],
                "icon_src": _icon_src(PAGE_NOTES[n][1]),
            }
            for n, t in PAGES
        },
        "routes": [
            {
                "id": r["id"],
                "title": r["title"],
                "short": r["short"],
                "steps": [
                    {"page": step.partition("#")[0], "href": _step_url(step, r["id"]), "text": text}
                    for step, text in r["steps"]
                ],
                "docs": [{"href": f"{REPO}/blob/main/{path}", "text": text} for path, text in r["docs"]],
            }
            for r in ROUTES
        ],
    }


def _stages(today: date) -> str:
    """Этапы проекта и где он на дату сборки (docs/ROADMAP.md, раздел «Этапы»)."""
    stages = (
        ("MVP", "10.2026", date(2026, 10, 31), "проверка на дату"),
        ("Допуск для ДБО", "11.2026", date(2026, 11, 30), "релиз 0.5.0"),
        ("Подготовка пилота", "12.2026–02.2027", date(2027, 2, 28), "протокол и данные"),
        ("Теневой пилот", "03–04.2027", date(2027, 4, 30), "шесть недель"),
        ("Эксплуатация", "с 11.2027", date(2028, 6, 30), "первая операция"),
    )
    items, current_set = [], False
    for name, when, end, word in stages:
        css = "done" if today > end else ("now" if not current_set else "")
        if css == "now":
            current_set = True
        state = "пройден" if css == "done" else ("идёт сейчас" if css == "now" else "впереди")
        items.append(
            f'<li class="{css}"><b>{name}</b><span>{when}</span><small>{state}: {word}</small></li>'
            if css
            else f"<li><b>{name}</b><span>{when}</span><small>{state}: {word}</small></li>"
        )
    return "\n".join(items)


def _readiness(evidence: dict) -> dict[str, str]:
    """Матрица готовности к пилоту (docs/PILOT_CHECKLIST.md): сколько пунктов проверено тестами и сколько за банком."""
    checks = list((evidence.get("pilot_readiness") or {}).get("checks", {}).values())
    if not checks:
        return {"ready_ok": "—", "ready_all": "—", "ready_bank": "—", "ready_bank_word": "пунктов"}
    ok = sum(1 for c in checks if c["status"] == "проверено" and c["tests"] > 0 and c["failed"] == 0)
    bank = sum(1 for c in checks if c["tests"] == 0)
    return {
        "ready_ok": str(ok),
        "ready_all": str(len(checks)),
        "ready_bank": str(bank),
        "ready_bank_word": _plural(bank, "пункт", "пункта", "пунктов"),
    }


def _readiness_rows(evidence: dict) -> str:
    """Строки матрицы готовности для страницы пилота: пункт, владелец и статус из прогона тестов evidence.json."""
    data = json.loads((ROOT / "src" / "mandat" / "data" / "pilot_checklist.json").read_text(encoding="utf-8"))
    checks = (evidence.get("pilot_readiness") or {}).get("checks", {})
    rows = []
    for item in data["readiness"]:
        got = checks.get(item["id"], {})
        if got.get("tests"):
            ok = got.get("status") == "проверено" and not got.get("failed")
            word = _plural(got["tests"], "тест", "теста", "тестов")
            label = f"{_esc(got.get('status', '—'))} · {got['tests']} {word}"
            status = f'<span class="badge {"ok" if ok else "no"}">{label}</span>'
        else:
            status = f'<span class="badge info">за банком</span> {_esc(item["condition"])}'
        rows.append(
            f"<tr><td>{_esc(item['block'])}</td><td><b>{_esc(item['check'])}</b><br>{_esc(item['criterion'])}</td>"
            f"<td>{_esc(item['owner'])}</td><td>{status}</td></tr>"
        )
    return "\n".join(rows)


def _pct_or_dash(share: float | None, digits: int = 1) -> str:
    return "—" if share is None else _num(share * 100, digits)


def values(evidence: dict) -> dict[str, str]:
    corpus = evidence["synthetic_corpus"]
    strict = evidence.get("synthetic_corpus_strict") or {}
    confirmed = corpus["confusion"].get("confirmed->confirmed", 0)
    negatives = corpus["cases"] - confirmed
    # Пока build_evidence прогоняет тесты, в evidence.json ещё нет их итога («tests»: null): страница
    # собирается с прочерком, а не падает.
    run = evidence.get("tests") or {}
    tests = run.get("passed")
    rules = evidence["rule_pack"]["rules"]
    as_of = evidence["generated_at"][:10]
    return {
        "rules": str(rules),
        "rules_word": _plural(rules, "правило", "правила", "правил"),
        "tests": _num(tests) if tests is not None else "—",
        "tests_word": _plural(tests, "автотест", "автотеста", "автотестов") if tests is not None else "автотестов",
        "coverage": _num(run["coverage_percent"], 1) if "coverage_percent" in run else "—",
        "cases": _num(corpus["cases"]),
        "cases_word": _plural(corpus["cases"], "проверочный кейс", "проверочных кейса", "проверочных кейсов"),
        "defect_types": str(corpus["defect_types"]),
        "defect_word": _plural(corpus["defect_types"], "вида", "видов", "видов"),
        "negatives": _num(negatives),
        "false_confirmed": str(corpus["false_confirmed"]),
        "upper95": _num(corpus["false_confirmed_rate_upper95"] * 100, 1),
        "upper95_types": _num(corpus["false_confirmed_rate_upper95_by_defect_type"] * 100, 1),
        "negative_types": str(corpus["negative_defect_types"]),
        "refute_recall": _num(corpus["refute_recall"] * 100, 0),
        # Строгий профиль: до подписи правил и подключения источников каждый кейс идёт человеку. Старый
        # evidence.json без этих полей даёт прочерк, а не падение сборки.
        "strict_agreement": _pct_or_dash(strict.get("agreement")),
        "strict_refute_recall": _pct_or_dash(strict.get("refute_recall"), 0),
        "strict_coverage": _pct_or_dash(strict.get("coverage"), 0),
        "auto_share": _num(corpus["coverage"] * 100, 1),
        "chains": _num(evidence["subdelegation_property"]["chains"]),
        "chains_word": _plural(evidence["subdelegation_property"]["chains"], "цепочка", "цепочки", "цепочек"),
        "median_ms": _num(evidence["latency"]["median_ms"], 1),
        "p95_ms": _num(evidence["latency"]["p95_ms"], 1),
        "demo_count": str(len(evidence["demo_cases"]["results"])),
        "engine": html.escape(evidence["engine"]),
        "pack_version": html.escape(evidence["rule_pack"]["version"]),
        "as_of": as_of,
        "as_of_ru": _ru(as_of),
        "repo": REPO,
        "site_url": SITE_URL,
        "csp": CSP,
        "stages": _stages(date.fromisoformat(as_of)),
        "law_rows": _law_rows(),
        **economics(),
        **_readiness(evidence),
        "ready_rows": _readiness_rows(evidence),
    }


def _case_rows(cases: list[dict[str, Any]]) -> str:
    """Список кейсов без скриптов: ссылки на полные карточки сотрудника."""
    rows = []
    for c in cases:
        inner = (
            f'<span class="id">{_esc(c["id"])}</span><b>{_esc(c["title"])}</b>'
            f'<span class="badge {c["css"]}">{_esc(c["label"])}</span>'
        )
        rows.append(
            f'<li data-verdict="{_esc(c["verdict"])}"><a class="case" href="{_esc(c["report"])}">{inner}</a></li>'
        )
    return "\n".join(rows)


def _scrub_rows(scrub: dict[str, Any]) -> str:
    """Ответы ядра по датам таблицей: её видно без скриптов, и она же — табличный двойник шкалы."""
    rows = []
    for s in scrub["segments"]:
        why = "; ".join(f"{w['rule']}: {w['message']}" for w in s["why"]) or "возражений нет"
        rows.append(
            f'<tr><td class="nowrap">{_ru(s["from"])} — {_ru(s["to"])}</td>'
            f'<td><span class="badge {s["css"]}">{_esc(s["label"])}</span></td><td>{_esc(why)}</td></tr>'
        )
    return "\n".join(rows)


def _showcase_rows(show: dict[str, Any]) -> str:
    css = {"ПОДТВЕРЖДЕНО": "ok", "ВЫПУЩЕНО": "info", "ДОПУЩЕНО": "ok", "ОТКАЗ": "no", "ПРИЗНАКИ ЗАХВАТА": "review"}
    items = []
    for i, step in enumerate(show["steps"], 1):
        kind = css[step["outcome"]]
        detail = f"<p>{_esc(step['detail'])}</p>" if step.get("detail") else ""
        body = f'<b>{_esc(step["title"])}</b><span class="badge {kind}">{_esc(step["outcome"])}</span>{detail}'
        items.append(f'<li class="{kind}"><span class="n">{i}</span><div class="body">{body}</div></li>')
    return "\n".join(items)


def build(out: Path, demo_dir: Path | None = None) -> Path:
    evidence = json.loads((ROOT / "evidence.json").read_text(encoding="utf-8"))
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    model = _model()
    base = values(evidence)
    footer = _footer(base["as_of_ru"], base["engine"])
    with tempfile.TemporaryDirectory() as tmp:
        stand = _stand(Path(tmp), demo_dir)
        cases = _cases(evidence, stand["demo"])
        show = _showcase(stand)
        verify = _verify(stand)
        reports = out / "reports"
        reports.mkdir()
        for report in sorted(stand["demo"].glob("*.html")):
            shutil.copy2(report, reports / report.name)
    criteria = _criteria()
    slides = _slides()
    scrub = _scrub()
    page_data: dict[str, Any] = {
        "index": scrub,
        "cases": {"cases": cases, "whatif": _whatif()},
        "showcase": show,
        "verify": verify,
        "economics": _economics(model),
        "pilot": None,
        "law": {"norms": _law(), "today": base["as_of"]},
        "criteria": None,
        "pitch": slides,
    }
    extra = {
        "case_rows": _case_rows(cases),
        "scrub_rows": _scrub_rows(scrub),
        "scrub_amount": _num(scrub["amount"]),
        "showcase_rows": _showcase_rows(show),
        "showcase_root": _esc(show["journal"]["merkle_root"][:16]),
        "showcase_records": str(show["journal"]["records"]),
        "showcase_seconds": _num(show["seconds"], 2),
        "econ_rows": _econ_rows(model),
        "econ_as_of": _esc(model["as_of"]),
        "slide_items": _slide_items(slides),
        "slide_count": str(len(slides["slides"])),
        # Первый слайд — в разметке, а не только в скрипте: браузер находит главную картинку страницы сразу.
        "first_slide_src": _esc(slides["slides"][0]["src"]),
        "first_slide_alt": _esc(f"Слайд 1: {slides['slides'][0]['title']}"),
        "pitch_count": str(slides["pitch"]),
        "pitch_word": _plural(slides["pitch"], "слайд", "слайда", "слайдов"),
        "routes": _route_cards(),
        "route_pills": _route_pills(),
        "verify_seq": str(verify["journal"]["seq"]),
        "verify_size": str(verify["journal"]["size"]),
        "verify_root": verify["journal"]["root"],
        **_scale(model),
        **_criteria_html(criteria),
    }
    routes = _json_block(_routes_data())
    for name, _title in PAGES:
        mapping = {
            **base,
            **extra,
            "header": _header(name),
            "footer": footer,
            "audience": _audience(name),
            "data": _json_block(page_data[name]) if page_data[name] is not None else "null",
        }
        page = Template((SITE / f"{name}.html").read_text(encoding="utf-8")).substitute(mapping)
        # Общая навигация: оглавление длинной страницы, «Назад» и «Дальше» в конце, маршруты для js/nav.js.
        page = page.replace("<!--toc-->", _toc(page), 1)
        if name != "index":
            page = page.replace("</main>", f"{_pager(name)}</main>", 1)
        else:
            ld = f'<script type="application/ld+json">{_json_block(SOFTWARE)}</script>'
            page = page.replace("</head>", f"{ld}\n</head>", 1)
        page = page.replace("</head>", f'<script type="module" src="js/nav.js"></script>\n{SPECULATION}\n</head>', 1)
        page = page.replace(
            "</body>", f'<script type="application/json" id="site-routes">{routes}</script>\n</body>', 1
        )
        (out / f"{name}.html").write_text(_typo(page), encoding="utf-8")
    # Инвестиционная презентация для программы Точки: тот же просмотр слайдов, своя колода и свои файлы. Это отдельный
    # раздел: шапка без меню сайта, подвал без карты, маршрутов по ролям (js/nav.js) нет.
    tochka = _slides("tochka")
    page = Template((SITE / "tochka.html").read_text(encoding="utf-8")).substitute(
        {
            **base,
            "header": _header("", menu=False),
            "footer": _footer(base["as_of_ru"], base["engine"], direct=True),
            "data": _json_block(tochka),
            "tochka_items": _slide_items(tochka),
            "tochka_first_src": _esc(tochka["slides"][0]["src"]),
            "tochka_first_alt": _esc(f"Слайд 1: {tochka['slides'][0]['title']}"),
            "tochka_count": str(tochka["pitch"]),
            "tochka_word": _plural(tochka["pitch"], "слайд", "слайда", "слайдов"),
            "model_version": _esc(model["version"]),
        }
    )
    page = page.replace("</head>", f"{SPECULATION}\n</head>", 1)
    (out / "tochka.html").write_text(_typo(page), encoding="utf-8")
    page404 = Template((SITE / "404.html").read_text(encoding="utf-8")).substitute(
        {**base, "header": _header(""), "footer": footer, "data": "null", "sitemap": _lost_map()}
    )
    (out / "404.html").write_text(_typo(page404), encoding="utf-8")
    for name in STATIC:
        shutil.copy2(SITE / name, out / name)
    shutil.copytree(SITE / "js", out / "js")
    shutil.copytree(SITE / "slides", out / "slides")
    shutil.copytree(SITE / "img", out / "img")
    fonts = out / "assets" / "fonts"
    fonts.mkdir(parents=True)
    for name in FONTS:
        shutil.copy2(SITE / "fonts" / name, fonts / name)
    for name in LICENSES:
        shutil.copy2(ROOT / "submission" / "deck" / "fonts" / name, fonts / name)
    materials = out / "materials"
    materials.mkdir()
    for name, source in MATERIALS.items():
        shutil.copy2(source, materials / name)
    (out / ".nojekyll").write_text("", encoding="utf-8")
    # Карта сайта для поисковиков: страницы меню по адресам canonical. Страница Точки и 404 закрыты noindex и в карту
    # не входят. robots.txt не кладём: поисковик читает его только из корня домена, а сайт живёт в /Mandat/.
    urls = [SITE_URL if name == "index" else f"{SITE_URL}{name}.html" for name, _ in PAGES]
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{url}</loc></url>\n" for url in urls)
        + "</urlset>\n",
        encoding="utf-8",
        newline="\n",
    )
    _stamp(out)
    return out / "index.html"


IMPORT = re.compile(r"""(\bfrom\s+|\bimport\s+)(["'])\./([\w-]+\.js)\2""")
ASSET = re.compile(r'((?:href|src)=")((?:/Mandat/)?(?:style\.css|js/[\w-]+\.js))(")')
# Картинки, которые меняются при пересборке под тем же именем: фото и рисунки страниц, значки, превью ссылки.
PICTURE = re.compile(
    r'((?:href|src|content)=")((?:/Mandat/|' + re.escape(SITE_URL) + r")?"
    r'(?:og\.jpg|favicon\.svg|apple-touch-icon\.png|img/[\w.-]+\.(?:webp|avif|png|jpg|svg)))(")'
)
SRCSET = re.compile(r'(srcset=")([^"]+)(")')
CSS_URL = re.compile(r'(url\(")(img/[\w.-]+\.(?:webp|avif|png|jpg|svg))("\))')


def _version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:8]


def _stamp(out: Path) -> None:
    """Версия в адресах стилей, скриптов и сменяемых картинок: ?v= и 8 знаков SHA-256 файла. Браузер со старым
    кэшем не покажет новую страницу со старыми стилями, а мессенджер обновит превью ссылки. Сначала версии получают
    импорты модулей и картинки в стилях, потом сами страницы."""
    scripts = sorted((out / "js").glob("*.js"))
    # Переводы строк — \n до подсчёта версий: на Windows запись в текстовом режиме дала бы \r\n,
    # и версия в импорте разошлась бы с байтами файла.
    for script in scripts:
        script.write_text(script.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    leaf = {p.name: _version(p) for p in scripts}
    for script in scripts:
        text = script.read_text(encoding="utf-8")
        script.write_text(
            IMPORT.sub(lambda m: f"{m.group(1)}{m.group(2)}./{m.group(3)}?v={leaf[m.group(3)]}{m.group(2)}", text),
            encoding="utf-8",
            newline="\n",
        )
    # Картинки в стилях — до версии самого style.css: она считается уже по новым адресам.
    css = out / "style.css"
    styles = css.read_text(encoding="utf-8")
    styles = CSS_URL.sub(lambda m: f"{m.group(1)}{m.group(2)}?v={_version(out / m.group(2))}{m.group(3)}", styles)
    css.write_text(styles, encoding="utf-8", newline="\n")

    def versioned(m: re.Match[str]) -> str:
        target = out / m.group(2).removeprefix(SITE_URL).removeprefix("/Mandat/")
        return f"{m.group(1)}{m.group(2)}?v={_version(target)}{m.group(3)}"

    def versioned_set(m: re.Match[str]) -> str:
        items = []
        for item in m.group(2).split(","):
            url, _, size = item.strip().partition(" ")
            if re.fullmatch(r"img/[\w.-]+\.(?:webp|avif|png|jpg)", url):
                url = f"{url}?v={_version(out / url)}"
            items.append(f"{url} {size}".strip())
        return f"{m.group(1)}{', '.join(items)}{m.group(3)}"

    for page in out.glob("*.html"):
        text = page.read_text(encoding="utf-8")
        text = PICTURE.sub(versioned, ASSET.sub(versioned, text))
        page.write_text(SRCSET.sub(versioned_set, text), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="_site", help="каталог сайта (по умолчанию _site)")
    parser.add_argument("--demo", help="готовый каталог mandat demo с ключами стенда; без него демо собирается заново")
    parser.add_argument("--scrub", help="только записать ответы ядра по датам для кейса 14 в этот JSON (для колоды)")
    args = parser.parse_args(argv)
    if args.scrub:
        target = Path(args.scrub)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(_scrub(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"ответы по датам: {target}")
        return 0
    index = build(Path(args.out), Path(args.demo) if args.demo else None)
    print(f"сайт: {index}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
