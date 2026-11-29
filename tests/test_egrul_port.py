"""Порт ЕГРЮЛ и одиночный сигнал захвата: МЧД выдал руководитель, назначенный незадолго до операции.

Так выглядит захват через подставного руководителя («ЭОС», октябрь 2026): запись ЕГРЮЛ о новом руководителе,
он выдаёт МЧД, по ней платят. Тревога мониторинга о захвате ждёт трёх событий за 72 часа, а проверка кейса
отправляет такой кейс на разбор по одному событию (R-EIO-002). Выписку ЕГРЮЛ проверка берёт из порта
``EgrulPort``: на стенде — из пакета кейса, в пилоте — адаптер банка.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from datetime import date, timedelta

import pytest
from conftest import ROOT

from mandat.eval import synth
from mandat.examples import DEMO, OVERLAYS
from mandat.intake.case_loader import load_case_dir, load_case_inline
from mandat.ports import (
    FixtureBankruptcy,
    FixtureEgrul,
    FixtureRegistry,
    NotConnectedEgrul,
    NotConnectedSignature,
    Ports,
)
from mandat.services.verify import default_ports, verify_case

PREDECESSOR = {
    "full_name": "Прежний Руководитель Иванович",
    "inn": "500100732259",
    "position": "Генеральный директор",
    "grn": "2207700000001",
    "record_date": "2020-01-10",
    "valid_from": "2020-01-10",
    "unreliable": False,
}


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.delenv("MANDAT_ENV", raising=False)


def _takeover(appointed_days: int = 5, *, predecessor: bool = True, issued_days: int = 3, code: str | None = None):
    """Зелёный кейс «ok»: подписант МЧД назначен руководителем за ``appointed_days`` дней до операции."""
    m = copy.deepcopy(synth.build("ok", 1).inline_manifest())
    m["charter_disposition"] = "no_applicable_restriction"
    if code:
        m["operation"]["code"] = code
    op = date.fromisoformat(m["operation"]["date"])
    egrul = next(d for d in m["documents"] if d["id"] == "egrul")["content"]
    since = (op - timedelta(days=appointed_days)).isoformat()
    egrul["executives"][0].update(valid_from=since, record_date=since)
    if predecessor:
        egrul["executives"].append({**PREDECESSOR, "valid_to": (op - timedelta(days=appointed_days + 1)).isoformat()})
    poa = next(d for d in m["documents"] if d["id"] == "poa-root")
    issued = (op - timedelta(days=issued_days)).isoformat()
    poa["content"] = re.sub(r'ДатаВыдДовер="[^"]*"', f'ДатаВыдДовер="{issued}"', poa["content"], count=1)
    return m


def _eio002(report) -> list:
    return [f for f in report.findings if f.rule_id == "R-EIO-002"]


# --------------------------------------------------------------------------- одиночный сигнал захвата


@pytest.mark.parametrize("profile", ["demo", "strict"])
def test_fresh_director_who_signed_the_poa_sends_the_case_to_review(profile):
    report = verify_case(load_case_inline(_takeover(5)), profile=profile)
    found = _eio002(report)
    assert [f.effect.value for f in found] == ["needs_review"]
    assert "назначенный 5 дн. назад" in found[0].message and "захват компании" in found[0].message
    assert report.verdict.value != "confirmed"
    if profile == "demo":
        assert report.verdict.value == "needs_review"
    # Сотрудник видит и запись нового руководителя, и запись предшественника.
    assert len(found[0].refs) == 3


def test_without_the_signal_the_same_case_was_confirmed():
    """Тот же кейс с давним назначением подписанта — «подтверждено»: разбор даёт только свежая смена."""
    assert verify_case(load_case_inline(_takeover(400, issued_days=200))).verdict.value == "confirmed"
    assert _eio002(verify_case(load_case_inline(_takeover(31)))) == []


def test_fresh_first_director_of_a_new_company_is_only_a_note():
    report = verify_case(load_case_inline(_takeover(5, predecessor=False)))
    found = _eio002(report)
    assert [(f.effect.value, "предшественника в ЕГРЮЛ нет" in f.message) for f in found] == [("info", True)]
    assert report.verdict.value == "confirmed"


def test_fresh_director_on_a_high_risk_operation_gets_p1():
    report = verify_case(load_case_inline(_takeover(5, code="REQUISITES_CHANGE")))
    found = _eio002(report)
    assert [f.effect.value for f in found] == ["needs_review"]
    assert "приоритет P1" in found[0].message
    assert report.routing["priority"] == "P1"


# --------------------------------------------------------------------------- порт ЕГРЮЛ


def test_egrul_port_is_asked_for_the_organization_on_the_operation_day():
    case = load_case_inline(_takeover(400, issued_days=200))
    asked: list[tuple[str | None, date]] = []

    class Adapter:
        name, is_stub = "bank-egrul", False

        def snapshot(self, inn, on):
            asked.append((inn, on))
            return case.egrul

    ports = dataclasses.replace(default_ports(case), egrul=Adapter())
    report = verify_case(case, ports=ports)
    assert asked == [(case.organization.inn, case.operation.on_date)]
    assert report.verdict.value == "confirmed"
    # Ответ адаптера банка — не данные пакета: плашка стенда про ЕГРЮЛ молчит.
    assert not any(note.startswith("ЕГРЮЛ") for note in report.stand)


def test_not_connected_egrul_does_not_confirm_the_director():
    case = load_case_inline(_takeover(400, issued_days=200))
    ports = dataclasses.replace(default_ports(case), egrul=NotConnectedEgrul())
    report = verify_case(case, ports=ports)
    assert report.verdict.value != "confirmed"
    assert report.checks["eio"] not in {"ok", "info_only"}
    assert "ЕГРЮЛ не подключён: выписки нет, руководитель по ЕГРЮЛ не подтверждается" in report.stand
    assert NotConnectedEgrul().snapshot("7700000000", date(2026, 10, 20)) is None


@pytest.mark.parametrize("profile", ["demo", "strict"])
def test_egrul_fixture_leaves_every_demo_report_unchanged(profile):
    """Выписка из пакета через ``FixtureEgrul``, порты без ЕГРЮЛ и ``default_ports`` дают один и тот же отчёт."""
    for name in [*DEMO, *OVERLAYS]:
        case = load_case_dir(ROOT / "examples" / "cases" / name)
        old = Ports(FixtureRegistry(case.registry), NotConnectedSignature(), FixtureBankruptcy(case.bankruptcy))
        hashes = {
            verify_case(case, profile=profile).reproducibility_hash,
            verify_case(case, profile=profile, ports=old).reproducibility_hash,
            verify_case(case, profile=profile, ports=default_ports(case)).reproducibility_hash,
            verify_case(
                case, profile=profile, ports=dataclasses.replace(old, egrul=FixtureEgrul(case.egrul))
            ).reproducibility_hash,
        }
        assert len(hashes) == 1, name
    assert isinstance(default_ports(case).egrul, FixtureEgrul)
