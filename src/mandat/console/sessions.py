"""Сессии браузера консоли и их демо-учётные записи.

У каждой сессии три учётные записи API с ограниченными ролями: ``operator`` создаёт кейсы, ``reviewer`` со
специализацией ``lawyer`` разбирает их, ``dbo`` запрашивает допуск операции для получателя стенда. Ролей ``admin``
и ``auditor`` у сессии нет: удалить кейс или прочитать чужой нельзя. Токены случайные, хранятся на сервере
хешем и в браузер не уходят: браузер держит только номер сессии в cookie с HttpOnly и SameSite=Strict.

Имя учётной записи несёт метку сессии, поэтому владение кейсом в API разводит сессии: кейс одной сессии другой
отвечает 404. Число сессий, их срок и число кейсов ограничены: стенд открыт без входа.

Память стенда ограничена и тоже чистится. Сессия, которая закончилась или вытеснена, уходит вместе со своими кейсами:
``on_drop`` получает её, и консоль удаляет её отчёты и разборы из хранилища API. Кейс, который вышел из списка
сессии, удаляется сразу. На все сессии вместе хранится не больше ``MAX_STORED_CASES`` кейсов и ``MAX_UPLOADS``
загруженных пакетов документов: сверх них первым уходит самый старый. Одному адресу — не больше
``MAX_SESSIONS_PER_CLIENT`` сессий: при полном стенде первой уходит сессия адреса, у которого их больше всех, поэтому
один адрес не вытесняет сессии других посетителей. Черновики заключений и удостоверения ограничены и на сессию, и на
адрес за час (``spend``).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mandat.api.principals import Directory, Principal, UserEntry, hash_token

# Получатель удостоверений стенда: для него выпускает демо-издатель и только его принимает учётная запись dbo.
AUDIENCE = "stand-dbo-msb"
REVIEWER_SPECIALIZATION = "lawyer"
SESSION_ROLES = ("operator", "reviewer", "dbo")
MAX_SESSIONS = 300
MAX_SESSIONS_PER_CLIENT = 20
IDLE_SECONDS = 2 * 3600
LIFETIME_SECONDS = 8 * 3600
MAX_CASES = 30
# На все сессии вместе: кейсов в хранилище API и пакетов загруженных документов в памяти (каждый — до 512 КБ).
MAX_STORED_CASES = 1500
MAX_UPLOADS = 100
# Как часто уходят закончившиеся сессии, даже если к ним никто не обращается.
SWEEP_SECONDS = 60.0
# Окно квот адреса (``spend``) и сколько адресов в нём помнится.
QUOTA_WINDOW_SECONDS = 3600.0
MAX_TRACKED_CLIENTS = 10_000
# Номер сессии в cookie: 43 знака base64url. Иное значение — не номер, а мусор, и в словарь не идёт.
SESSION_ID_CHARS = 43


@dataclass
class DboState:
    """Удостоверение сессии для вкладки «ДБО»: на какой кейс, сумму и одноразовый nonce выпущено."""

    credential: dict[str, Any]
    nonce: str
    index: int
    case_id: str
    amount_rub: int
    organization_inn: str
    representative_inn: str
    operation: str
    operation_date: str
    suspended: bool = False
    # Платёж по удостоверению уже получил допуск: только после него сценарий «повтор» показывает второй запрос.
    admitted: bool = False


@dataclass
class Session:
    sid: str
    tag: str
    tokens: dict[str, str]
    created: float
    seen: float
    cases: list[dict[str, str]] = field(default_factory=list)
    # Документы последней загрузки: консультант строит по ним кейс заново. Демо-кейс хранится одним именем.
    sources: dict[str, Any] = field(default_factory=dict)
    dbo: DboState | None = None
    issued: int = 0
    drafts: int = 0
    # Адрес клиента, который открыл сессию: по нему считаются сессии и квоты адреса.
    client: str = "unknown"
    # Неудачи модели по содержанию подряд (ответ не JSON, ни одного факта через шлюз, ответ позже срока) и пауза
    # модели для этой сессии: устав, который сам портит ответы, не выключает модель другим посетителям.
    model_strikes: int = 0
    model_paused_until: float = 0.0

    def principal_name(self, role: str) -> str:
        return f"stand-{self.tag}-{role}"

    def token(self, role: str) -> str:
        return self.tokens[role]

    def remember(self, case_id: str, title: str, source: Any) -> list[str]:
        """Кейс сессии: новые сверху, не больше ``MAX_CASES``; источник — для консультанта.

        Возвращает кейсы, которые вышли из списка: их отчёты больше никто не откроет, и консоль их удаляет.
        """
        self.cases = [c for c in self.cases if c["case_id"] != case_id]
        self.cases.insert(0, {"case_id": case_id, "title": title[:200]})
        dropped = [c["case_id"] for c in self.cases[MAX_CASES:]]
        del self.cases[MAX_CASES:]
        self.sources[case_id] = source
        for stale in [k for k in self.sources if k not in {c["case_id"] for c in self.cases}]:
            del self.sources[stale]
        return dropped

    def drop_case(self, case_id: str) -> None:
        self.cases = [c for c in self.cases if c["case_id"] != case_id]
        self.sources.pop(case_id, None)

    def case_ids(self) -> list[str]:
        return [c["case_id"] for c in self.cases]

    def owns(self, case_id: str) -> bool:
        return any(c["case_id"] == case_id for c in self.cases)


class Sessions:
    """Сессии консоли в памяти процесса. Стенд работает одним воркером: сессии не делятся между процессами."""

    def __init__(
        self,
        *,
        max_sessions: int = MAX_SESSIONS,
        idle_seconds: float = IDLE_SECONDS,
        lifetime_seconds: float = LIFETIME_SECONDS,
        clock: Callable[[], float] = time.time,
        per_client: int = MAX_SESSIONS_PER_CLIENT,
        max_stored_cases: int = MAX_STORED_CASES,
        max_uploads: int = MAX_UPLOADS,
    ) -> None:
        self.max_sessions, self.idle, self.lifetime, self.clock = max_sessions, idle_seconds, lifetime_seconds, clock
        self.per_client, self.max_stored_cases, self.max_uploads = per_client, max_stored_cases, max_uploads
        self._by_sid: OrderedDict[str, Session] = OrderedDict()
        self._by_token: dict[str, tuple[Principal, str]] = {}
        # Кейсы и загрузки всех сессий в порядке записи: номер кейса → номер сессии.
        self._cases: OrderedDict[str, str] = OrderedDict()
        self._uploads: OrderedDict[str, str] = OrderedDict()
        self._quotas: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self._swept = clock()
        self._lock = threading.Lock()
        # Сессия ушла (срок, вытеснение): консоль удаляет её кейсы из хранилища API. Зовётся вне блокировки.
        self.on_drop: Callable[[Session], None] | None = None

    def _alive(self, session: Session, now: float) -> bool:
        return now - session.seen < self.idle and now - session.created < self.lifetime

    def _drop(self, sid: str, gone: list[Session]) -> None:
        session = self._by_sid.pop(sid, None)
        if session is not None:
            for token in session.tokens.values():
                self._by_token.pop(hash_token(token), None)
            for case_id in session.case_ids():
                self._cases.pop(case_id, None)
                self._uploads.pop(case_id, None)
            gone.append(session)

    def _sweep(self, now: float, gone: list[Session]) -> None:
        for sid in [sid for sid, s in self._by_sid.items() if not self._alive(s, now)]:
            self._drop(sid, gone)
        self._swept = now

    def _notify(self, gone: list[Session]) -> None:
        if self.on_drop is not None:
            for session in gone:
                self.on_drop(session)

    def sweep(self) -> int:
        """Убрать закончившиеся сессии вместе с их кейсами. Возвращает, сколько ушло."""
        gone: list[Session] = []
        with self._lock:
            self._sweep(self.clock(), gone)
        self._notify(gone)
        return len(gone)

    def _victim(self, client: str) -> str:
        """Кого вытеснить при полном стенде: самую давнюю сессию адреса, у которого сессий больше всех.

        Свой адрес с полной квотой уступает свою же сессию: один адрес не вытесняет сессии других посетителей.
        """
        counts: dict[str, int] = {}
        for other in self._by_sid.values():
            counts[other.client] = counts.get(other.client, 0) + 1
        if counts.get(client, 0) >= self.per_client:
            heaviest = client
        else:
            heaviest = max(counts, key=lambda c: (counts[c], c == client))
        return next(sid for sid, other in self._by_sid.items() if other.client == heaviest)

    def create(self, client: str = "unknown") -> Session:
        now = self.clock()
        gone: list[Session] = []
        with self._lock:
            self._sweep(now, gone)
            while self._by_sid and (
                len(self._by_sid) >= self.max_sessions
                or sum(other.client == client for other in self._by_sid.values()) >= self.per_client
            ):
                self._drop(self._victim(client), gone)
            tag = secrets.token_hex(5)
            session = Session(
                sid=secrets.token_urlsafe(32),
                tag=tag,
                tokens={role: secrets.token_urlsafe(32) for role in SESSION_ROLES},
                created=now,
                seen=now,
                client=client,
            )
            self._by_sid[session.sid] = session
            for role, token in session.tokens.items():
                self._by_token[hash_token(token)] = (self._principal(session, role), session.sid)
        self._notify(gone)
        return session

    def remember(self, session: Session, case_id: str, title: str, source: Any) -> list[str]:
        """Кейс в список сессии. Возвращает кейсы, которые больше не хранятся: вышли из списка сессии или
        вытеснены пределом ``max_stored_cases``. Загрузка сверх ``max_uploads`` теряет документы: консультант по
        ней отвечает без устава, а отчёт остаётся."""
        with self._lock:
            dropped = session.remember(case_id, title, source)
            for old in dropped:
                self._cases.pop(old, None)
                self._uploads.pop(old, None)
            self._cases.pop(case_id, None)
            self._cases[case_id] = session.sid
            self._uploads.pop(case_id, None)
            if isinstance(source, dict) and "manifest" in source:
                self._uploads[case_id] = session.sid
            while len(self._cases) > self.max_stored_cases:
                old, sid = self._cases.popitem(last=False)
                self._uploads.pop(old, None)
                owner = self._by_sid.get(sid)
                if owner is not None:
                    owner.drop_case(old)
                dropped.append(old)
            while len(self._uploads) > self.max_uploads:
                old, sid = self._uploads.popitem(last=False)
                owner = self._by_sid.get(sid)
                if owner is not None and old in owner.sources:
                    owner.sources[old] = {}
            return dropped

    def spend(self, client: str, kind: str, limit: int) -> bool:
        """Квота адреса за час (черновики заключений, удостоверения ДБО): False — квота выбрана, действие не учтено."""
        now = self.clock()
        with self._lock:
            window = self._quotas.pop((client, kind), None) or deque()
            while window and now - window[0] >= QUOTA_WINDOW_SECONDS:
                window.popleft()
            self._quotas[(client, kind)] = window
            while len(self._quotas) > MAX_TRACKED_CLIENTS:
                self._quotas.popitem(last=False)
            if len(window) >= limit:
                return False
            window.append(now)
            return True

    @staticmethod
    def _principal(session: Session, role: str) -> Principal:
        """Учётная запись сессии. Пометка ``visitor``: её черновики заключений реестр стенда держит временно."""
        tag = session.tag
        if role == "reviewer":
            return Principal(session.principal_name(role), role, REVIEWER_SPECIALIZATION, visitor=True, session=tag)
        if role == "dbo":
            return Principal(session.principal_name(role), role, None, (AUDIENCE,), visitor=True, session=tag)
        return Principal(session.principal_name(role), role, visitor=True, session=tag)

    def get(self, sid: str | None) -> Session | None:
        """Сессия по номеру из cookie; обращение продлевает её до ``idle``, но не дольше ``lifetime``.

        Раз в ``SWEEP_SECONDS`` любое обращение заодно убирает все закончившиеся сессии с их кейсами.
        """
        now = self.clock()
        gone: list[Session] = []
        try:
            with self._lock:
                if now - self._swept >= SWEEP_SECONDS:
                    self._sweep(now, gone)
                if not sid or len(sid) != SESSION_ID_CHARS:
                    return None
                found = next((s for key, s in self._by_sid.items() if hmac.compare_digest(key, sid)), None)
                if found is None:
                    return None
                if not self._alive(found, now):
                    self._drop(found.sid, gone)
                    return None
                found.seen = now
                self._by_sid.move_to_end(found.sid)
                return found
        finally:
            self._notify(gone)

    def principal(self, token: str) -> Principal | None:
        """Учётная запись по токену. Токен истёкшей или вытесненной сессии не действует."""
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = self.clock()
        with self._lock:
            found = self._by_token.get(digest)
            if found is None:
                return None
            principal, sid = found
            session = self._by_sid.get(sid)
            if session is None or not self._alive(session, now):
                return None
            return principal

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_sid)


class StandDirectory(Directory):
    """Каталог учётных записей стенда: сессии консоли и пользователи из ``MANDAT_API_USERS``.

    Общий токен ``MANDAT_API_TOKEN`` (роль admin) на стенде не действует: консоль открыта без входа, и
    безымянного администратора рядом с ней быть не должно. Режим всегда многопользовательский: ``case_id``
    выдаёт сервер, кейс видит только создавшая его учётная запись.
    """

    def __init__(self, users: tuple[UserEntry, ...], sessions: Sessions, *, reload_path: Path | None = None) -> None:
        super().__init__(users, "", reload_path=reload_path)
        self._had_users = True
        self.legacy_token = ""
        self.sessions = sessions

    @property
    def configured(self) -> bool:
        return True

    def find(self, token: str) -> Principal | None:
        return self.sessions.principal(token) or super().find(token)
