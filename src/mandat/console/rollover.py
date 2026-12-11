"""Реестр заключений стенда очищается сам: записи посетителей в нём временные.

Реестр демо-клиента общий у всех сессий консоли, а консоль открыта без входа. Предел реестра — ``MAX_PER_OGRN``
записей на организацию (``api/conclusions.py``). На стенде он не превращается в отказ до перезапуска службы:

* запись посетителя — черновик учётной записи сессии консоли с пометкой ``visitor`` (``review/conclusions.py``) —
  живёт ``MANDAT_STAND_REGISTRY_TTL_HOURS`` часов, по умолчанию 24, и уходит при следующем обращении к реестру;
* при полном реестре новый черновик посетителя вытесняет самый старый черновик своей же сессии: чужие записи
  посетитель не вытесняет, и черновик, который показывают эксперту или коллеге, не пропадает из-за чужих черновиков.
  Если своих записей в реестре нет, черновик получает 429, пока место не освободит срок хранения. Запись учётной
  записи банка (не посетителя) место получает за счёт самой старой записи любого посетителя.

Запись без пометки — базовая: её пишут учётные записи ``MANDAT_API_USERS``, и чистка её не трогает. Если реестр
полон базовыми записями, черновик получает 429, как раньше.

Каждое вытеснение сначала ложится в журнал аудита (``conclusion_evict``: номер, версия, отпечаток вывода и
причина, без ПДн), затем запись удаляется по ожидаемой версии. Сбой журнала — запись остаётся. Изменения реестра
на стенде идут под одной блокировкой процесса (стенд работает одним воркером): предел не превышается, а версия
между записью в журнал и удалением не меняется.

В pilot и prod консоли нет, а чистка ещё и сама проверяет режим: в защищённом режиме она ничего не удаляет и места
не освобождает. История заключений банка хранится целиком (docs/CONCLUSIONS.md).
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from mandat.api.storage import Store
from mandat.domain.conclusion import ID as CONCLUSION_ID
from mandat.review import conclusions as lifecycle
from mandat.services.env_policy import protected

TTL_ENV = "MANDAT_STAND_REGISTRY_TTL_HOURS"
DEFAULT_TTL_HOURS = 24.0
MAX_TTL_HOURS = 720.0
_HOURS = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,3})?")
ACTOR = "stand-rollover"
REASONS = {
    "ttl": "запись посетителя стенда старше срока хранения",
    "cap": "реестр организации полон: место новой записи уступила самая старая запись посетителя той же сессии",
}
Row = tuple[str, dict[str, Any], int]
log = logging.getLogger("mandat.api")
_EPOCH = datetime.min.replace(tzinfo=UTC)


def ttl_hours() -> float:
    """Срок записи посетителя в часах: ``MANDAT_STAND_REGISTRY_TTL_HOURS`` или 24. Неверное — ``ValueError``."""
    raw = os.environ.get(TTL_ENV, "").strip()
    if not raw:
        return DEFAULT_TTL_HOURS
    value = float(raw) if _HOURS.fullmatch(raw) else 0.0
    if not 0 < value <= MAX_TTL_HOURS:
        raise ValueError(f"{TTL_ENV}: число часов больше 0 и не больше {MAX_TTL_HOURS:g}, например 24 или 0.5")
    return value


def visitor(body: Mapping[str, Any]) -> bool:
    """Запись посетителя: пометку ставит сервер по учётной записи сессии консоли, запрос её не задаёт."""
    return body.get("visitor") is True


def _moment(raw: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None
    return moment if moment is not None and moment.tzinfo is not None else None


def created_at(body: Mapping[str, Any]) -> datetime:
    """Момент записи: ``visitor_since`` до микросекунды, иначе ``created_at``. Нечитаемый — самый ранний: такая
    запись посетителя уходит первой."""
    return _moment(body.get("visitor_since")) or _moment(body.get("created_at")) or _EPOCH


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Rollover:
    """Чистка реестра одного процесса стенда: хранилище API, журнал аудита, срок записи и общая блокировка."""

    store: Store
    journal_path: Path | None
    ttl: timedelta
    clock: Callable[[], datetime] = _now
    lock: threading.RLock = field(default_factory=threading.RLock)

    @classmethod
    def from_env(cls, store: Store, journal_path: Path | None) -> Rollover:
        return cls(store, journal_path, timedelta(hours=ttl_hours()))

    @property
    def hours(self) -> float:
        return self.ttl.total_seconds() / 3600

    def expired(self, body: Mapping[str, Any], now: datetime | None = None) -> bool:
        """Запись посетителя старше срока. Базовая запись не истекает никогда."""
        return visitor(body) and (now or self.clock()) - created_at(body) > self.ttl

    def sweep(self, read: Callable[[], Sequence[Row]]) -> list[Row]:
        """Записи организации после чистки: записи посетителей старше срока уходят из реестра.

        ``read`` читает записи организации из хранилища. Если есть что убрать, записи перечитываются под
        блокировкой: другой запрос мог уже убрать их сам. Сбой журнала или хранилища не роняет чтение реестра:
        запись остаётся до следующего обращения.
        """
        rows = list(read())
        if protected() or not any(self.expired(body) for _, body, _ in rows):
            return rows
        kept: list[Row] = []
        with self.lock:
            now = self.clock()
            for row in read():
                if not self.expired(row[1], now):
                    kept.append(row)
                    continue
                try:
                    gone = self._evict(row, "ttl", {"ttl_hours": self.hours})
                except Exception as exc:  # noqa: BLE001 — журнал или хранилище недоступны: чтение реестра идёт дальше
                    log.warning("conclusion_evict_failed id=%s error=%s", _id(row[0]), type(exc).__name__)
                    gone = False
                if not gone:
                    kept.append(row)
        return kept

    @staticmethod
    def _yields(body: Mapping[str, Any], session: str | None) -> bool:
        """Может ли запись уступить место новой: запись посетителя, а для посетителя — только своей сессии."""
        if not visitor(body):
            return False
        return session is None or body.get("visitor_session") == session

    def room(self, rows: Sequence[Row], *, cap: int, session: str | None = None) -> bool:
        """Хватит ли места одной новой записи, если вытеснить записи посетителей. Только чтение.

        ``session`` — сессия консоли автора-посетителя: ему место уступают только записи его сессии.
        """
        extra = len(rows) + 1 - cap
        return extra <= 0 or (not protected() and sum(self._yields(body, session) for _, body, _ in rows) >= extra)

    def make_room(self, rows: Sequence[Row], *, cap: int, for_conclusion: str, session: str | None = None) -> bool:
        """Освободить место одной новой записи: уходят самые старые записи посетителей. Зовётся под ``lock``.

        Для автора-посетителя (``session``) уходят только записи его же сессии: чужой черновик он не вытесняет.
        False — места нет: реестр полон базовыми и чужими записями или режим защищённый. Сбой журнала —
        исключение, и запись остаётся: вытеснения без записи в журнале не бывает.
        """
        extra = len(rows) + 1 - cap
        if extra <= 0:
            return True
        if protected():
            return False
        oldest = sorted(
            (row for row in rows if self._yields(row[1], session)), key=lambda row: (created_at(row[1]), row[0])
        )
        if len(oldest) < extra:
            return False
        freed = 0
        for row in oldest:
            if freed == extra:
                break
            if self._evict(row, "cap", {"cap": cap, "for_conclusion": for_conclusion}):
                freed += 1
        return freed == extra

    def _evict(self, row: Row, reason: str, details: dict[str, Any]) -> bool:
        """Сначала журнал, потом удаление по версии. True — запись удалена."""
        cid, body, version = row
        if self.journal_path is not None:
            lifecycle.record_evict(
                self.journal_path,
                cid,
                body,
                version,
                actor=ACTOR,
                reason=REASONS[reason],
                details={"reason": reason, "via": "stand", **details},
            )
        else:
            log.warning("conclusion_evicted id=%s reason=%s journal=none", _id(cid), reason)
        gone = self.store.conclusion_delete(cid, version)
        if not gone:
            log.warning("conclusion_evict_skipped id=%s version=%s", _id(cid), version)
        return gone


def _id(conclusion_id: str) -> str:
    """Номер записи для журнала сервера: подменённая запись хранилища не пишет туда свой текст."""
    return conclusion_id if CONCLUSION_ID.fullmatch(conclusion_id) else "<не номер заключения>"
