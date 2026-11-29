"""Реестр нотариальных действий: порт, заглушка, фикстура из манифеста и R-SUB-010.

Нотариальное удостоверение передоверия правило читает из ``СвНотУд`` дочерней МЧД и сверяет с реестром нотариальных
действий по номеру МЧД и регистрационному номеру нотариуса. О нотариальной отмене третьи лица считаются извещёнными
на следующий день после внесения сведений в реестр (п. 1 ст. 189 ГК РФ). Реестр не подключён — отчёт тот же, что
до порта.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import date, datetime, time, timedelta

import jsonschema
import pytest
from conftest import ROOT

from mandat.domain.conclusion import MSK
from mandat.eval import synth
from mandat.eval.repeat import TRUSTED, StandVerifiedSignature, pilot_approvals
from mandat.examples import DEMO, OVERLAYS
from mandat.intake.case_loader import CaseError, load_case_dir, load_case_inline
from mandat.intake.formats import parse_poa
from mandat.ports import (
    FixtureBankruptcy,
    FixtureNotaryRegistry,
    FixtureRegistry,
    NotaryAnswer,
    NotaryStatus,
    NotConnectedNotaryRegistry,
    NotConnectedSignature,
    Ports,
)
from mandat.services.verify import verify_case

REG = "77/000-н/77"
NOTARY = (
    f'<СвНотУд МестоДовер="г. Москва" УплНотДейст="1000"><СвНотДейств Должность="1" РегНомНот="{REG}"/>'
    "<ПодпРукопис>Образцов</ПодпРукопис></СвНотУд>"
)
TODAY = "по реквизитам в МЧД; с реестром нотариальных действий не сверялось"
SCHEMA = json.loads((ROOT / "docs" / "api" / "case-manifest.schema.json").read_text(encoding="utf-8"))
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())
N = "c7e368f1-d973-9dc6-8c93-587f2095c3e9"


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.delenv("MANDAT_ENV", raising=False)


def _manifest(*, notarized: bool = True) -> dict:
    """Передоверие от физлица (``ok_subdelegation``): дочерняя МЧД с нотариальным удостоверением ``СвНотУд``."""
    m = copy.deepcopy(synth.build("ok_subdelegation", 1).inline_manifest())
    m["charter_disposition"] = "no_applicable_restriction"
    m.pop("subdelegation_forms", None)
    if notarized:
        child = next(d for d in m["documents"] if d["id"] == "poa-child")
        child["content"] = child["content"].replace("</Довер>", NOTARY + "</Довер>")
    return m


def _child(m: dict) -> str:
    return next(p.number for p in load_case_inline(m).poas if p.parent_number)


def _op(m: dict) -> date:
    return date.fromisoformat(m["operation"]["date"])


def _with(answer: str | dict, m: dict | None = None) -> dict:
    m = m or _manifest()
    m["notary_registry"] = {_child(m): answer}
    return m


def _revoked(days: int, m: dict | None = None) -> dict:
    """Отмена внесена в реестр за ``days`` дней до операции (0 — в день операции, < 0 — после неё)."""
    m = m or _manifest()
    return _with({"status": "revoked", "entry_date": (_op(m) - timedelta(days=days)).isoformat()}, m)


def _report(m: dict, profile: str = "demo"):
    return verify_case(load_case_inline(m), profile=profile)


def _sub010(report) -> list:
    return [f for f in report.findings if f.rule_id == "R-SUB-010"]


def _pilot(m: dict, trusted: frozenset[str] = TRUSTED):
    """Строгий профиль в конфигурации пилота: правила утверждены, источники — адаптеры банка, подпись проверена.

    Операция без устава, снимки реестра МЧД с моментом запроса, банкротства нет. Так видно, что решает реестр
    нотариальных действий, а не черновики правил и недоверенные снимки.
    """
    m = copy.deepcopy(m)
    m.pop("charter_disposition", None)
    m["operation"]["code"] = "STATEMENT_VIEW"
    for number, entry in list(m["registry"].items()):
        status = entry if isinstance(entry, str) else entry["status"]
        m["registry"][number] = {
            **({} if isinstance(entry, str) else entry),
            "status": status,
            "observed_at": f"{m['operation']['date']}T09:00:00+03:00",
        }
    case = load_case_inline(m)
    case = dataclasses.replace(case, bankruptcy={case.organization.inn: "none", case.requester.inn: "none"})
    now = datetime.combine(case.operation.on_date, time(10, 0), MSK)
    ports = Ports(
        FixtureRegistry(case.registry),
        StandVerifiedSignature(),
        FixtureBankruptcy(case.bankruptcy),
        FixtureNotaryRegistry(case.notary_registry),
    )
    return verify_case(
        case, profile="strict", ports=ports, trusted_sources=trusted, now=now, approvals=pilot_approvals(now)
    )


# --------------------------------------------------------------------------- адаптер-фикстура


def test_notary_fixture_answers_by_poa_number_and_notary():
    fixture = FixtureNotaryRegistry(
        {
            "{" + N.upper() + "}": "valid",
            "n-2": {"status": "revoked", "entry_date": "2026-10-01"},
            "n-3": "not_found",
            "n-4": {"status": "valid", "notary": REG},
        }
    )
    assert fixture.status(N, REG) == NotaryAnswer(NotaryStatus.VALID)
    assert fixture.status("N-2", REG) == NotaryAnswer(NotaryStatus.REVOKED, date(2026, 10, 1))
    assert fixture.status("n-3", REG) == NotaryAnswer(NotaryStatus.NOT_FOUND)
    # Запрос — по реквизитам СвНотУд: удостоверения другого нотариуса реестр не находит.
    assert fixture.status("n-4", " 77/000-Н/77 ") == NotaryAnswer(NotaryStatus.VALID)
    assert fixture.status("n-4", "50/111-н/50") == NotaryAnswer(NotaryStatus.NOT_FOUND)
    assert (fixture.name, fixture.is_stub) == ("fixture-notary", True)


def test_notary_fixture_without_entry_is_not_checked():
    assert FixtureNotaryRegistry({}).status(N, REG).status is NotaryStatus.NOT_CHECKED
    assert FixtureNotaryRegistry({"n-9": "valid"}).status(N, REG).status is NotaryStatus.NOT_CHECKED
    stub = NotConnectedNotaryRegistry()
    assert stub.status(N, REG) == NotaryAnswer(NotaryStatus.NOT_CHECKED)
    assert (stub.name, stub.is_stub) == ("notary-not-connected", True)
    assert Ports(FixtureRegistry({}), NotConnectedSignature()).notary.name == "notary-not-connected"


@pytest.mark.parametrize(
    "raw",
    ["not_checked", "unrecognized", "VALID", "действует", "", "None", "['valid']", {"status": "not_checked"}],
)
def test_notary_fixture_does_not_take_service_or_junk_values_as_facts(raw):
    """Служебные значения порта и слова вне словаря — «не распознано», а не «действует» и не «не проверено»."""
    assert FixtureNotaryRegistry({N: raw}).status(N, REG) == NotaryAnswer(NotaryStatus.UNRECOGNIZED)


@pytest.mark.parametrize(
    "entry",
    [
        {"status": "valid", "entry_date": "2026-10-01"},
        {"status": "not_found", "entry_date": "2026-10-01"},
        {"status": "revoked", "entry_date": "01.10.2026"},
    ],
)
def test_notary_fixture_rejects_a_contradictory_answer(entry):
    assert FixtureNotaryRegistry({N: entry}).status(N, REG).status is NotaryStatus.UNRECOGNIZED


# --------------------------------------------------------------------------- манифест и разбор МЧД


def _set(value):
    def change(m):
        m["notary_registry"] = value
        return m

    return change


INVALID = {
    "not an object": _set(["valid"]),
    "extra field": _set({N: {"status": "valid", "source": "client"}}),
    "status not a string": _set({N: {"status": 1}}),
    "no status": _set({N: {"entry_date": "2026-10-01"}}),
    "entry_date not ISO": _set({N: {"status": "revoked", "entry_date": "01.10.2026"}}),
    "notary too short": _set({N: {"status": "valid", "notary": "77"}}),
    "notary too long": _set({N: {"status": "valid", "notary": "77/000-н/77-2026"}}),
    "notary not a string": _set({N: {"status": "valid", "notary": 77000}}),
    "empty number": _set({" {} ": "valid"}),
    "keys differ only by spelling": _set({N: "valid", "{" + N.upper() + "}": "revoked"}),
}
# Повтор ключа после приведения номера к одному виду схема JSON выразить не может: его ловит только загрузчик.
SCHEMA_CANNOT = {"keys differ only by spelling"}


@pytest.mark.parametrize("name", sorted(INVALID))
def test_manifest_notary_registry_is_validated_like_the_schema(name):
    manifest = INVALID[name](_manifest())
    with pytest.raises(CaseError, match="notary_registry"):
        load_case_inline(manifest)
    if name not in SCHEMA_CANNOT:
        assert list(VALIDATOR.iter_errors(manifest)), f"схема пропустила: {name}"


def test_manifest_notary_registry_is_read_into_the_case():
    m = _manifest()
    m["notary_registry"] = {
        N.upper(): {"status": "revoked", "entry_date": "2026-10-19", "notary": REG},
        "n-2": "valid",
        "n-3": "что угодно",
    }
    assert not list(VALIDATOR.iter_errors(m))
    case = load_case_inline(m)
    assert case.notary_registry == {
        N: {"status": "revoked", "entry_date": "2026-10-19", "notary": REG},
        "n-2": "valid",
        "n-3": "что угодно",
    }
    assert case.manifest_notes == ()
    assert load_case_inline(_manifest()).notary_registry == {}


def test_notary_reg_number_is_read_from_svnotud():
    m = _manifest()
    child = next(d for d in m["documents"] if d["id"] == "poa-child")
    poa = parse_poa(child["content"].encode(), doc_id="poa-child")
    assert (poa.notarized, poa.notary_reg_number) == (True, REG)
    bare = child["content"].replace(NOTARY, NOTARY.replace(' МестоДовер="г. Москва"', ""))
    poa = parse_poa(bare.encode(), doc_id="poa-child")
    assert (poa.notarized, poa.notary_reg_number) == (False, None)


class _Recording:
    name, is_stub = "recording", True

    def __init__(self) -> None:
        self.queries: list[tuple[str, str]] = []

    def status(self, number: str, notary: str) -> NotaryAnswer:
        self.queries.append((number, notary))
        return NotaryAnswer(NotaryStatus.VALID)


def test_notary_registry_is_queried_once_by_poa_number_and_notary():
    case = load_case_inline(_manifest())
    port = _Recording()
    ports = Ports(FixtureRegistry(case.registry), NotConnectedSignature(), notary=port)
    found = _sub010(verify_case(case, ports=ports))
    assert port.queries == [(N, REG)]
    assert [f.effect.value for f in found] == ["info"]
    # Без нотариального удостоверения реестр нотариальных действий не спрашивается.
    plain = load_case_inline(_manifest(notarized=False))
    port = _Recording()
    verify_case(plain, ports=Ports(FixtureRegistry(plain.registry), NotConnectedSignature(), notary=port))
    assert port.queries == []


# --------------------------------------------------------------------------- R-SUB-010: «не проверено»


def _without_notary_registry(case) -> Ports:
    """Порты, как их собирали до реестра нотариальных действий: реестр МЧД, подпись, ЕФРСБ."""
    return Ports(FixtureRegistry(case.registry), NotConnectedSignature(), FixtureBankruptcy(case.bankruptcy))


def _hashes(case, profile: str) -> set[str]:
    """Хеш отчёта при трёх способах сказать «реестр нотариальных действий не ответил»."""
    old = _without_notary_registry(case)
    stub = dataclasses.replace(old, notary=NotConnectedNotaryRegistry())
    return {
        verify_case(case, profile=profile).reproducibility_hash,
        verify_case(case, profile=profile, ports=old).reproducibility_hash,
        verify_case(case, profile=profile, ports=stub).reproducibility_hash,
    }


@pytest.mark.parametrize("profile", ["demo", "strict"])
def test_not_connected_notary_port_leaves_the_report_unchanged(profile):
    """Без ответа реестра отчёт байт в байт тот же, что у заглушки и у портов без реестра нотариальных действий."""
    case = load_case_inline(_manifest())
    assert len(_hashes(case, profile)) == 1
    stub = dataclasses.replace(_without_notary_registry(case), notary=NotConnectedNotaryRegistry())
    report = verify_case(case, profile=profile, ports=stub)
    assert [(f.effect.value, f.message) for f in _sub010(report)] == [
        ("info", f"МЧД {N}: удостоверена нотариально (п. 3 ст. 187 ГК РФ), {TODAY}")
    ]
    assert not any("нотариальных действий" in note for note in report.stand)
    assert report.verdict.value == ("confirmed" if profile == "demo" else "insufficient_data")
    for name in [*DEMO, *OVERLAYS]:
        assert len(_hashes(load_case_dir(ROOT / "examples" / "cases" / name), profile)) == 1, name


def test_notary_registry_without_an_entry_keeps_todays_text_in_the_pilot_configuration():
    """Порт есть, но реестр о МЧД молчит: в конфигурации пилота «подтверждено», как до подключения порта."""
    report = _pilot(_manifest())
    assert report.verdict.value == "confirmed"
    assert [f.message for f in _sub010(report)] == [f"МЧД {N}: удостоверена нотариально (п. 3 ст. 187 ГК РФ), {TODAY}"]


# --------------------------------------------------------------------------- R-SUB-010: ответы реестра


def test_notary_registry_confirms_notarization():
    report = _report(_with("valid"))
    found = _sub010(report)
    assert [f.effect.value for f in found] == ["info"]
    assert "сверено с реестром нотариальных действий" in found[0].message
    assert [r.locator for r in found[0].refs][1:] == [f"notary:{N}"]
    assert report.verdict.value == "confirmed"
    # Ответ взят из пакета кейса — плашка стенда это называет.
    assert any(note.startswith("Реестр нотариальных действий — заглушка") for note in report.stand)


@pytest.mark.parametrize("profile", ["demo", "strict"])
def test_notary_revocation_before_the_operation_refutes_like_the_fns_registry(profile):
    """Отмена внесена накануне операции: с дня операции банк считается извещённым — тот же вердикт, что у отмены
    МЧД в реестре ФНС (R-REG-001), в каждом профиле."""
    m = _revoked(1)
    entry, on = _op(m) - timedelta(days=1), _op(m)
    notary = _report(m, profile)
    found = _sub010(notary)
    assert [f.effect.value for f in found if f.effect.value != "not_verified"] == ["refutes"]
    refuting = next(f for f in found if f.effect.value == "refutes")
    assert f"внесены {entry:%d.%m.%Y}" in refuting.message and f"извещёнными с {on:%d.%m.%Y}" in refuting.message
    assert "п. 1 ст. 189 ГК РФ" in refuting.message
    fns = _manifest()
    fns["registry"][N] = {"status": "revoked", "event_date": (_op(fns) - timedelta(days=1)).isoformat()}
    fns_report = _report(fns, profile)
    assert {f.effect.value for f in fns_report.findings if f.rule_id == "R-REG-001" and "отменена" in f.message} == {
        "refutes"
    }
    assert notary.verdict == fns_report.verdict
    if profile == "demo":
        assert notary.verdict.value == "refuted"
    else:
        # Черновик правила в strict: опровержение понижено до разбора — как у R-REG-001.
        for rule, report in (("R-SUB-010", notary), ("R-REG-001", fns_report)):
            assert any(w.startswith(f"{rule}: правило не утверждено") for w in report.warnings), rule
    # Правила утверждены, источники доверенные: отказ, как при отмене в реестре ФНС.
    pilot_fns = _manifest()
    pilot_fns["registry"][N] = {"status": "revoked", "event_date": (_op(pilot_fns) - timedelta(days=1)).isoformat()}
    assert _pilot(_revoked(1)).verdict.value == _pilot(pilot_fns).verdict.value == "refuted"


@pytest.mark.parametrize("profile", ["demo", "strict"])
def test_notary_revocation_on_the_operation_day_goes_to_review(profile):
    m = _revoked(0)
    report = _report(m, profile)
    found = [f for f in _sub010(report) if f.effect.value != "not_verified"]
    assert [f.effect.value for f in found] == ["needs_review"]
    assert f"в день операции {_op(m):%d.%m.%Y}" in found[0].message and "со следующего дня" in found[0].message
    assert report.verdict.value == ("needs_review" if profile == "demo" else "insufficient_data")
    assert _pilot(_revoked(0)).verdict.value == "needs_review"


def test_notary_revocation_after_the_operation_goes_to_review():
    report = _report(_revoked(-1))
    assert [(f.effect.value, "после даты операции" in f.message) for f in _sub010(report)] == [("needs_review", True)]
    assert report.verdict.value == "needs_review"


def test_notary_revocation_without_entry_date_goes_to_review():
    report = _report(_with("revoked"))
    assert [(f.effect.value, "без даты внесения" in f.message) for f in _sub010(report)] == [("needs_review", True)]
    assert report.verdict.value == "needs_review"


@pytest.mark.parametrize("answer", ["not_found", {"status": "valid", "notary": "50/111-н/50"}])
@pytest.mark.parametrize("profile", ["demo", "strict"])
def test_notary_registry_not_found_goes_to_review(profile, answer):
    report = _report(_with(answer), profile)
    found = [f for f in _sub010(report) if f.effect.value != "not_verified"]
    assert [f.effect.value for f in found] == ["needs_review"]
    assert f"нотариусом {REG}" in found[0].message and "сверяет у нотариуса" in found[0].message
    assert report.verdict.value != "confirmed"
    assert _pilot(_with(answer)).verdict.value == "needs_review"


@pytest.mark.parametrize("answer", ["действует", "not_checked", "unrecognized"])
def test_unrecognized_notary_answer_goes_to_review(answer):
    report = _report(_with(answer))
    assert [(f.effect.value, "не распознан" in f.message) for f in _sub010(report)] == [("needs_review", True)]
    assert report.verdict.value == "needs_review"


def test_client_notary_answer_is_not_trusted_in_strict():
    """Ответ реестра из пакета клиента strict не принимает, пока источник не доверенный (как ответ ЕФРСБ)."""
    untrusted = TRUSTED - {"notary"}
    report = _pilot(_with("valid"), untrusted)
    gate = [f for f in _sub010(report) if f.effect.value == "not_verified"]
    assert len(gate) == 1 and "не из доверенного источника" in gate[0].message
    assert report.verdict.value != "confirmed"
    vouched = _pilot(_with("valid"))
    assert vouched.verdict.value == "confirmed"
    assert [f.effect.value for f in _sub010(vouched)] == ["info"]
    assert "сверено с реестром нотариальных действий" in _sub010(vouched)[0].message
    # Отмену из того же пакета strict учитывает и без доверия: она не ведёт к «подтверждено».
    assert _pilot(_revoked(1), untrusted).verdict.value == "refuted"
    # В demo шлюза источника нет: справка «сверено» и плашка стенда.
    demo = _report(_with("valid"))
    assert {f.effect.value for f in _sub010(demo)} == {"info"}
