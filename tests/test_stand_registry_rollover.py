"""Реестр заключений стенда очищается сам: записи посетителей временные, базовые записи и строгий режим не трогаются.

Находка A8 Red Team: общий реестр демо-клиента держал не больше 200 заключений, посетители заполняли его черновиками
(по 10 на сессию), и до перезапуска службы новый черновик получал 429. Теперь на стенде запись посетителя уходит по
сроку (``MANDAT_STAND_REGISTRY_TTL_HOURS``, 24 ч) и уступает место новой при полном реестре; каждое вытеснение —
запись ``conclusion_evict`` в журнале аудита. Вне стенда и в защищённом режиме реестр ничего не удаляет.
"""

from __future__ import annotations

import ast
import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import ROOT
from fastapi.testclient import TestClient

from mandat import cli
from mandat.api import app as app_module
from mandat.api import conclusions as conclusion_api
from mandat.api.app import create_app
from mandat.api.principals import hash_token
from mandat.api.storage import MemoryStore, SQLiteStore, Store
from mandat.audit import journal
from mandat.console import rollover as rollover_module
from mandat.console.demo import demo_manifest
from mandat.console.rollover import Rollover, ttl_hours
from mandat.console.routes import REGISTRY_CASE
from mandat.domain.conclusion import content_sha256
from mandat.review import conclusions as lifecycle

