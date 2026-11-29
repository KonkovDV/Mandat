"""Реквизиты, коды, даты и суммы на входе — только из цифр ASCII.

Находка A9 Red Team: ``\\d`` в регулярных выражениях Python и в шаблонах pydantic, а также ``str.isdigit`` пропускают
арабско-индийские («٣»), полноширинные («３») и надстрочные («²») цифры. Такой ИНН или день проходил проверку входа
и получал отказ позже — на сверке с удостоверением или при разборе даты. Теперь его отвергает первая же проверка.
Точки входа из находки — AuthZEN, форма загрузки консоли, ИНН реестра в манифесте, даты API — проверяются ещё и в
своих тестах (``test_authzen.py``, ``test_mcp.py``, ``test_console.py``, ``test_manifest_schema.py``,
``test_api_operation_admission.py``); здесь — остальные проверки и сам признак.
"""

from __future__ import annotations

import base64
from datetime import date, timedelta

import jsonschema
import pytest
from conftest import arabic_digits, fullwidth_digits
from test_conclusions_api import _approved, _client, _draft, _h, _manifest

from mandat import cli, mcp
from mandat.api import conclusions as conclusion_api
from mandat.api.storage import MemoryStore
from mandat.audit import journal, tlog
from mandat.domain.conclusion import Conclusion, checked_content
from mandat.domain.identifiers import ascii_digits
from mandat.intake import case_loader
from mandat.rules import approvals, classifier
from mandat.services import backup, recovery

SWAPS = [pytest.param(arabic_digits, id="arabic-indic"), pytest.param(fullwidth_digits, id="fullwidth")]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", True),
        ("7707083893", True),
        ("", False),
        ("٣", False),
        ("３", False),
        ("²", False),
        ("12²", False),
        (" 12", False),
        ("-1", False),
        ("1.5", False),
        (12, False),
        (None, False),
    ],
)
def test_ascii_digits_takes_only_ascii_0_to_9(value, expected):
    assert ascii_digits(value) is expected


# --- даты и ОГРН API реестра заключений --------------------------------------------------------------------------


@pytest.mark.parametrize("swap", SWAPS)
def test_conclusion_api_refuses_non_ascii_ogrn_and_dates_at_the_schema(tmp_path, swap):
    client = _client(MemoryStore(), tmp_path)
    manifest = _manifest()
    ogrn = manifest["organization"]["ogrn"]
    until = conclusion_api.today().replace(year=conclusion_api.today().year + 1).isoformat()
    assert _draft(client, manifest, ogrn=swap(ogrn)).status_code == 422
    assert _draft(client, manifest, valid_until=swap(until)).status_code == 422
    assert client.get(f"/v1/conclusions?ogrn={swap(ogrn)}", headers=_h("op")).status_code == 422
    created = _draft(client, manifest).json()
    edit = {"expected_version": 1, "valid_until": swap(until)}
    assert client.post(f"/v1/conclusions/{created['id']}/confirm", json=edit, headers=_h("op")).status_code == 422
    assert client.get(f"/v1/conclusions/{created['id']}", headers=_h("op")).json()["version"] == 1


@pytest.mark.parametrize("swap", SWAPS)
def test_stored_conclusion_with_a_non_ascii_day_is_not_applied(tmp_path, swap):
    client = _client(MemoryStore(), tmp_path)
    approved = _approved(client, _manifest())
    record = {**approved, "status": "approved", "valid_until": swap(approved["valid_until"])}
    with pytest.raises(ValueError, match="valid_until"):
        Conclusion.from_record(record, approved["version"])
    fields = {**record, "operations": ["PAYMENT_SIGN"]}
    with pytest.raises(ValueError, match="valid_until"):
        checked_content(fields, operations={"PAYMENT_SIGN"}, today=conclusion_api.today())


# --- остальные проверки входа и служебных данных ------------------------------------------------------------------


