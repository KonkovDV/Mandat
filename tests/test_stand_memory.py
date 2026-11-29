"""Память стенда ограничена: сессии уходят вместе с кейсами, хранилище в памяти держит предел и срок.

Находки U-02 и U-12 аудита: отчёты и документы закончившихся сессий консоли оставались в памяти навсегда, общий предел
отчётов в памяти был только на владельца, а один адрес новыми сессиями вытеснял сессии других посетителей.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mandat.api.app import create_app
from mandat.api.sealing import SealedStore, Sealer
from mandat.api.storage import MemoryStore, RedisStore, SQLiteStore, Store
from mandat.audit import journal
from mandat.console import routes
from mandat.console import sessions as sessions_module
from mandat.console.sessions import Sessions
from mandat.eval import synth

REPORT = {"case_id": "x", "verdict": "needs_review"}


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    for name in ("MANDAT_ENV", "MANDAT_STAND", "MANDAT_API_USERS", "MANDAT_API_JOURNAL", "MANDAT_LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


def _commit(store: Store, case_id: str, *, owner: str = "op", now: float | None = None) -> None:
    store.stage(case_id, {**REPORT, "case_id": case_id}, owner, "a-" + case_id, None, now=now)
    assert store.commit(case_id, "a-" + case_id, 1000, now=now)
    if store.review_get(case_id) is None:
        store.review_put(case_id, {"state": "queued", "case_id": case_id}, 0)


# --- хранилище ------------------------------------------------------------------------------------------------------


@pytest.fixture(params=["memory", "sqlite", "redis", "sealed"])
def store(request, tmp_path) -> Store:
    if request.param == "memory":
        return MemoryStore()
    if request.param == "sqlite":
        return SQLiteStore(tmp_path / "api.db")
    if request.param == "sealed":
        return SealedStore(MemoryStore(), Sealer("store-key-" + "s" * 32))
    redis: RedisStore = request.getfixturevalue("redis_store")
    return redis


def test_forget_removes_the_report_its_pending_record_and_its_review(store):
    _commit(store, "case-a")
    _commit(store, "case-b")
    store.stage("case-a", {**REPORT, "case_id": "case-a"}, "op", "retry", None)
    assert store.forget("case-a") is True
    assert store.get("case-a") is None and store.pending("case-a") is None and store.review_get("case-a") is None
    assert [cid for cid, _, _ in store.review_list()] == ["case-b"] and store.get("case-b") is not None
    assert store.forget("case-a") is False


def test_memory_store_drops_reports_older_than_the_ttl_with_their_reviews():
    store = MemoryStore(ttl_seconds=60)
    _commit(store, "old", now=1000.0)
    _commit(store, "new", now=1050.0)
    assert store.trim(now=1059.0) == []
    assert store.trim(now=1061.0) == [("old", "ttl")]
    assert store.get("old") is None and store.review_get("old") is None and store.get("new") is not None


def test_memory_store_keeps_at_most_max_total_reports_oldest_first():
    store = MemoryStore(max_total=3)
    for n in range(5):
        _commit(store, f"case-{n}")
    assert store.trim() == [("case-0", "cap"), ("case-1", "cap")]
    assert [cid for cid, _, _ in store.review_list()] == ["case-2", "case-3", "case-4"]
    # Перезапись кейса делает его самым свежим: следующим уходит другой.
    _commit(store, "case-2")
    _commit(store, "case-5")
    assert store.trim() == [("case-3", "cap")]


def test_memory_store_limits_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("MANDAT_MEMORY_STORE_MAX_REPORTS", "7")
    monkeypatch.setenv("MANDAT_MEMORY_STORE_TTL_HOURS", "0.5")
    store = MemoryStore()
    assert (store.max_total, store.ttl) == (7, 1800.0)
    monkeypatch.setenv("MANDAT_MEMORY_STORE_MAX_REPORTS", "много")
    assert MemoryStore().max_total == 2000


def test_api_journals_every_report_the_memory_limit_evicts(tmp_path):
    client = TestClient(
        create_app(token="t" * 40, store=MemoryStore(max_total=2), rate_per_min=0, journal_path=tmp_path / "j.jsonl")
    )
    auth = {"Authorization": "Bearer " + "t" * 40}
    manifest = synth.build("ok", 1).inline_manifest()
    ids = []
    for n in range(3):
        answer = client.post("/v1/cases", json={**manifest, "case_id": f"mem-{n}"}, headers=auth)
        assert answer.status_code == 200, answer.text
        ids.append(answer.json()["case_id"])
    assert client.get(f"/v1/cases/{ids[0]}", headers=auth).status_code == 404
    assert client.get(f"/v1/cases/{ids[2]}", headers=auth).status_code == 200
    records = [r for r in journal.read_journal(tmp_path / "j.jsonl") if r["action"] == "evict_case"]
    assert [(r["case_id"], r["details"]["cause"], r["actor"]) for r in records] == [(ids[0], "cap", "memory-store")]


# --- сессии консоли ---------------------------------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def test_stored_cases_and_uploads_have_a_global_cap():
    sessions = Sessions(max_stored_cases=3, max_uploads=1)
    first, second = sessions.create("10.0.0.1"), sessions.create("10.0.0.2")
    assert sessions.remember(first, "c1", "1", {"manifest": {"a": 1}}) == []
    assert sessions.remember(second, "c2", "2", {"manifest": {"b": 2}}) == []
    assert first.sources["c1"] == {}, "вторая загрузка вытесняет документы первой, отчёт остаётся"
    assert sessions.remember(second, "c3", "3", {"demo": "01_ok"}) == []
    assert sessions.remember(second, "c4", "4", {"demo": "01_ok"}) == ["c1"]
    assert first.case_ids() == [] and second.case_ids() == ["c4", "c3", "c2"]


def test_session_list_overflow_is_reported_for_deletion(monkeypatch):
    monkeypatch.setattr(sessions_module, "MAX_CASES", 2)
    sessions = Sessions()
    session = sessions.create()
    assert sessions.remember(session, "c1", "1", {}) == []
    assert sessions.remember(session, "c2", "2", {}) == []
    assert sessions.remember(session, "c3", "3", {}) == ["c1"]
    assert sessions.remember(session, "c2", "2", {}) == [], "повтор кейса поднимает его наверх, ничего не теряя"


def test_expired_and_evicted_sessions_reach_the_drop_hook():
    clock = Clock()
    sessions = Sessions(max_sessions=2, clock=clock)
    gone: list[str] = []
    sessions.on_drop = lambda session: gone.append(session.tag)
    old, kept = sessions.create("a"), sessions.create("b")
    third = sessions.create("c")
    assert gone == [old.tag] and len(sessions) == 2
    clock.now += sessions_module.IDLE_SECONDS + 1
    assert sessions.get(third.sid) is None
    assert sorted(gone[1:]) == sorted([kept.tag, third.tag]) and len(sessions) == 0


def test_periodic_sweep_runs_on_any_lookup():
    clock = Clock()
    sessions = Sessions(clock=clock)
    gone: list[str] = []
    sessions.on_drop = lambda session: gone.append(session.tag)
    idle = sessions.create()
    clock.now += sessions_module.IDLE_SECONDS + sessions_module.SWEEP_SECONDS
    assert sessions.get(None) is None and gone == [idle.tag]


def test_one_address_does_not_evict_other_visitors():
    sessions = Sessions(max_sessions=4, per_client=2)
    guest = sessions.create("198.51.100.7")
    flood = [sessions.create("203.0.113.9") for _ in range(6)]
    alive = {s.sid for s in flood if sessions.get(s.sid) is not None}
    assert alive == {flood[-2].sid, flood[-1].sid} and sessions.get(guest.sid) is not None
    second = sessions.create("192.0.2.1")
    third = sessions.create("192.0.2.2")
    assert sessions.get(guest.sid) is not None, "при полном стенде уходит сессия самого тяжёлого адреса"
    assert sessions.get(second.sid) is not None and sessions.get(third.sid) is not None
    assert len(sessions) == 4


def test_hourly_quota_per_address():
    clock = Clock()
    sessions = Sessions(clock=clock)
    assert [sessions.spend("10.0.0.1", "drafts", 2) for _ in range(3)] == [True, True, False]
    assert sessions.spend("10.0.0.2", "drafts", 2) is True
    clock.now += sessions_module.QUOTA_WINDOW_SECONDS
    assert sessions.spend("10.0.0.1", "drafts", 2) is True


# --- консоль целиком ------------------------------------------------------------------------------------------


def _stand(tmp_path: Path):
    return create_app(console=True, store=MemoryStore(), rate_per_min=0, journal_path=tmp_path / "j.jsonl")


def _visitor(app) -> TestClient:
    client = TestClient(app)
    assert client.post("/console/api/session", json={}).status_code == 200
    return client


def _check(client: TestClient) -> str:
    reply = client.post("/console/api/check", json={"demo": "09_charter_limit"})
    assert reply.status_code == 200, reply.text
    return str(reply.json()["case_id"])


def test_ended_session_takes_its_reports_and_reviews_along(tmp_path):
    app = _stand(tmp_path)
    store = app.state.registry_rollover.store
    visitor, other = _visitor(app), _visitor(app)
    mine, theirs = _check(visitor), _check(other)
    assert store.get(mine) is not None and store.review_get(mine) is not None
    sessions = app.state.console_sessions
    session = sessions.get(visitor.cookies.get("mandat_console"))
    session.seen -= sessions_module.IDLE_SECONDS + 1
    sessions.sweep()
    assert store.get(mine) is None and store.review_get(mine) is None
    assert store.get(theirs) is not None
    [record] = [r for r in journal.read_journal(tmp_path / "j.jsonl") if r["action"] == "evict_case"]
    assert (record["case_id"], record["details"]["cause"], record["actor"]) == (mine, "session", "stand-sessions")
    assert visitor.get(f"/console/api/report/{mine}").status_code == 401


def test_case_that_leaves_the_session_list_leaves_the_store(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions_module, "MAX_CASES", 2)
    app = _stand(tmp_path)
    store = app.state.registry_rollover.store
    visitor = _visitor(app)
    first = _check(visitor)
    _check(visitor)
    third = _check(visitor)
    assert store.get(first) is None and store.get(third) is not None
    causes = [r["details"]["cause"] for r in journal.read_journal(tmp_path / "j.jsonl") if r["action"] == "evict_case"]
    assert causes == ["dropped"]


def test_address_quotas_for_drafts_and_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "DRAFTS_PER_CLIENT_HOUR", 1)
    monkeypatch.setattr(routes, "DBO_PER_CLIENT_HOUR", 1)
    app = _stand(tmp_path)
    first, second = _visitor(app), _visitor(app)
    body = {"reading": "no_restriction", "basis": "устав прочитан"}
    assert first.post("/console/api/conclusions", json=body).status_code == 200
    refused = second.post("/console/api/conclusions", json=body)
    assert refused.status_code == 429 and "с одного адреса" in refused.json()["detail"]
    assert first.post("/console/api/dbo/issue", json={}).status_code == 200
    assert second.post("/console/api/dbo/issue", json={}).status_code == 429