USERS = {"op": ("operator", None), "rv": ("reviewer", "lawyer")}
BASIS = "Устав прочитан целиком: полномочия директора на платежи не ограничены"
DAY = timedelta(hours=24)


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    for name in ("MANDAT_ENV", "MANDAT_STAND", "MANDAT_API_USERS", "MANDAT_API_JOURNAL", "MANDAT_LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(rollover_module.TTL_ENV, raising=False)


def _token(name: str) -> str:
    return (name * 40)[:40]


def _h(name: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + _token(name)}


def _users() -> str:
    out = []
    for name, (role, spec) in USERS.items():
        entry = {"name": name, "role": role, "token_sha256": hash_token(_token(name))}
        if spec:
            entry["specialization"] = spec
        out.append(entry)
    return json.dumps(out)


def _stand(tmp_path: Path, store: Store | None = None):
    return create_app(
        console=True, users=_users(), store=store or MemoryStore(), rate_per_min=0, journal_path=tmp_path / "j.jsonl"
    )


def _visitor(app) -> TestClient:
    client = TestClient(app)
    assert client.post("/console/api/session", json={}).status_code == 200
    return client


def _visitor_draft(client: TestClient) -> dict:
    reply = client.post("/console/api/conclusions", json={"reading": "no_restriction", "basis": "устав прочитан"})
    assert reply.status_code == 200, reply.text
    return reply.json()


def _demo_client() -> dict:
    """Демо-клиент реестра стенда, как его считает консоль: ОГРН и sha256 устава кейса 01_ok."""
    manifest = demo_manifest(REGISTRY_CASE)
    charter = next(d["content"] for d in manifest["documents"] if d["kind"] == "charter_text")
    return {"ogrn": manifest["organization"]["ogrn"], "charter_sha256": hashlib.sha256(charter.encode()).hexdigest()}


def _api_body(**over) -> dict:
    client = _demo_client()
    today = conclusion_api.today()
    body = {
        "ogrn": client["ogrn"],
        "charter_sha256": client["charter_sha256"],
        "outcome": "no_restriction",
        "basis": BASIS,
        "operations": ["PAYMENT_SIGN"],
        "max_amount_rub": 1_000_000,
        "valid_until": today.replace(year=today.year + 1).isoformat(),
    }
    return {**body, **over}


def _baseline(app, who: str = "op") -> dict:
    """Запись учётной записи из MANDAT_API_USERS: базовая, чистка стенда её не трогает."""
    reply = TestClient(app).post("/v1/conclusions", json=_api_body(), headers=_h(who))
    assert reply.status_code == 200, reply.text
    return reply.json()


def _ids(store: Store) -> set[str]:
    return {cid for cid, _, _ in store.conclusion_list(_demo_client()["ogrn"])}


def _evictions(tmp_path: Path) -> list[dict]:
    return [r for r in journal.read_journal(tmp_path / "j.jsonl") if r["action"] == "conclusion_evict"]


def _later(app, delta: timedelta) -> None:
    app.state.registry_rollover.clock = lambda: datetime.now(UTC) + delta


# --- пометка записи посетителя ---------------------------------------------------------------------------------


def test_visitor_drafts_are_marked_by_the_server_and_the_request_cannot_mark_itself(tmp_path):
    app = _stand(tmp_path)
    draft = _visitor_draft(_visitor(app))
    assert draft["visitor"] is True
    create = next(r for r in journal.read_journal(tmp_path / "j.jsonl") if r["action"] == "conclusion_create")
    assert create["case_id"] == draft["id"] and create["details"]["visitor"] is True
    base = _baseline(app)
    assert base["visitor"] is None
    forged = TestClient(app).post("/v1/conclusions", json=_api_body(visitor=True), headers=_h("op"))
    assert forged.status_code == 422
    terms = _visitor(app).get("/console/api/conclusions").json()["rollover"]
    assert terms == {"ttl_hours": 24.0, "cap": conclusion_api.MAX_PER_OGRN}


# --- предел реестра ---------------------------------------------------------------------------------------------


def test_full_registry_evicts_the_oldest_visitor_entry_and_keeps_the_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 4)
    store = MemoryStore()
    app = _stand(tmp_path, store)
    baseline = {_baseline(app)["id"], _baseline(app, "rv")["id"]}
    visitor = _visitor(app)
    first, second = _visitor_draft(visitor)["id"], _visitor_draft(visitor)["id"]
    assert _ids(store) == baseline | {first, second}
    third = _visitor_draft(visitor)["id"]
    assert _ids(store) == baseline | {second, third}
    [record] = _evictions(tmp_path)
    assert record["case_id"] == first and record["actor"] == "stand-rollover" and record["role"] == "system"
    assert record["details"]["reason"] == "cap" and record["details"]["for_conclusion"] == third
    assert record["details"]["cap"] == 4 and record["details"]["version"] == 1
    assert record["reason"] == rollover_module.REASONS["cap"]
    # Без ПДн и свободного текста: основание и автор черновика в запись не попадают, отпечаток вывода — да.
    assert "устав прочитан" not in json.dumps(record, ensure_ascii=False) and "author" not in record["details"]
    records = journal.read_journal(tmp_path / "j.jsonl")
    created = next(r for r in records if r["action"] == "conclusion_create" and r["case_id"] == first)
    assert record["payload_hash"] == created["payload_hash"]
    assert journal.verify_journal(tmp_path / "j.jsonl").ok
    # Записи посетителя вытесняются по очереди, а базовые остаются при любом числе новых черновиков.
    for _ in range(3):
        _visitor_draft(visitor)
    ids = _ids(store)
    assert baseline <= ids and len(ids) == 4 and second not in ids and third not in ids
    assert len(_evictions(tmp_path)) == 4


def test_a_visitor_never_evicts_another_visitors_draft(tmp_path, monkeypatch):
    """Находка внешнего аудита: при полном реестре черновик посетителя A вытеснял черновик посетителя B — у жюри
    мог пропасть черновик, который оно только что записало. Теперь место уступают только записи той же сессии."""
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 3)
    store = MemoryStore()
    app = _stand(tmp_path, store)
    baseline = _baseline(app)["id"]
    a, b = _visitor(app), _visitor(app)
    mine, theirs = _visitor_draft(a)["id"], _visitor_draft(b)["id"]
    assert _ids(store) == {baseline, mine, theirs}
    reply = _visitor(app).post("/console/api/conclusions", json={"reading": "no_restriction", "basis": "x"})
    assert reply.status_code == 429 and "чужие черновики" in reply.json()["detail"]
    assert _ids(store) == {baseline, mine, theirs} and _evictions(tmp_path) == []
    newer = _visitor_draft(a)["id"]
    assert _ids(store) == {baseline, theirs, newer}, "A уступил место своим же черновиком, черновик B на месте"
    [record] = _evictions(tmp_path)
    assert record["case_id"] == mine and record["details"]["for_conclusion"] == newer
    # Учётная запись банка (не посетитель) место получает за счёт самой старой записи любого посетителя.
    bank = _baseline(app, "rv")["id"]
    assert _ids(store) == {baseline, newer, bank}


