"""Порты к внешним системам банка и их заглушки для MVP.

В пилоте заглушки меняются на адаптеры банка (реестр МЧД через узел распределённого
реестра или оператора, ЕГРЮЛ через СМЭВ, проверка КЭП через сертифицированные СКЗИ,
ЕФРСБ и реестр нотариальных действий ЕИС нотариата), ядро при этом не меняется.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol

from mandat.domain.identifiers import normalize_poa_number
from mandat.domain.model import EgrulSnapshot, PowerOfAttorney


class RegistryStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"


class SignatureStatus(StrEnum):
    VERIFIED = "verified"
    INVALID = "invalid"
    NOT_VERIFIED = "not_verified"


@dataclass(frozen=True)
class SignatureResult:
    status: SignatureStatus
    detail: str


@dataclass(frozen=True)
class RegistryObservation:
    """Один ответ реестра МЧД по номеру: статус, дата события (отмены, истечения) и момент запроса.

    Дату события и момент запроса реестр может не сообщить: тогда они ``None`` и не выдумываются.
    """

    number: str
    status: RegistryStatus
    event_date: date | None = None
    observed_at: datetime | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {
            "number": self.number,
            "status": self.status.value,
            "event_date": self.event_date.isoformat() if self.event_date else None,
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
        }


class PoaRegistryPort(Protocol):
    name: str

    def status(self, number: str) -> RegistryStatus: ...


class PoaRegistryQueryPort(PoaRegistryPort, Protocol):
    """Реестр, который ищет МЧД по номеру, ИНН доверителя и ИНН представителя (ФНС с 01.03.2026)."""

    def observe(
        self, number: str, principal_inn: str | None = None, representative_inn: str | None = None
    ) -> RegistryObservation: ...


class SignaturePort(Protocol):
    name: str

    def verify(self, poa: PowerOfAttorney) -> SignatureResult: ...


class FixtureRegistry:
    """Статусы из манифеста кейса. Нет записи — реестр «недоступен», а не «действует»."""

    name = "fixture-registry"
    is_stub = True

    def __init__(self, statuses: dict[str, str | dict[str, str]]):
        self._statuses = {normalize_poa_number(k) or "": v for k, v in statuses.items()}
        self.queries: list[tuple[str, str | None, str | None]] = []

    def observe(
        self, number: str, principal_inn: str | None = None, representative_inn: str | None = None
    ) -> RegistryObservation:
        """Запрос, как к реестру ФНС с 01.03.2026: номер, ИНН доверителя, ИНН представителя.

        Фикстура отвечает по номеру; если в записи указаны ``principal_inn`` или ``representative_inn``
        и они расходятся с запросом, реестр, как и ФНС, доверенность не находит («недоступен»).
        """
        self.queries.append((number, principal_inn, representative_inn))
        raw = self._statuses.get(normalize_poa_number(number) or "")
        if isinstance(raw, dict) and any(
            raw.get(k) and asked and raw.get(k) != asked
            for k, asked in (("principal_inn", principal_inn), ("representative_inn", representative_inn))
        ):
            return RegistryObservation(number, RegistryStatus.UNAVAILABLE)
        entry = raw if isinstance(raw, dict) else {"status": raw} if raw is not None else {}
        try:
            status = RegistryStatus(entry.get("status") or "")
        except ValueError:
            return RegistryObservation(number, RegistryStatus.UNAVAILABLE)
        event = entry.get("event_date")
        observed = entry.get("observed_at")
        return RegistryObservation(
            number,
            status,
            date.fromisoformat(event) if event else None,
            datetime.fromisoformat(observed) if observed else None,
        )

    def status(self, number: str) -> RegistryStatus:
        return self.observe(number).status


class NotConnectedSignature:
    """ГОСТ-проверка КЭП в MVP не подключена: честный статус «не проверено»."""

    name = "signature-not-connected"
    is_stub = True

    def verify(self, poa: PowerOfAttorney) -> SignatureResult:
        return SignatureResult(
            SignatureStatus.NOT_VERIFIED,
            "проверка КЭП не подключена: в пилоте — через сертифицированные СКЗИ банка",
        )


class BankruptcyStatus(StrEnum):
    """Процедура по 127-ФЗ. Что каждая значит для доверенности, см. ``BANKRUPTCY_RULES`` в rules/checks.py."""

    NONE = "none"
    # Юрлицо.
    OBSERVATION = "observation"  # наблюдение, ст. 64
    FINANCIAL_RECOVERY = "financial_recovery"  # финансовое оздоровление, ст. 82
    EXTERNAL_MANAGEMENT = "external_management"  # внешнее управление, ст. 94
    BANKRUPTCY_PROCEEDINGS = "bankruptcy_proceedings"  # конкурсное производство, ст. 126
    SETTLEMENT = "settlement"  # мировое соглашение, ст. 159
    # Гражданин.
    DEBT_RESTRUCTURING = "debt_restructuring"  # реструктуризация долгов, ст. 213.11
    PROPERTY_SALE = "property_sale"  # реализация имущества, ст. 213.25
    NOT_CHECKED = "not_checked"
    # Значение источника вне словаря: это не «не проверено» и не «банкротства нет», решает человек.
    UNRECOGNIZED = "unrecognized"


class BankruptcyPort(Protocol):
    """Сведения ЕФРСБ о банкротстве доверителя или представителя (подп. 7 п. 1 ст. 188 ГК РФ)."""

    name: str

    def status(self, inn: str) -> BankruptcyStatus: ...


class NotConnectedBankruptcy:
    """ЕФРСБ не подключён: на любой ИНН ответ «не проверено»."""

    name = "efrsb-not-connected"
    is_stub = True

    def status(self, inn: str) -> BankruptcyStatus:
        return BankruptcyStatus.NOT_CHECKED


class FixtureBankruptcy:
    """Сведения о банкротстве из манифеста кейса (поле ``bankruptcy``). Живой ЕФРСБ не опрашивается.

    Нет записи по ИНН — «не проверено», а не «банкротства нет».
    """

    name = "fixture-efrsb"
    is_stub = True

    def __init__(self, statuses: dict[str, str]):
        self._statuses = dict(statuses)

    def status(self, inn: str) -> BankruptcyStatus:
        raw = self._statuses.get(inn)
        if raw is None:
            return BankruptcyStatus.NOT_CHECKED
        try:
            status = BankruptcyStatus(raw)
        except ValueError:
            return BankruptcyStatus.UNRECOGNIZED
        # Служебные значения порта не принимаются как сведения из источника.
        if status in (BankruptcyStatus.NOT_CHECKED, BankruptcyStatus.UNRECOGNIZED):
            return BankruptcyStatus.UNRECOGNIZED
        return status


class NotaryStatus(StrEnum):
    """Ответ реестра нотариальных действий об удостоверении МЧД. Что он значит для передоверия, решает R-SUB-010."""

    VALID = "valid"  # удостоверение в реестре есть, сведений об отмене нет
    REVOKED = "revoked"  # сведения о нотариальной отмене внесены в реестр; дата внесения — в ``NotaryAnswer``
    NOT_FOUND = "not_found"  # удостоверения с такими реквизитами в реестре нет
    NOT_CHECKED = "not_checked"
    # Значение источника вне словаря или противоречивый ответ: это не «не проверено» и не «действует», решает человек.
    UNRECOGNIZED = "unrecognized"


@dataclass(frozen=True)
class NotaryAnswer:
    """Ответ реестра: статус и дата внесения сведений об отмене.

    О нотариальной отмене третьи лица считаются извещёнными на следующий день после внесения сведений в реестр
    (п. 1 ст. 189 ГК РФ), поэтому дата внесения — часть ответа. Реестр её не сообщил — она ``None`` и не выдумывается.
    """

    status: NotaryStatus
    entry_date: date | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"status": self.status.value, "entry_date": self.entry_date.isoformat() if self.entry_date else None}


class NotaryRegistryPort(Protocol):
    """Реестр нотариальных действий ЕИС нотариата: удостоверение МЧД и его отмена (п. 3 ст. 187, п. 1 ст. 189 ГК РФ).

    Запрос — по реквизитам, которые несёт сама МЧД: номер МЧД и регистрационный номер нотариуса из ``СвНотУд``
    (``СвНотДейств/@РегНомНот``). Реестрового номера нотариального действия в XSD МЧД нет.
    """

    name: str

    def status(self, number: str, notary: str) -> NotaryAnswer: ...


class NotConnectedNotaryRegistry:
    """Реестр нотариальных действий не подключён: на любой запрос ответ «не проверено»."""

    name = "notary-not-connected"
    is_stub = True

    def status(self, number: str, notary: str) -> NotaryAnswer:
        return NotaryAnswer(NotaryStatus.NOT_CHECKED)


def _notary_key(value: object) -> str:
    """Регистрационный номер нотариуса для сравнения: без пробелов и без учёта регистра."""
    return re.sub(r"\s+", "", str(value)).casefold()


class FixtureNotaryRegistry:
    """Ответы реестра нотариальных действий из манифеста кейса (поле ``notary_registry``). ЕИС не опрашивается.

    Нет записи по номеру МЧД — «не проверено», а не «действует». Если в записи указан нотариус (``notary``) и он
    не тот, что в МЧД, реестр удостоверения с такими реквизитами не находит.
    """

    name = "fixture-notary"
    is_stub = True

    def __init__(self, entries: dict[str, str | dict[str, str]]):
        self._entries = {normalize_poa_number(k) or "": v for k, v in entries.items()}

    def status(self, number: str, notary: str) -> NotaryAnswer:
        raw = self._entries.get(normalize_poa_number(number) or "")
        if raw is None:
            return NotaryAnswer(NotaryStatus.NOT_CHECKED)
        entry = raw if isinstance(raw, dict) else {"status": raw}
        bound = entry.get("notary")
        if bound and _notary_key(bound) != _notary_key(notary):
            return NotaryAnswer(NotaryStatus.NOT_FOUND)
        try:
            status = NotaryStatus(entry.get("status") or "")
        except ValueError:
            return NotaryAnswer(NotaryStatus.UNRECOGNIZED)
        # Служебные значения порта не принимаются как сведения из источника.
        if status in (NotaryStatus.NOT_CHECKED, NotaryStatus.UNRECOGNIZED):
            return NotaryAnswer(NotaryStatus.UNRECOGNIZED)
        raw_date = entry.get("entry_date")
        try:
            entry_date = date.fromisoformat(raw_date) if raw_date else None
        except (TypeError, ValueError):
            return NotaryAnswer(NotaryStatus.UNRECOGNIZED)
        if entry_date is not None and status is not NotaryStatus.REVOKED:
            # Дата внесения отмены при ответе «действует» или «не найдено» — противоречие в ответе.
            return NotaryAnswer(NotaryStatus.UNRECOGNIZED)
        return NotaryAnswer(status, entry_date)


class EgrulPort(Protocol):
    """Сведения ЕГРЮЛ об организации кейса на дату операции: статус и руководители с датами полномочий.

    В пилоте — адаптер к ЕГРЮЛ через СМЭВ или сервис банка, ответ в нормализованном виде ``EgrulSnapshot``
    (docs/DOMAIN.md). ``None`` — сведений нет: проверки руководителя не подтверждаются.
    """

    name: str

    def snapshot(self, inn: str | None, on: date) -> EgrulSnapshot | None: ...


class NotConnectedEgrul:
    """ЕГРЮЛ не подключён: выписки нет, и руководитель по ЕГРЮЛ не подтверждается."""

    name = "egrul-not-connected"
    is_stub = True

    def snapshot(self, inn: str | None, on: date) -> EgrulSnapshot | None:
        return None


class FixtureEgrul:
    """Выписка из пакета кейса (документ ``egrul_json``). ФНС не опрашивается."""

    name = "fixture-egrul"
    is_stub = True

    def __init__(self, snapshot: EgrulSnapshot | None):
        self._snapshot = snapshot

    def snapshot(self, inn: str | None, on: date) -> EgrulSnapshot | None:
        return self._snapshot


@dataclass(frozen=True)
class Ports:
    registry: PoaRegistryPort
    signature: SignaturePort
    bankruptcy: BankruptcyPort = field(default_factory=NotConnectedBankruptcy)
    notary: NotaryRegistryPort = field(default_factory=NotConnectedNotaryRegistry)
    # Без порта ЕГРЮЛ проверка берёт выписку из пакета кейса, как ``FixtureEgrul``: так работают вызовы,
    # которые собирали порты до него. Адаптер банка или ``NotConnectedEgrul`` передаются явно.
    egrul: EgrulPort | None = None