@pytest.mark.parametrize("swap", SWAPS)
def test_rule_approval_day_is_ascii_only(swap):
    day = date(2026, 11, 20).isoformat()
    assert approvals._day({"signed_on": day}, "signed_on") == date(2026, 11, 20)
    assert approvals._day({"signed_on": swap(day)}, "signed_on") is None


@pytest.mark.parametrize("swap", SWAPS)
def test_transparency_log_checkpoint_size_is_ascii_only(swap):
    root = base64.b64encode(b"\0" * 32).decode()
    with pytest.raises(ValueError, match="размер дерева"):
        tlog.verify_checkpoint(f"log.example\n{swap('12')}\n{root}\n\n— log.example AAAA\n", b"")
    with pytest.raises(ValueError, match="размер дерева"):
        tlog.verify_checkpoint(f"log.example\n1²\n{root}\n\n— log.example AAAA\n", b"")


@pytest.mark.parametrize("swap", SWAPS)
def test_restore_check_reads_a_status_index_only_from_ascii_digits(tmp_path, swap):
    def status_change(index: str) -> dict:
        return {"action": "status_change", "details": {"status": "revocation"}, "payload_hash": index, "case_id": "c1"}

    findings: list[recovery.RestoreFinding] = []
    recovery._status([status_change(swap("12"))], tmp_path / "status", None, findings)
    assert findings == []
    recovery._status([status_change("12")], tmp_path / "status", None, findings)
    assert [f.kind for f in findings] == ["status_rollback"]


@pytest.mark.parametrize("swap", SWAPS)
def test_service_files_are_named_with_ascii_digits_only(tmp_path, swap):
    path = tmp_path / "journal.jsonl"
    (tmp_path / "journal.jsonl.000001").write_text("", encoding="utf-8")
    (tmp_path / f"journal.jsonl.{swap('000002')}").write_text("", encoding="utf-8")
    assert [p.name for p in journal.sealed_segments(path)] == ["journal.jsonl.000001"]
    assert backup.NAME.fullmatch("mandat-20261128-031500")
    assert backup.NAME.fullmatch(swap("mandat-20261128-031500")) is None


@pytest.mark.parametrize("swap", SWAPS)
def test_numeric_settings_read_ascii_digits_only(monkeypatch, swap):
    monkeypatch.setenv("MANDAT_API_MAX_CONCURRENCY", swap("32"))
    assert cli.server_options()["limit_concurrency"] == 64
    monkeypatch.setenv("MANDAT_PARSE_CACHE", swap("32"))
    assert case_loader._cache_size() == 2048
    monkeypatch.setenv(classifier.MAX_AGE_ENV, swap("3"))
    with pytest.raises(ValueError, match=classifier.MAX_AGE_ENV):
        classifier.max_age_days()


@pytest.mark.parametrize("swap", SWAPS)
def test_mcp_tool_schema_advertises_ascii_only_patterns(swap):
    schema = next(tool["inputSchema"] for tool in mcp.TOOLS if tool["name"] == "admit_operation")
    validator = jsonschema.Draft202012Validator(schema)
    day = (date(2026, 11, 28) + timedelta(days=1)).isoformat()
    good = {
        "subject": {"type": "representative", "id": "500100732259"},
        "resource": {"type": "organization", "id": "7707083893"},
        "action": {"name": "PAYMENT_SIGN", "properties": {"operation_date": day}},
        "context": {"credential": {}, "nonce": "n" * 20, "audience": "bank-dbo-msb"},
    }
    assert not list(validator.iter_errors(good))
    for spoil in (
        {"subject": {"type": "representative", "id": swap("500100732259")}},
        {"resource": {"type": "organization", "id": swap("7707083893")}},
        {"action": {"name": "PAYMENT_SIGN", "properties": {"operation_date": swap(day)}}},
    ):
        assert list(validator.iter_errors({**good, **spoil})), spoil