def test_registry_full_of_baseline_entries_still_refuses_on_the_stand(tmp_path, monkeypatch):
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 2)
    store = MemoryStore()
    app = _stand(tmp_path, store)
    baseline = {_baseline(app)["id"], _baseline(app, "rv")["id"]}
    reply = _visitor(app).post("/console/api/conclusions", json={"reading": "threshold", "basis": "порог"})
    assert reply.status_code == 429 and "реестре организации" in reply.json()["detail"]
    assert TestClient(app).post("/v1/conclusions", json=_api_body(), headers=_h("op")).status_code == 429
    assert _ids(store) == baseline and _evictions(tmp_path) == []


def test_refused_draft_does_not_evict(tmp_path, monkeypatch):
    """Черновик, который получит 422, чужую запись не вытесняет: проверка полей идёт до освобождения места."""
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 1)
    store = MemoryStore()
    app = _stand(tmp_path, store)
    kept = _visitor_draft(_visitor(app))["id"]
    yesterday = (conclusion_api.today() - timedelta(days=1)).isoformat()
    for bad in (
        _api_body(valid_until=yesterday),
        _api_body(operations=["NO_SUCH_OPERATION"]),
        _api_body(outcome="restriction"),
    ):
        assert TestClient(app).post("/v1/conclusions", json=bad, headers=_h("op")).status_code == 422
    assert _ids(store) == {kept} and _evictions(tmp_path) == []


def test_eviction_is_journaled_before_the_delete(tmp_path, monkeypatch):
    """Журнал не пишется — запись не удаляется, а черновик получает 503: вытеснения без записи в журнале нет."""
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 1)
    store = MemoryStore()
    app = _stand(tmp_path, store)
    visitor = _visitor(app)
    kept = _visitor_draft(visitor)["id"]
    path = tmp_path / "j.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "{не json\n", encoding="utf-8")
    reply = visitor.post("/console/api/conclusions", json={"reading": "no_restriction", "basis": "x"})
    assert reply.status_code == 503 and "журнал" in reply.json()["detail"]
    assert _ids(store) == {kept}


def test_concurrent_drafts_never_exceed_the_cap_and_each_eviction_is_journaled_once(tmp_path, monkeypatch):
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 5)
    store = SQLiteStore(tmp_path / "api.db")
    app = _stand(tmp_path, store)
    baseline = {_baseline(app)["id"], _baseline(app, "rv")["id"]}
    visitors = [_visitor(app) for _ in range(8)]
    barrier, statuses, lock = threading.Barrier(len(visitors)), [], threading.Lock()

    def write(client: TestClient) -> None:
        barrier.wait()
        for _ in range(2):
            reply = client.post("/console/api/conclusions", json={"reading": "no_restriction", "basis": "x"})
            with lock:
                statuses.append(reply.status_code)

    threads = [threading.Thread(target=write, args=(client,)) for client in visitors]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Три свободных места достаются первым черновикам; дальше черновик проходит, только если вытесняет запись
    # своей же сессии, остальные получают 429. Предел не превышается, каждое вытеснение — одна запись в журнале.
    assert set(statuses) <= {200, 429} and statuses.count(200) >= 3
    ids = _ids(store)
    assert len(ids) == 5 and baseline <= ids
    evictions = _evictions(tmp_path)
    evicted = [r["case_id"] for r in evictions]
    assert statuses.count(200) == 3 + len(evicted)
    assert len(set(evicted)) == len(evicted) and not set(evicted) & ids
    authors = {
        r["case_id"]: r["actor"]
        for r in journal.read_journal(tmp_path / "j.jsonl")
        if r["action"] == "conclusion_create"
    }
    assert all(authors[r["case_id"]] == authors[r["details"]["for_conclusion"]] for r in evictions), "только своё"
    assert journal.verify_journal(tmp_path / "j.jsonl").ok


# --- срок записи посетителя ---------------------------------------------------------------------------------------


def test_expired_visitor_entries_leave_on_the_next_read_and_stop_applying(tmp_path):
    store = MemoryStore()
    app = _stand(tmp_path, store)
    base = _baseline(app)["id"]
    visitor = _visitor(app)
    draft, approved = _visitor_draft(visitor)["id"], _visitor_draft(visitor)["id"]
    assert visitor.post(f"/console/api/conclusions/{approved}/approve", json={"expected_version": 1}).status_code == 200
    applied = visitor.post("/console/api/conclusions/check", json={}).json()["conclusions"]["applied"]
    assert [a["id"] for a in applied] == [approved]
    # Ровно на сроке запись ещё живёт: уходит то, что старше срока.
    _later(app, DAY - timedelta(seconds=5))
    assert {i["id"] for i in visitor.get("/console/api/conclusions").json()["items"]} == {base, draft, approved}
    _later(app, DAY + timedelta(seconds=1))
    assert [i["id"] for i in visitor.get("/console/api/conclusions").json()["items"]] == [base]
    assert _ids(store) == {base}
    records = _evictions(tmp_path)
    assert {r["case_id"] for r in records} == {draft, approved}
    assert all(r["details"]["reason"] == "ttl" and r["details"]["ttl_hours"] == 24.0 for r in records)
    status = {r["case_id"]: r["details"]["status"] for r in records}
    assert status == {draft: "draft", approved: "approved"}
    check = visitor.post("/console/api/conclusions/check", json={}).json()
    assert check["conclusions"]["applied"] == [] and check["verdict"] != "confirmed"
    assert len(_evictions(tmp_path)) == 2


def test_expired_visitor_entry_is_gone_when_read_by_id_or_acted_on(tmp_path):
    store = MemoryStore()
    app = _stand(tmp_path, store)
    visitor = _visitor(app)
    draft = _visitor_draft(visitor)
    _later(app, DAY + timedelta(minutes=1))
    assert TestClient(app).get(f"/v1/conclusions/{draft['id']}", headers=_h("op")).status_code == 404
    approve = visitor.post(f"/console/api/conclusions/{draft['id']}/approve", json={"expected_version": 1})
    assert approve.status_code == 404
    assert [r["case_id"] for r in _evictions(tmp_path)] == [draft["id"]]


def test_baseline_entries_never_expire(tmp_path):
    store = MemoryStore()
    app = _stand(tmp_path, store)
    base = _baseline(app)["id"]
    _later(app, timedelta(days=400))
    assert [i["id"] for i in _visitor(app).get("/console/api/conclusions").json()["items"]] == [base]
    assert _evictions(tmp_path) == []


def test_store_outage_during_the_sweep_does_not_break_reading_the_registry(tmp_path, monkeypatch):
    """Сбой хранилища при чистке не роняет чтение: запись остаётся и уходит при следующем обращении."""
    store = MemoryStore()
    app = _stand(tmp_path, store)
    visitor = _visitor(app)
    draft = _visitor_draft(visitor)["id"]
    _later(app, DAY * 2)
    delete, down = store.conclusion_delete, [True]

    def flaky(conclusion_id: str, expected_version: int) -> bool:
        if down[0]:
            raise OSError("store down")
        return delete(conclusion_id, expected_version)

    monkeypatch.setattr(store, "conclusion_delete", flaky)
    assert [i["id"] for i in visitor.get("/console/api/conclusions").json()["items"]] == [draft]
    down[0] = False
    assert visitor.get("/console/api/conclusions").json()["items"] == []
    assert _ids(store) == set() and {r["case_id"] for r in _evictions(tmp_path)} == {draft}


# --- срок из окружения ---------------------------------------------------------------------------------------------


def test_ttl_comes_from_the_environment(monkeypatch):
    assert ttl_hours() == 24.0
    monkeypatch.setenv(rollover_module.TTL_ENV, "0.5")
    assert ttl_hours() == 0.5
    assert create_app(console=True, store=MemoryStore()).state.registry_rollover.ttl == timedelta(minutes=30)


@pytest.mark.parametrize("raw", ["0", "-1", "721", "24h", "1e3", "nan", "inf", "２４", "٢٤", "24.0001", " . "])
def test_bad_ttl_stops_the_stand_from_starting(monkeypatch, capsys, raw):
    monkeypatch.setenv(rollover_module.TTL_ENV, raw)
    with pytest.raises(ValueError, match=rollover_module.TTL_ENV):
        create_app(console=True, store=MemoryStore())
    monkeypatch.setenv("MANDAT_STAND", "1")
    assert cli.main(["serve"]) == 2
    assert rollover_module.TTL_ENV in capsys.readouterr().err


# --- строгий режим и API без консоли ------------------------------------------------------------------------------


def _visitor_row(store: Store, ogrn: str, n: int, created: datetime) -> str:
    cid = f"cnc-{n:012x}"
    body = {
        "id": cid,
        "ogrn": ogrn,
        "status": "draft",
        "visitor": True,
        "created_at": created.isoformat(timespec="seconds"),
        "valid_until": "2027-01-01",
    }
    store.conclusion_put(cid, body, 0)
    return cid


def test_api_without_the_console_never_deletes_and_refuses_at_the_cap(tmp_path, monkeypatch):
    """Вне стенда чистки нет: даже помеченные записи не уходят ни по сроку, ни по пределу."""
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 3)
    store = MemoryStore()
    ogrn = _demo_client()["ogrn"]
    old = datetime.now(UTC) - timedelta(days=30)
    rows = {_visitor_row(store, ogrn, n, old) for n in range(3)}
    app = create_app(users=_users(), store=store, rate_per_min=0, journal_path=tmp_path / "j.jsonl")
    assert app.state.registry_rollover is None
    client = TestClient(app)
    assert client.post("/v1/conclusions", json=_api_body(), headers=_h("op")).status_code == 429
    listed = client.get(f"/v1/conclusions?ogrn={ogrn}", headers=_h("op")).json()["items"]
    assert {i["id"] for i in listed} == rows and _ids(store) == rows
    assert _evictions(tmp_path) == []


def test_protected_mode_keeps_every_entry_and_refuses_at_the_cap(tmp_path, monkeypatch):
    """Защищённый режим проверяется при каждом вытеснении, а не только при старте консоли."""
    monkeypatch.setattr(conclusion_api, "MAX_PER_OGRN", 2)
    store = MemoryStore()
    app = _stand(tmp_path, store)
    visitor = _visitor(app)
    drafts = {_visitor_draft(visitor)["id"], _visitor_draft(visitor)["id"]}
    monkeypatch.setattr(rollover_module, "protected", lambda: True)
    monkeypatch.setattr(app_module, "protected", lambda: True)
    _later(app, DAY * 30)
    full = visitor.post("/console/api/conclusions", json={"reading": "no_restriction", "basis": "x"})
    assert full.status_code == 429
    assert {i["id"] for i in visitor.get("/console/api/conclusions").json()["items"]} == drafts
    assert _ids(store) == drafts and _evictions(tmp_path) == []


def test_rollover_does_nothing_under_a_protected_environment(tmp_path, monkeypatch):
    store = MemoryStore()
    ogrn = "1027700132195"
    old = datetime.now(UTC) - timedelta(days=30)
    cids = {_visitor_row(store, ogrn, n, old) for n in range(3)}
    rollover = Rollover(store, tmp_path / "j.jsonl", DAY)
    monkeypatch.setenv("MANDAT_ENV", "pilot")
    rows = store.conclusion_list(ogrn)
    assert {cid for cid, _, _ in rollover.sweep(lambda: rows)} == cids
    assert rollover.room(rows, cap=3) is False
    assert rollover.make_room(rows, cap=3, for_conclusion="cnc-000000000099") is False
    assert {cid for cid, _, _ in store.conclusion_list(ogrn)} == cids
    assert not (tmp_path / "j.jsonl").exists()


def test_oldest_first_and_unreadable_moment_goes_first(tmp_path):
    store = MemoryStore()
    ogrn = "1027700132195"
    now = datetime.now(UTC)
    newer = _visitor_row(store, ogrn, 1, now - timedelta(hours=1))
    older = _visitor_row(store, ogrn, 2, now - timedelta(hours=2))
    broken = _visitor_row(store, ogrn, 3, now)
    body, version = store.conclusion_get(broken)
    store.conclusion_put(broken, {**body, "created_at": "не дата"}, version)
    rollover = Rollover(store, tmp_path / "j.jsonl", DAY)
    rows = store.conclusion_list(ogrn)
    assert rollover.make_room(rows, cap=2, for_conclusion="cnc-000000000099") is True
    assert {cid for cid, _, _ in store.conclusion_list(ogrn)} == {newer}
    records = [r for r in journal.read_journal(tmp_path / "j.jsonl")]
    assert [r["case_id"] for r in records] == [broken, older]
    assert records[0]["payload_hash"] == content_sha256({**body, "created_at": "не дата"})


def test_only_the_stand_rollover_deletes_conclusions():
    """Удаление заключения из хранилища зовёт только чистка стенда: в остальном коде реестр только дописывается."""
    callers = []
    for path in sorted((ROOT / "src" / "mandat").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "conclusion_delete" and isinstance(node.ctx, ast.Load):
                callers.append(path.relative_to(ROOT).as_posix())
    assert sorted(set(callers)) == ["src/mandat/api/sealing.py", "src/mandat/console/rollover.py"]


def _case_draft(actor: lifecycle.Actor, journal_path: Path | None) -> dict:
    return lifecycle.draft_from_case(
        ogrn=_demo_client()["ogrn"],
        charter_sha256="0" * 64,
        operation="PAYMENT_SIGN",
        source_case="case-1",
        proposals=[],
        origin="case",
        note="модель не подключена",
        previous=[],
        actor=actor,
        conclusion_id=lifecycle.new_id(),
        now=datetime.now(UTC),
        journal_path=journal_path,
    )


def test_case_draft_of_a_visitor_lawyer_is_marked_too(tmp_path):
    body = _case_draft(lifecycle.Actor("stand-abc-reviewer", "reviewer", "lawyer", visitor=True), tmp_path / "j.jsonl")
    [record] = journal.read_journal(tmp_path / "j.jsonl")
    assert body["visitor"] is True and record["details"]["visitor"] is True
    assert "visitor" not in _case_draft(lifecycle.Actor("ivanova", "reviewer", "lawyer"), None)


# --- чужие записи посетителей -------------------------------------------------------------------------------------


def test_a_session_sees_and_applies_only_its_own_entries_and_the_baseline(tmp_path):
    """Находка U-13: реестр стенда показывал каждой сессии основания других посетителей и применял их выводы в её
    проверке. Теперь сессия видит и применяет свои записи и базовые записи банка, а чужие для неё как будто нет."""
    app = _stand(tmp_path)
    base = _baseline(app)["id"]
    approve = {"expected_version": 1}
    assert TestClient(app).post(f"/v1/conclusions/{base}/approve", json=approve, headers=_h("rv")).status_code == 200
    first, second = _visitor(app), _visitor(app)
    secret = "основание первой сессии: порог прочитан в п. 7.4"
    mine = first.post("/console/api/conclusions", json={"reading": "threshold", "basis": secret}).json()["id"]
    assert first.post(f"/console/api/conclusions/{mine}/approve", json=approve).status_code == 200
    listed = second.get("/console/api/conclusions")
    assert secret not in listed.text and mine not in listed.text
    assert [item["id"] for item in listed.json()["items"]] == [base]
    assert {item["id"] for item in first.get("/console/api/conclusions").json()["items"]} == {base, mine}
    applied = second.post("/console/api/conclusions/check", json={}).json()["conclusions"]["applied"]
    assert [row["id"] for row in applied] == [base]
    own = first.post("/console/api/conclusions/check", json={}).json()["conclusions"]["applied"]
    assert mine in {row["id"] for row in own}
    revoke = {"expected_version": 2, "reason": "чужая запись"}
    assert second.post(f"/console/api/conclusions/{mine}/revoke", json=revoke).status_code == 404
    # Учётная запись банка видит весь реестр, как и раньше.
    everything = TestClient(app).get(f"/v1/conclusions?ogrn={_demo_client()['ogrn']}", headers=_h("rv")).json()
    assert {item["id"] for item in everything["items"]} == {base, mine}
