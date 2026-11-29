"""Реализация правил. Каждое правило возвращает находки со ссылками на источник.

Метаданные (норма, статус, следующий шаг, подразделение) берутся из пакета правил,
поэтому текст нормы правится в JSON без изменения кода. Состав правил сверяется
тестом: у каждого правила пакета есть реализация, и наоборот.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from mandat.data import load_json, sha256_json
from mandat.domain.conclusion import Conclusion
from mandat.domain.graph import AuthorityChain
from mandat.domain.identifiers import (
    comparable_snils,
    inn_valid,
    kpp_valid,
    normalize_poa_number,
    ogrn_valid,
    snils_valid,
)
from mandat.domain.model import (
    Case,
    EgrulSnapshot,
    EvidenceRef,
    ExecutiveRecord,
    Finding,
    PowerOfAttorney,
    Subdelegation,
)
from mandat.domain.verdict import LegalEffect
from mandat.intake.charter import CandidateFact, extract_charter_facts
from mandat.ports import (
    BankruptcyStatus,
    NotaryAnswer,
    NotaryStatus,
    Ports,
    RegistryObservation,
    RegistryStatus,
    SignatureStatus,
)
from mandat.rules import conclusions as registry
from mandat.rules.classifier import Classifier, default_classifier
from mandat.rules.pack import OperationCatalog, RulePack
from mandat.services.env_policy import protected

E = LegalEffect


def _accepts_query(observe: Any) -> bool:
    """Порт реестра принимает ИНН доверителя и представителя (реестр ФНС с 01.03.2026)."""
    import inspect

    try:
        params = inspect.signature(observe).parameters
    except (TypeError, ValueError):
        return False
    return "principal_inn" in params and "representative_inn" in params


@dataclass
class RuleContext:
    case: Case
    chain: AuthorityChain
    pack: RulePack
    catalog: OperationCatalog
    ports: Ports
    classifier: Classifier = field(default_factory=default_classifier)
    charter_facts: list[CandidateFact] = field(default_factory=list)
    profile_name: str = "demo"
    # Момент проверки: снимок источника позже него — не наблюдение, а ошибка часов или подмена.
    now: datetime | None = None
    # Реестр заключений юриста по уставам организации кейса (``rules.conclusions``): читает только строгий профиль.
    conclusions: tuple[Conclusion, ...] = ()
    conclusion_match: registry.Match | None = None
    # Факты, найденные в тексте устава шаблонами. Когда действует заключение, ``charter_facts`` — его ограничения.
    heuristic_facts: list[CandidateFact] = field(default_factory=list)
    _registry: dict[str, RegistryObservation] = field(default_factory=dict, repr=False)
    _notary: dict[str, NotaryAnswer] = field(default_factory=dict, repr=False)

    def registry(self, number: str | None) -> RegistryObservation:
        """Один снимок реестра на проверку: каждый номер запрашивается один раз, правила читают один ответ."""
        key = normalize_poa_number(number) or ""
        if key not in self._registry:
            port = self.ports.registry
            observe = getattr(port, "observe", None)
            query = self.registry_query(number)
            if callable(observe):
                args = query if _accepts_query(observe) else {}
                self._registry[key] = observe(number or "", **args)
            else:
                self._registry[key] = RegistryObservation(number or "", port.status(number or ""))
        return self._registry[key]

    def registry_query(self, number: str | None) -> dict[str, str | None]:
        """ИНН доверителя и представителя к номеру МЧД.

        С 01.03.2026 реестр ФНС отдаёт МЧД по трём параметрам: номер, ИНН доверителя, ИНН представителя.
        Представитель — заявитель кейса, если он указан в этой МЧД; иначе первый представитель с ИНН.
        """
        key = normalize_poa_number(number) or ""
        link = next((p for p in self.chain.links if (normalize_poa_number(p.number) or "") == key), None)
        if link is None:
            return {"principal_inn": None, "representative_inn": None}
        requester = self.case.requester
        rep = next((r for r in link.representatives if r.inn and r.inn == requester.inn), None)
        rep = rep or next((r for r in link.representatives if r.inn), None)
        return {"principal_inn": link.principal.inn, "representative_inn": rep.inn if rep else None}

    def notary(self, poa: PowerOfAttorney) -> NotaryAnswer:
        """Ответ реестра нотариальных действий по нотариально удостоверенной МЧД: один запрос на проверку.

        Ключ запроса — номер МЧД и регистрационный номер нотариуса из ``СвНотУд``.
        """
        key = normalize_poa_number(poa.number) or ""
        if key not in self._notary:
            self._notary[key] = self.ports.notary.status(poa.number or "", poa.notary_reg_number or "")
        return self._notary[key]

    @property
    def notary_answered(self) -> bool:
        """Реестр нотариальных действий ответил по МЧД кейса чем-то, кроме «не проверено»."""
        return any(answer.status is not NotaryStatus.NOT_CHECKED for answer in self._notary.values())

    @property
    def case_ref(self) -> EvidenceRef:
        digest = sha256_json(
            {
                "case_id": self.case.case_id,
                "requester": self.case.requester.__dict__,
                "organization": self.case.organization.__dict__,
                "operation": {
                    **self.case.operation.__dict__,
                    "on_date": self.case.operation.on_date.isoformat(),
                },
            }
        )
        return EvidenceRef("case", digest, "case.json")

    def emit(
        self,
        rule_id: str,
        effect: LegalEffect,
        message: str,
        refs: list[EvidenceRef] | tuple[EvidenceRef, ...],
    ) -> Finding:
        spec = self.pack.get(rule_id)
        quiet = effect in (E.SUPPORTS, E.INFO)
        return Finding(
            rule_id=rule_id,
            check=spec.check,
            effect=effect,
            message=message,
            norm_ref=spec.norm_ref,
            refs=tuple(refs) or (self.case_ref,),
            rule_status=spec.status,
            next_step=None if quiet else spec.next_step,
            unit=None if quiet else spec.unit,
        )


Rule = Callable[[RuleContext], list[Finding]]
RULES: dict[str, Rule] = {}


def rule(rule_id: str) -> Callable[[Rule], Rule]:
    def register(func: Rule) -> Rule:
        if rule_id in RULES:
            raise ValueError(f"повторная регистрация {rule_id}")
        RULES[rule_id] = func
        return func

    return register


def _poas_in_scope(ctx: RuleContext) -> tuple[PowerOfAttorney, ...]:
    if ctx.chain.kind == "poa":
        return ctx.chain.links
    if ctx.chain.undecided:
        return ()  # лист не выбран: цепочку не разбираем и по каждой МЧД отчёт не строим
    if ctx.chain.kind == "none":
        return ctx.case.poas
    return ()


def _input_sha(ctx: RuleContext, doc_id: str) -> str:
    for row in ctx.case.inputs:
        if row["doc_id"] == doc_id:
            return row["sha256"]
    return "unavailable"


# --- формат -----------------------------------------------------------------


@rule("R-FMT-001")
def fmt_parsed(ctx: RuleContext) -> list[Finding]:
    out: list[Finding] = []
    for err in ctx.case.intake_errors:
        ref = EvidenceRef(err.doc_id, _input_sha(ctx, err.doc_id), "document")
        out.append(ctx.emit("R-FMT-001", E.NOT_VERIFIED, f"Документ {err.doc_id} не принят: {err.error}", [ref]))
    if ctx.chain.number_conflicts:
        for number in ctx.chain.number_conflicts:
            out.append(
                ctx.emit(
                    "R-FMT-001",
                    E.NOT_VERIFIED,
                    f"Номер МЧД {number} встречается в документах с разным содержимым: цепочка по нему не выбирается",
                    [],
                )
            )
    for poa in ctx.case.poas:
        if poa.format_gaps:
            out.append(
                ctx.emit(
                    "R-FMT-001",
                    E.NOT_VERIFIED,
                    f"МЧД {poa.number}: нет обязательных по формату полей: " + ", ".join(poa.format_gaps),
                    [poa.ref("document")],
                )
            )
        if poa.policy_gaps:
            out.append(
                ctx.emit(
                    "R-FMT-001",
                    E.NOT_VERIFIED,
                    f"МЧД {poa.number}: нет полей, без которых проверку не провести (по схеме они необязательны): "
                    + ", ".join(poa.policy_gaps),
                    [poa.ref("document")],
                )
            )
    questions = [
        ctx.emit(
            "R-FMT-001",
            E.NEEDS_REVIEW,
            f"МЧД {poa.number} выдана в порядке передоверия, должность подписанта не указана. Обязательна ли "
            "она в такой МЧД, не установлено: открытый вопрос к юристу, до ответа — разбор",
            [poa.ref("document")],
        )
        for poa in ctx.case.poas
        if any(q == "signer.position" or re.fullmatch(r"signer\.[0-9]+\.position", q) for q in poa.format_questions)
    ]
    # Код в МЧД противоречит её содержимому: разбор идёт по содержимому, но какой признак верен, решает сотрудник.
    questions += [
        ctx.emit(
            "R-FMT-001",
            E.NEEDS_REVIEW,
            f"МЧД {poa.number}: признаки противоречат содержимому документа — "
            + "; ".join(poa.code_conflicts)
            + ". Какой признак верен, решает сотрудник, до этого — разбор",
            [poa.ref("document")],
        )
        for poa in ctx.case.poas
        if poa.code_conflicts
    ]
    if out:
        return out + questions
    return _format_supports(ctx) + questions


def _format_supports(ctx: RuleContext) -> list[Finding]:
    if ctx.chain.kind == "eio_direct" and ctx.case.egrul is not None:
        eg = ctx.case.egrul
        return [ctx.emit("R-FMT-001", E.SUPPORTS, "Сведения ЕГРЮЛ приняты", [EvidenceRef(eg.doc_id, eg.sha256, "$")])]
    if not ctx.case.poas and not ctx.case.paper_poas:
        return [ctx.emit("R-FMT-001", E.NOT_VERIFIED, "В пакете нет документа, подтверждающего полномочия", [])]
    if ctx.chain.too_long:
        return [ctx.emit("R-FMT-001", E.SUPPORTS, f"Пакет из {len(ctx.case.poas)} МЧД разобран", [])]
    return [
        ctx.emit(
            "R-FMT-001",
            E.SUPPORTS,
            f"МЧД {poa.number} разобрана, обязательные поля на месте",
            [poa.ref("number")],
        )
        for poa in ctx.case.poas
    ] or [ctx.emit("R-FMT-001", E.SUPPORTS, "Пакет принят", [])]


@rule("R-FMT-002")
def fmt_version(ctx: RuleContext) -> list[Finding]:
    """Форма МЧД по правилам на дату её выдачи.

    До ``unified_form_from`` (01.09.2027) — единый формат 003. С этой даты доверенность представляется по единой
    форме на ЕПГУ или по дополнительной форме оператора ГИС, Банка России, ФНП (ч. 1 ст. 17.5 63-ФЗ в ред.
    315-ФЗ). Какие формы банк принимает, задаёт ``forms_after_unified``: пока список пуст, МЧД, выданная с этой
    даты, уходит на разбор. Выданные раньше МЧД оцениваются по прежним правилам: переходных положений в 315-ФЗ нет.
    """
    spec = ctx.pack.get("R-FMT-002")
    unified_from = date.fromisoformat(spec.param("unified_form_from"))
    before = set(spec.param("forms_before_unified"))
    after = set(spec.param("forms_after_unified"))
    out = []
    for poa in ctx.case.poas[:0] if ctx.chain.too_long else ctx.case.poas:
        ref = poa.ref("format_version")
        if poa.issue_date is not None and poa.issue_date >= unified_from:
            if poa.format_version in after:
                message = f"МЧД {poa.number}: форма {poa.format_version} принята банком как единая или дополнительная"
                out.append(ctx.emit("R-FMT-002", E.SUPPORTS, message, [ref]))
            else:
                out.append(
                    ctx.emit(
                        "R-FMT-002",
                        E.NEEDS_REVIEW,
                        f"МЧД {poa.number} выдана {poa.issue_date:%d.%m.%Y}: с {unified_from:%d.%m.%Y} доверенность "
                        "представляется по единой форме ЕПГУ или по дополнительной форме Банка России, ФНП или "
                        "оператора ГИС (ч. 1 ст. 17.5 63-ФЗ в ред. 315-ФЗ); форма "
                        f"{poa.format_version or 'не указана'} в списке банка не значится",
                        [ref],
                    )
                )
            continue
        if poa.format_version in before:
            out.append(ctx.emit("R-FMT-002", E.SUPPORTS, f"МЧД {poa.number}: единый формат 003", [ref]))
        else:
            out.append(
                ctx.emit(
                    "R-FMT-002",
                    E.NEEDS_REVIEW,
                    f"МЧД {poa.number}: формат {poa.format_version or 'не указан'}",
                    [ref],
                )
            )
    return out


_SUB_CODE = {Subdelegation.NONE: "1", Subdelegation.ONCE: "2", Subdelegation.CHAIN: "3"}


@rule("R-FMT-003")
def fmt_requisites(ctx: RuleContext) -> list[Finding]:
    """Реквизиты по единым требованиям в редакции на дату выдачи МЧД.

    КПП доверителя и СНИЛС лица, действующего без доверенности, требует п. 2 пп. 3 Единых требований с
    01.03.2022 (Приказ № 857); наименование полномочия рядом с кодом — пп. 9 в ред. Приказа № 1001 с 01.02.2026.
    СНИЛС берётся у подписанта МЧД: это руководитель, а по новой редакции и руководитель филиала.
    """
    spec = ctx.pack.get("R-FMT-003")
    base_from = date.fromisoformat(spec.param("kpp_snils_from"))
    names_from = date.fromisoformat(spec.param("power_name_from"))
    out = []
    for poa in _poas_in_scope(ctx):
        if poa.issue_date is None or poa.issue_date < base_from:
            continue
        missing = []
        if not poa.principal.kpp:
            missing.append("КПП доверителя")
        if not poa.signer.snils:
            missing.append("СНИЛС руководителя доверителя")
        # СНИЛС нужен каждому лицу, действующему без доверенности, а не только первому.
        missing += [f"СНИЛС лица без доверенности {p.label()}" for p in poa.co_signers if not p.snils]
        edition = "Приказа № 857"
        if poa.issue_date >= names_from:
            edition = "Приказа № 857 в ред. № 1001"
            unnamed = [a.code for a in poa.authorities if a.kind == "machine" and not (a.name or "").strip()]
            if unnamed:
                missing.append("наименование полномочия рядом с кодом (" + ", ".join(str(c) for c in unnamed) + ")")
        if missing:
            out.append(
                ctx.emit(
                    "R-FMT-003",
                    E.NEEDS_REVIEW,
                    f"МЧД {poa.number} выдана {poa.issue_date:%d.%m.%Y}, но в ней нет: " + "; ".join(missing),
                    [poa.ref("number")],
                )
            )
        else:
            out.append(
                ctx.emit(
                    "R-FMT-003",
                    E.SUPPORTS,
                    f"МЧД {poa.number}: реквизиты по единым требованиям {edition} на месте",
                    [poa.ref("principal.kpp")],
                )
            )
    return out


@rule("R-FMT-004")
def fmt_irrevocable(ctx: RuleContext) -> list[Finding]:
    allowed_map: dict[str, list[str]] = load_json("emchd_003_mapping.json")["irrevocable_subdelegation_allowed"]
    out = []
    for poa in ctx.case.poas:
        flag = poa.irrevocable_subdelegation
        if not flag:
            continue
        code = _SUB_CODE.get(poa.subdelegation)
        allowed = allowed_map.get(flag)
        if allowed is None or code not in allowed:
            out.append(
                ctx.emit(
                    "R-FMT-004",
                    E.NEEDS_REVIEW,
                    f"МЧД {poa.number}: признак передоверия безотзывной доверенности {flag} "
                    f"не согласуется с признаком передоверия {code or 'не распознан'}",
                    [poa.ref("irrevocable_subdelegation"), poa.ref("subdelegation")],
                )
            )
    return out


# --- реквизиты --------------------------------------------------------------


@rule("R-FMT-005")
def fmt_unique(ctx: RuleContext) -> list[Finding]:
    """Документы, которые должны быть в одном экземпляре, не повторяются: молча выбрать один нельзя."""
    names = {"egrul_json": "сведения ЕГРЮЛ", "charter_text": "устав"}
    return [
        ctx.emit(
            "R-FMT-005",
            E.NOT_VERIFIED,
            f"В пакете второй документ вида «{names.get(kind, kind)}» ({doc_id}) с другим содержимым: "
            "какой верный, решает сотрудник",
            [EvidenceRef(doc_id, _input_sha(ctx, doc_id), "document")],
        )
        for doc_id, kind in ctx.case.duplicates
    ]


@rule("R-ID-001")
def id_checksums(ctx: RuleContext) -> list[Finding]:
    bad: list[Finding] = []
    checked = 0

    def check(value: str | None, validator: Callable[[str | None], bool], label: str, ref: EvidenceRef) -> None:
        nonlocal checked
        if not value:
            return
        checked += 1
        if not validator(value):
            bad.append(ctx.emit("R-ID-001", E.REFUTES, f"{label}: контрольное число не сходится ({value})", [ref]))

    org, req = ctx.case.organization, ctx.case.requester
    check(org.inn, inn_valid, "ИНН клиента", ctx.case_ref)
    check(org.ogrn, ogrn_valid, "ОГРН клиента", ctx.case_ref)
    check(req.inn, inn_valid, "ИНН заявителя", ctx.case_ref)
    check(req.snils, snils_valid, "СНИЛС заявителя", ctx.case_ref)
    for poa in ctx.case.poas:
        check(poa.principal.inn, inn_valid, f"ИНН доверителя в МЧД {poa.number}", poa.ref("principal.inn"))
        check(poa.principal.ogrn, ogrn_valid, f"ОГРН доверителя в МЧД {poa.number}", poa.ref("principal.ogrn"))
        check(poa.principal.kpp, kpp_valid, f"КПП доверителя в МЧД {poa.number}", poa.ref("principal.kpp"))
        check(poa.signer.inn, inn_valid, f"ИНН подписанта МЧД {poa.number}", poa.ref("signer.inn"))
        check(poa.signer.snils, snils_valid, f"СНИЛС подписанта МЧД {poa.number}", poa.ref("signer.snils"))
        for index, person in enumerate(poa.co_signers, start=2):
            check(person.inn, inn_valid, f"ИНН подписанта {index} МЧД {poa.number}", poa.signer_ref(index))
            check(person.snils, snils_valid, f"СНИЛС подписанта {index} МЧД {poa.number}", poa.signer_ref(index))
        for index, rep in enumerate(poa.representatives, start=1):
            ref = poa.ref(f"representative.{index}")
            check(rep.inn, inn_valid, f"ИНН представителя в МЧД {poa.number}", ref)
            check(rep.snils, snils_valid, f"СНИЛС представителя в МЧД {poa.number}", ref)
    if bad:
        return bad
    if checked == 0:
        return [ctx.emit("R-ID-001", E.NOT_VERIFIED, "Нет реквизитов для проверки контрольных чисел", [])]
    return [ctx.emit("R-ID-001", E.SUPPORTS, f"Контрольные числа сходятся ({checked} реквизитов)", [])]


@rule("R-ID-002")
def id_principal(ctx: RuleContext) -> list[Finding]:
    org = ctx.case.organization
    if not org.inn:
        return [ctx.emit("R-ID-002", E.NOT_VERIFIED, "В заявке не указан ИНН организации-клиента", [])]
    out = []
    eg = ctx.case.egrul
    if eg is not None:
        ref = EvidenceRef(eg.doc_id, eg.sha256, "$.inn", quote=eg.organization.inn)
        if eg.organization.inn != org.inn:
            out.append(ctx.emit("R-ID-002", E.REFUTES, "Сведения ЕГРЮЛ относятся к другой организации", [ref]))
        elif eg.organization.ogrn and org.ogrn and eg.organization.ogrn != org.ogrn:
            ogrn_ref = EvidenceRef(eg.doc_id, eg.sha256, "$.ogrn", quote=eg.organization.ogrn)
            out.append(
                ctx.emit(
                    "R-ID-002",
                    E.REFUTES,
                    f"ОГРН в ЕГРЮЛ ({eg.organization.ogrn}) не совпадает с ОГРН клиента ({org.ogrn})",
                    [ogrn_ref],
                )
            )
        elif not (eg.organization.ogrn and org.ogrn):
            # Как и для МЧД: без пары ОГРН выписка сверена с клиентом только по ИНН.
            missing = "в выписке ЕГРЮЛ" if not eg.organization.ogrn else "в заявке"
            out.append(
                ctx.emit(
                    "R-ID-002",
                    E.NOT_VERIFIED,
                    f"ОГРН организации не указан {missing}, выписка ЕГРЮЛ сверена с клиентом только по ИНН",
                    [EvidenceRef(eg.doc_id, eg.sha256, "$.ogrn")],
                )
            )
    for poa in _poas_in_scope(ctx):
        ref = poa.ref("principal.inn")
        same_inn = poa.principal.inn == org.inn
        same_ogrn = not (poa.principal.ogrn and org.ogrn) or poa.principal.ogrn == org.ogrn
        if same_inn and same_ogrn and not (poa.principal.ogrn and org.ogrn):
            # Без пары ОГРН принадлежность сверена только по ИНН: автоматического подтверждения нет.
            missing = "в МЧД" if not poa.principal.ogrn else "в заявке"
            out.append(
                ctx.emit(
                    "R-ID-002",
                    E.NOT_VERIFIED,
                    f"МЧД {poa.number}: ОГРН доверителя не указан {missing}, сверка выполнена только по ИНН",
                    [poa.ref("principal.ogrn")],
                )
            )
        elif same_inn and same_ogrn:
            out.append(ctx.emit("R-ID-002", E.SUPPORTS, f"МЧД {poa.number} выдана организацией клиента", [ref]))
        else:
            out.append(
                ctx.emit(
                    "R-ID-002",
                    E.REFUTES,
                    f"МЧД {poa.number} выдана другой организацией (ИНН {poa.principal.inn}, а клиент — {org.inn})",
                    [ref],
                )
            )
    same_ogrn = eg is None or not (eg.organization.ogrn and org.ogrn) or eg.organization.ogrn == org.ogrn
    if ctx.chain.kind == "eio_direct" and eg is not None and eg.organization.inn == org.inn and same_ogrn:
        out.append(
            ctx.emit(
                "R-ID-002",
                E.SUPPORTS,
                "Сведения ЕГРЮЛ относятся к организации клиента",
                [EvidenceRef(eg.doc_id, eg.sha256, "$.inn", quote=org.inn)],
            )
        )
    return out


@rule("R-ID-005")
def id_conflict(ctx: RuleContext) -> list[Finding]:
    """ИНН заявителя совпал с представителем, а СНИЛС чужой (или наоборот): это не одно лицо, решает человек."""
    req = ctx.case.requester
    people = []
    if ctx.chain.leaf is not None:
        people += [
            (rep, ctx.chain.leaf.ref(f"representative.{i}")) for i, rep in enumerate(ctx.chain.leaf.representatives, 1)
        ]
    if ctx.case.egrul is not None:
        people += [
            (rec.person, rec.ref or _egrul_ref(ctx)) for rec in ctx.case.egrul.executives_on(ctx.case.operation.on_date)
        ]
    return [
        ctx.emit(
            "R-ID-005",
            E.NEEDS_REVIEW,
            "ИНН и СНИЛС заявителя указывают на разных людей: совпадает только часть идентификаторов "
            f"с {person.label()}",
            [ref, ctx.case_ref],
        )
        for person, ref in people
        if person.conflicts_with(req)
    ]


def _absent(ctx: RuleContext, message: str, refs: list[EvidenceRef]) -> list[Finding]:
    """Заявителя нет в разобранных МЧД. Если какая-то МЧД пакета не разобрана, он мог быть указан в ней:
    это «не проверено», а не опровержение."""
    unread = [err.doc_id for err in ctx.case.intake_errors if err.kind == "emchd_xml"]
    if unread:
        tail = f"; не разобрана МЧД {', '.join(unread)}, заявитель мог быть указан в ней"
        return [ctx.emit("R-ID-003", E.NOT_VERIFIED, message + tail, refs)]
    return [ctx.emit("R-ID-003", E.REFUTES, message, refs)]


@rule("R-ID-003")
def id_representative(ctx: RuleContext) -> list[Finding]:
    req = ctx.case.requester
    if ctx.chain.kind in {"eio_direct", "paper"}:
        return []
    if not (req.inn or req.snils):
        return [ctx.emit("R-ID-003", E.NOT_VERIFIED, "У заявителя нет ИНН или СНИЛС для сверки с МЧД", [])]
    if ctx.chain.undecided == "tie":
        return [ctx.emit("R-ID-003", E.NEEDS_REVIEW, ctx.chain.notes[0], [])]
    if ctx.chain.undecided:
        return []
    if ctx.chain.kind == "none":
        if not ctx.case.poas:
            return []
        refs = [poa.ref("representative.1") for poa in ctx.case.poas]
        return _absent(ctx, f"{req.label()} не указан представителем ни в одной МЧД пакета", refs)
    leaf = ctx.chain.leaf
    assert leaf is not None
    if any(rep.conflicts_with(req) for rep in leaf.representatives) and not any(
        rep.same_as(req) for rep in leaf.representatives
    ):
        return []  # противоречие идентификаторов разбирает R-ID-005
    for index, rep in enumerate(leaf.representatives, start=1):
        if rep.same_as(req):
            ref = leaf.ref(f"representative.{index}")
            out = [ctx.emit("R-ID-003", E.SUPPORTS, f"Представитель {rep.label()} совпадает с заявителем", [ref])]
            if rep.name_differs(req):
                text = (
                    f"Представитель в МЧД {leaf.number} совпадает с заявителем по ИНН или СНИЛС, а ФИО расходятся: "
                    f"«{rep.full_name}» в МЧД и «{req.full_name}» у заявителя; личность сверяет сотрудник"
                )
                out.append(ctx.emit("R-ID-003", E.NEEDS_REVIEW, text, [ref, ctx.case_ref]))
            return out
    return _absent(ctx, "Заявитель не совпадает с представителем", [leaf.ref("representative.1")])


_ORG_FORMS = {
    "ооо": "общество с ограниченной ответственностью",
    "пао": "публичное акционерное общество",
    "зао": "закрытое акционерное общество",
    "оао": "открытое акционерное общество",
    "ао": "акционерное общество",
}


def normalize_org_name(name: str | None) -> str:
    """Наименование для сравнения: регистр, кавычки, пробелы, сокращения ООО/АО/ПАО раскрыты."""
    text = (name or "").casefold().replace("ё", "е")
    text = re.sub("[«»“”„\"'`]", " ", text)
    words = [_ORG_FORMS.get(word, word) for word in text.split()]
    return " ".join(words)


@rule("R-ID-004")
def id_principal_name(ctx: RuleContext) -> list[Finding]:
    eg = ctx.case.egrul
    if eg is None:
        return []
    names = {normalize_org_name(n) for n in (eg.full_name, eg.organization.name) if n}
    if not names:
        return []
    out = []
    for poa in _poas_in_scope(ctx):
        if not poa.principal.name:
            continue
        refs = [poa.ref("principal.name"), EvidenceRef(eg.doc_id, eg.sha256, "$.full_name", quote=eg.full_name)]
        if normalize_org_name(poa.principal.name) in names:
            message = f"Наименование доверителя в МЧД {poa.number} совпадает с ЕГРЮЛ"
            out.append(ctx.emit("R-ID-004", E.SUPPORTS, message, refs))
        else:
            out.append(
                ctx.emit(
                    "R-ID-004",
                    E.NEEDS_REVIEW,
                    f"Наименование доверителя в МЧД {poa.number} «{poa.principal.name}» "
                    f"не совпадает с ЕГРЮЛ «{eg.full_name or eg.organization.name}»",
                    refs,
                )
            )
    return out


# --- реестр и срок ----------------------------------------------------------


# Даты банка — календарные дни по Москве: дата выписки, день снимка реестра, день операции.
_MOSCOW = ZoneInfo("Europe/Moscow")


def _moscow_day(moment: datetime) -> date:
    """День момента по Москве. Тот же момент, записанный в +03:00, +10:00, -05:00 или Z, — тот же день.

    День в поясе записи сдвигал снимок на сутки: запрос в 06:53 по Владивостоку — ещё вчера по Москве.
    Момент без пояса берётся как записан: загрузчик кейса такой не пропускает.
    """
    return moment.astimezone(_MOSCOW).date() if moment.tzinfo is not None else moment.date()


def _from_future(moment: datetime | None, now: datetime | None) -> bool:
    """Снимок с отметкой позже момента проверки (допуск 5 минут на расхождение часов)."""
    if moment is None or now is None:
        return False
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware > now + timedelta(minutes=5)


def _status_not_shown_on(obs: RegistryObservation, on: date) -> bool:
    """Отмена или истечение не показаны именно на дату операции.

    Дата события позже операции известна, но она позже. Снимок снят позже, а даты события нет:
    неизвестно, прекратилось ли полномочие к операции. Без обеих дат снимок — статус самого кейса.
    """
    if obs.event_date is not None:
        return obs.event_date > on
    if obs.observed_at is not None:
        return _moscow_day(obs.observed_at) > on
    return False


@rule("R-REG-001")
def registry_status(ctx: RuleContext) -> list[Finding]:
    """Статус МЧД по снимку реестра на дату операции.

    Отмена с датой позже операции не опровергает историческую операцию, но и не подтверждает её: разбор.
    То же, если снимок снят после даты операции, а даты отмены в нём нет: что полномочие уже прекратилось
    к операции, такой снимок не показывает (ст. 189). Снимок без момента запроса и без даты события
    по-прежнему опровергает: это статус, приложенный к кейсу, а не поздняя выписка.
    Дата события позже момента запроса или снимок «действует», снятый раньше даты операции больше чем на
    ``max_snapshot_age_days``, — сведения реестра не на дату операции. Вне профиля demo снимок «действует»
    без момента запроса тоже не принимается: неизвестно, на какую дату он верен.
    """
    on = ctx.case.operation.on_date
    max_age = int(ctx.pack.get("R-REG-001").param("max_snapshot_age_days"))
    out = []
    for poa in _poas_in_scope(ctx):
        number = poa.number or ""
        obs = ctx.registry(number)
        status = obs.status
        ref = EvidenceRef(
            f"registry:{ctx.ports.registry.name}",
            sha256_json(obs.as_dict()),
            f"registry:{number}",
            quote=status.value,
        )
        seen = _moscow_day(obs.observed_at) if obs.observed_at else None
        if _from_future(obs.observed_at, ctx.now):
            text = f"МЧД {number}: момент запроса к реестру {obs.observed_at:%d.%m.%Y %H:%M} позже момента проверки"
            out.append(ctx.emit("R-REG-001", E.NOT_VERIFIED, text, [ref]))
        elif seen is not None and obs.event_date is not None and obs.event_date > seen:
            text = (
                f"МЧД {number}: дата события в реестре {obs.event_date:%d.%m.%Y} позже момента запроса {seen:%d.%m.%Y}"
            )
            out.append(ctx.emit("R-REG-001", E.NOT_VERIFIED, text, [ref]))
        elif status is RegistryStatus.ACTIVE:
            if seen is None and ctx.profile_name != "demo":
                text = f"МЧД {number}: в снимке реестра нет момента запроса, на дату операции он не привязан"
                out.append(ctx.emit("R-REG-001", E.NOT_VERIFIED, text, [ref]))
            elif seen is not None and (on - seen).days > max_age:
                text = f"МЧД {number}: снимок реестра от {seen:%d.%m.%Y} старше даты операции {on:%d.%m.%Y}"
                out.append(ctx.emit("R-REG-001", E.NOT_VERIFIED, text, [ref]))
            else:
                out.append(ctx.emit("R-REG-001", E.SUPPORTS, f"МЧД {number} действует в реестре", [ref]))
        elif status in (RegistryStatus.REVOKED, RegistryStatus.EXPIRED):
            word = "отменена" if status is RegistryStatus.REVOKED else "истекла"
            if _status_not_shown_on(obs, on):
                if obs.event_date is not None:
                    text = (
                        f"МЧД {number} {word} {obs.event_date:%d.%m.%Y}, после даты операции {on:%d.%m.%Y}: "
                        "действие на дату операции реестр не подтверждает"
                    )
                else:
                    assert obs.observed_at is not None
                    seen_on = _moscow_day(obs.observed_at)
                    text = (
                        f"МЧД {number} {word} по снимку от {seen_on:%d.%m.%Y}, дата события не указана, "
                        f"а операция была {on:%d.%m.%Y}: прекращение к дате операции снимок не показывает"
                    )
                out.append(ctx.emit("R-REG-001", E.NEEDS_REVIEW, text, [ref]))
            else:
                out.append(ctx.emit("R-REG-001", E.REFUTES, f"МЧД {number} {word} по данным реестра", [ref]))
        elif status is RegistryStatus.NOT_FOUND:
            out.append(ctx.emit("R-REG-001", E.NEEDS_REVIEW, f"МЧД {number} не найдена в реестре", [ref]))
        else:
            out.append(ctx.emit("R-REG-001", E.NOT_VERIFIED, f"Реестр МЧД недоступен для {number}", [ref]))
    return out


@rule("R-TERM-001")
def term_present(ctx: RuleContext) -> list[Finding]:
    out = []
    for poa in _poas_in_scope(ctx):
        if poa.valid_until is not None:
            out.append(
                ctx.emit(
                    "R-TERM-001",
                    E.SUPPORTS,
                    f"МЧД {poa.number} действует до {poa.valid_until:%d.%m.%Y}",
                    [poa.ref("valid_until")],
                )
            )
            continue
        until = poa.effective_until()
        tail = f": по закону — год со дня совершения, до {until:%d.%m.%Y}" if until else ""
        out.append(
            ctx.emit(
                "R-TERM-001",
                E.NEEDS_REVIEW,
                f"В МЧД {poa.number} не указан срок действия{tail}; в формате 003 срок обязателен — сверить с реестром",
                [poa.ref("issue_date")],
            )
        )
    return out


@rule("R-TERM-002")
def term_covers_date(ctx: RuleContext) -> list[Finding]:
    on = ctx.case.operation.on_date
    out = []
    for poa in _poas_in_scope(ctx):
        if poa.issue_date and on < poa.issue_date:
            out.append(
                ctx.emit(
                    "R-TERM-002",
                    E.REFUTES,
                    f"Операция {on:%d.%m.%Y} раньше выдачи МЧД {poa.number}",
                    [poa.ref("issue_date")],
                )
            )
        elif (until := poa.effective_until()) and on > until:
            basis = "" if poa.valid_until else " (срок по закону: год со дня совершения)"
            ref = poa.ref("valid_until") if poa.valid_until else poa.ref("issue_date")
            out.append(ctx.emit("R-TERM-002", E.REFUTES, f"МЧД {poa.number} истекла {until:%d.%m.%Y}{basis}", [ref]))
        elif until:
            ref = poa.ref("valid_until") if poa.valid_until else poa.ref("issue_date")
            out.append(ctx.emit("R-TERM-002", E.SUPPORTS, f"Дата операции в сроке МЧД {poa.number}", [ref]))
    return out


# --- руководитель по ЕГРЮЛ --------------------------------------------------


def _egrul_ref(ctx: RuleContext, locator: str = "$") -> EvidenceRef:
    eg = ctx.case.egrul
    assert eg is not None
    return EvidenceRef(eg.doc_id, eg.sha256, locator)


@rule("R-EIO-001")
def eio_signed_root(ctx: RuleContext) -> list[Finding]:
    if ctx.chain.kind == "eio_direct":
        return []
    root = ctx.chain.root or (ctx.case.poas[0] if ctx.case.poas else None)
    if root is None:
        return []
    if root.parent_number:
        return [
            ctx.emit(
                "R-EIO-001",
                E.NOT_VERIFIED,
                f"Корневая МЧД цепочки не предоставлена: подписанта МЧД {root.number} нельзя сверить с ЕГРЮЛ",
                [root.ref("parent_number")],
            )
        ]
    eg = ctx.case.egrul
    if eg is None:
        return [ctx.emit("R-EIO-001", E.NOT_VERIFIED, "Нет сведений ЕГРЮЛ о руководителе", [root.ref("signer.inn")])]
    if root.issue_date is None:
        return [ctx.emit("R-EIO-001", E.NOT_VERIFIED, f"У МЧД {root.number} нет даты выдачи", [root.ref("number")])]
    records = eg.executives_on(root.issue_date)
    if not records:
        return [
            ctx.emit(
                "R-EIO-001",
                E.NOT_VERIFIED,
                f"В ЕГРЮЛ нет руководителя на {root.issue_date:%d.%m.%Y}",
                [_egrul_ref(ctx, "$.executives")],
            )
        ]
    matched: list[tuple[int, ExecutiveRecord]] = []
    strangers: list[int] = []  # сверены с ЕГРЮЛ и не совпали ни с одним руководителем
    unknown: list[int] = []  # сверить нечем
    for index, person in enumerate(root.signers, start=1):
        sames = [rec.person.same_as(person) for rec in records]
        rec = next((r for r, same in zip(records, sames, strict=True) if same), None)
        if rec is not None:
            matched.append((index, rec))
        elif any(same is False for same in sames):
            strangers.append(index)
        else:
            unknown.append(index)
    on = f"{root.issue_date:%d.%m.%Y}"
    if not matched:
        names = ", ".join(r.person.label() for r in records)
        refs = [root.signer_ref(i) for i in range(1, len(root.signers) + 1)] + [r.ref for r in records if r.ref]
        if not strangers:
            return [ctx.emit("R-EIO-001", E.NEEDS_REVIEW, "Подписанта нельзя сверить с ЕГРЮЛ по ИНН или СНИЛС", refs)]
        who = ", ".join(root.signers[i - 1].label() for i in strangers)
        return [
            ctx.emit(
                "R-EIO-001",
                E.REFUTES,
                f"МЧД {root.number} подписал {who}, а руководителем на {on} был {names}",
                refs,
            )
        ]
    heads = ", ".join(f"{rec.person.label()} (ГРН {rec.grn})" for _, rec in matched)
    word = "руководитель" if len(matched) == 1 else "руководители"
    out = [
        ctx.emit(
            "R-EIO-001",
            E.SUPPORTS,
            f"МЧД {root.number} {'подписал' if len(matched) == 1 else 'подписали'} {word} {heads}",
            [ref for i, rec in matched for ref in (root.signer_ref(i), rec.ref or _egrul_ref(ctx))],
        )
    ]
    for index, rec in matched:
        signer = root.signers[index - 1]
        if signer.name_differs(rec.person):
            text = (
                f"МЧД {root.number}: подписант «{signer.full_name}» совпадает с руководителем по ЕГРЮЛ "
                f"по ИНН или СНИЛС, а в ЕГРЮЛ он записан как «{rec.person.full_name}» (ГРН {rec.grn}); "
                "личность подписанта сверяет сотрудник"
            )
            refs = [root.signer_ref(index), rec.ref or _egrul_ref(ctx)]
            out.append(ctx.emit("R-EIO-001", E.NEEDS_REVIEW, text, refs))
    for index in [*strangers, *unknown]:
        person = root.signers[index - 1]
        why = "руководителем по ЕГРЮЛ не значится" if index in strangers else "сверить с ЕГРЮЛ по ИНН или СНИЛС нельзя"
        text = f"МЧД {root.number}: {person.label()} указан как лицо, действующее без доверенности, но на {on} {why}"
        refs = [root.signer_ref(index), _egrul_ref(ctx, "$.executives")]
        out.append(ctx.emit("R-EIO-001", E.NEEDS_REVIEW, text, refs))
    signed = {id(rec) for _, rec in matched}
    others = [rec for rec in records if id(rec) not in signed and not any(rec.person.same_as(p) for p in root.signers)]
    if others:
        # Абз. 3 п. 1 ст. 53 ГК РФ: несколько лиц действуют совместно или независимо — как, решает устав, а не выписка.
        names = ", ".join(rec.person.label() for rec in others)
        text = (
            f"На {on} в ЕГРЮЛ есть и другие руководители ({names}), МЧД {root.number} они не подписывали: "
            "действуют ли руководители совместно или независимо, выписка не показывает (абз. 3 п. 1 ст. 53 ГК РФ)"
        )
        refs = [root.signer_ref(matched[0][0]), *(rec.ref or _egrul_ref(ctx, "$.executives") for rec in others)]
        out.append(ctx.emit("R-EIO-001", E.NEEDS_REVIEW, text, refs))
    return out


@rule("R-EIO-002")
def eio_changed(ctx: RuleContext) -> list[Finding]:
    """Смена руководителя не прекращает МЧД (п. 1 ст. 188 ГК РФ, ФНС): это сигнал, а не опровержение.

    Свежая смена (в пределах ``fresh_change_days``) или операция высокого риска — разбор:
    так начинается захват компании через подставного руководителя. Давняя смена — справка.
    Свежая смена до выдачи МЧД — тоже разбор: МЧД выдал руководитель, назначенный незадолго до операции, как в
    деле «ЭОС» (``_fresh_signer``). Хватает одного события, тревога мониторинга о захвате ждёт трёх.
    """
    if ctx.chain.kind == "eio_direct":
        return _fresh_director(ctx)
    if ctx.chain.kind != "poa" or ctx.case.egrul is None or ctx.chain.root is None:
        return []
    root = ctx.chain.root
    if root.parent_number:
        return []
    on = ctx.case.operation.on_date
    known = [rec for rec in ctx.case.egrul.executives if rec.valid_from is not None]
    current = [rec for rec in known if rec.active_on(on)]
    if not current:
        unknown = [rec for rec in ctx.case.egrul.executives if rec.valid_from is None]
        text = (
            "На дату операции нет записи руководителя с известным началом полномочий. "
            "Это пробел сведений, а не прекращение доверенности"
        )
        effect = E.NOT_VERIFIED if unknown else E.NEEDS_REVIEW
        return [ctx.emit("R-EIO-002", effect, text, [_egrul_ref(ctx, "$.executives")])]
    fresh_days = int(ctx.pack.get("R-EIO-002").param("fresh_change_days"))
    if any(rec.person.same_as(signer) for rec in current for signer in root.signers):
        # Подписант ещё числится руководителем, но рядом свежая запись другого руководителя:
        # старую запись могли не закрыть. Это та же свежая смена, что и при закрытой записи.
        newcomers = [
            rec
            for rec in current
            if not any(rec.person.same_as(signer) is True for signer in root.signers)
            and (since := rec.valid_from or rec.record_date) is not None
            and 0 <= (on - since).days <= fresh_days
            # Дата выдачи МЧД не снимает сигнал: подпись прежнего руководителя после назначения нового — худший вариант.
        ]
        if not newcomers:
            return _fresh_signer(ctx, root, current)
        rec = newcomers[0]
        text = (
            f"В ЕГРЮЛ одновременно открыта запись подписанта МЧД {root.number} и свежая запись руководителя "
            f"{rec.person.label()} (ГРН {rec.grn}, с {rec.valid_from or rec.record_date:%d.%m.%Y}): "
            f"смена не более {fresh_days} дн. назад, прежняя запись не закрыта, нужен разбор"
        )
        return [ctx.emit("R-EIO-002", E.NEEDS_REVIEW, text, [rec.ref or _egrul_ref(ctx), root.ref("signer.inn")])]
    rec = current[0]
    since = rec.valid_from or rec.record_date
    when = f"{since:%d.%m.%Y}" if since else "дата не указана"
    op = ctx.catalog.get(ctx.case.operation.code)
    fresh = since is None or (on - since).days <= fresh_days
    risky = bool(op and op.high_risk)
    refs = [rec.ref or _egrul_ref(ctx), root.ref("signer.inn")]
    base = (
        f"После выдачи МЧД {root.number} руководитель сменился: сейчас {rec.person.label()} (ГРН {rec.grn}, с {when}). "
        "Смена руководителя доверенность не прекращает (п. 1 ст. 188 ГК РФ)"
    )
    if fresh or risky:
        reason = f"смена свежая — не более {fresh_days} дн." if fresh else "операция высокого риска"
        return [ctx.emit("R-EIO-002", E.NEEDS_REVIEW, f"{base}; {reason}: нужен разбор", refs)]
    return [ctx.emit("R-EIO-002", E.INFO, f"{base}; МЧД не отменена — сигнал мониторинга", refs)]


def _predecessors(eg: EgrulSnapshot, rec: ExecutiveRecord, since: date) -> list[ExecutiveRecord]:
    """Другие руководители, чьи записи начались не позже ``since``: была ли у компании смена руководителя."""
    others = [r for r in eg.executives if r is not rec and not r.person.same_as(rec.person)]
    return [r for r in others if (r.valid_from or r.record_date or date.min) <= since]


def _fresh_signer(ctx: RuleContext, root: PowerOfAttorney, current: list[ExecutiveRecord]) -> list[Finding]:
    """Корневую МЧД подписал руководитель, назначенный незадолго до операции: так выглядит захват через
    подставного руководителя, который выдаёт МЧД сообщнику («ЭОС», октябрь 2026).

    Признак тот же, что у руководителя, который сам проводит операцию (``_fresh_director``): запись началась не
    раньше чем за ``fresh_change_days`` до операции, и до неё у компании был другой руководитель. Первый
    руководитель новой компании без предшественника — справка.
    """
    eg = ctx.case.egrul
    assert eg is not None
    on = ctx.case.operation.on_date
    fresh_days = int(ctx.pack.get("R-EIO-002").param("fresh_change_days"))
    for rec in current:
        if not any(rec.person.same_as(signer) is True for signer in root.signers):
            continue
        since = rec.valid_from or rec.record_date
        if since is None or not 0 <= (on - since).days <= fresh_days:
            continue
        days = (on - since).days
        refs = [rec.ref or _egrul_ref(ctx), root.ref("signer.inn")]
        predecessor = _predecessors(eg, rec, since)
        if not predecessor:
            text = (
                f"МЧД {root.number} подписал руководитель {rec.person.label()}: он в должности {days} дн., "
                "предшественника в ЕГРЮЛ нет: справка"
            )
            return [ctx.emit("R-EIO-002", E.INFO, text, refs)]
        op = ctx.catalog.get(ctx.case.operation.code)
        tail = "; операция высокого риска — приоритет P1" if op and op.high_risk else ""
        text = (
            f"МЧД {root.number} подписал руководитель {rec.person.label()}, назначенный {days} дн. назад "
            f"(ГРН {rec.grn}, с {since:%d.%m.%Y}): смена руководителя не более {fresh_days} дн. до операции — "
            f"так начинается захват компании, нужен разбор{tail}"
        )
        return [ctx.emit("R-EIO-002", E.NEEDS_REVIEW, text, [*refs, *(r.ref for r in predecessor if r.ref)])]
    return []


def _fresh_director(ctx: RuleContext) -> list[Finding]:
    """Руководитель сам проводит операцию вскоре после смены: та же картина захвата, что и на пути через МЧД.

    Смена определяется по началу новой записи, а не по закрытию старой. Первый руководитель
    новой компании без предшественника — только справка.
    """
    rec, eg = ctx.chain.eio_record, ctx.case.egrul
    if rec is None or eg is None:
        return []
    on = ctx.case.operation.on_date
    since = rec.valid_from or rec.record_date
    fresh_days = int(ctx.pack.get("R-EIO-002").param("fresh_change_days"))
    if since is None or (on - since).days > fresh_days:
        return []
    predecessor = _predecessors(eg, rec, since)
    refs = [rec.ref or _egrul_ref(ctx)]
    days = (on - since).days
    if not predecessor:
        text = f"Руководитель {rec.person.label()} в должности {days} дн., предшественника в ЕГРЮЛ нет: справка"
        return [ctx.emit("R-EIO-002", E.INFO, text, refs)]
    op = ctx.catalog.get(ctx.case.operation.code)
    tail = "; операция высокого риска — приоритет P1" if op and op.high_risk else ""
    text = (
        f"Руководитель {rec.person.label()} назначен {days} дн. назад (ГРН {rec.grn}) и сам проводит операцию: "
        f"смена свежая — не более {fresh_days} дн., нужен разбор{tail}"
    )
    return [ctx.emit("R-EIO-002", E.NEEDS_REVIEW, text, [*refs, *(r.ref for r in predecessor if r.ref)])]


@rule("R-EIO-003")
def eio_unreliable(ctx: RuleContext) -> list[Finding]:
    eg = ctx.case.egrul
    if eg is None:
        return []
    days = {ctx.case.operation.on_date}
    if ctx.chain.root and ctx.chain.root.issue_date:
        days.add(ctx.chain.root.issue_date)
    flagged = {id(r): r for d in days for r in eg.executives_on(d) if r.unreliable}
    return [
        ctx.emit(
            "R-EIO-003",
            E.NEEDS_REVIEW,
            f"Сведения о руководителе {r.person.label()} помечены в ЕГРЮЛ как недостоверные",
            [r.ref or _egrul_ref(ctx)],
        )
        for r in flagged.values()
    ]


@rule("R-EIO-004")
def org_status(ctx: RuleContext) -> list[Finding]:
    return [*_org_status_egrul(ctx), *_bankruptcy(ctx)]


# Что процедура по 127-ФЗ значит для доверенности. Таблицу должен подтвердить юрист банка (docs/REGULATORY.md).
# Подп. 7 п. 1 ст. 188 ГК РФ прекращает доверенность, если лицо утрачивает право само выдавать доверенности.
# Для юрлица это внешнее управление (ст. 94) и конкурсное производство (ст. 126): полномочия руководителя
# прекращаются. На наблюдении (ст. 64) и финансовом оздоровлении (ст. 82) органы управления работают с
# ограничениями. Гражданин-банкрот по сложившейся практике право выдавать доверенности не теряет.
BANKRUPTCY_RULES: dict[BankruptcyStatus, tuple[E, str]] = {
    BankruptcyStatus.EXTERNAL_MANAGEMENT: (
        E.REFUTES,
        "внешнее управление: полномочия руководителя прекращены (ст. 94 127-ФЗ), доверенность прекратилась",
    ),
    BankruptcyStatus.BANKRUPTCY_PROCEEDINGS: (
        E.REFUTES,
        "конкурсное производство: полномочия руководителя и органов управления прекращены (ст. 126 127-ФЗ), "
        "доверенность прекратилась",
    ),
    BankruptcyStatus.OBSERVATION: (
        E.NEEDS_REVIEW,
        "наблюдение: руководитель не отстранён, но крупные сделки и займы только с согласия временного "
        "управляющего (ст. 64 127-ФЗ)",
    ),
    BankruptcyStatus.FINANCIAL_RECOVERY: (
        E.NEEDS_REVIEW,
        "финансовое оздоровление: органы управления работают с ограничениями (ст. 82 127-ФЗ)",
    ),
    BankruptcyStatus.SETTLEMENT: (
        E.NEEDS_REVIEW,
        "мировое соглашение: производство прекращено (ст. 159 127-ФЗ), нужно сверить дату доверенности с "
        "периодами внешнего управления и конкурсного производства",
    ),
    BankruptcyStatus.DEBT_RESTRUCTURING: (
        E.NEEDS_REVIEW,
        "реструктуризация долгов гражданина: право выдавать доверенности сохраняется, сделки с имуществом "
        "ограничены (ст. 213.11 127-ФЗ)",
    ),
    BankruptcyStatus.PROPERTY_SALE: (
        E.NEEDS_REVIEW,
        "реализация имущества гражданина: право выдавать доверенности сохраняется, имуществом распоряжается "
        "финансовый управляющий (ст. 213.25 127-ФЗ)",
    ),
}
ORG_PROCEDURES = frozenset(
    {
        BankruptcyStatus.OBSERVATION,
        BankruptcyStatus.FINANCIAL_RECOVERY,
        BankruptcyStatus.EXTERNAL_MANAGEMENT,
        BankruptcyStatus.BANKRUPTCY_PROCEEDINGS,
        BankruptcyStatus.SETTLEMENT,
    }
)


def _bankruptcy(ctx: RuleContext) -> list[Finding]:
    """Подп. 7 п. 1 ст. 188 ГК РФ и 127-ФЗ: что процедура банкротства делает с доверенностью.

    С вступлением 253-ФЗ (``org_debt_restructuring_from``) реструктуризация долгов применяется и к юрлицу: органы
    управления действуют с ограничениями плана, а план может передать полномочия руководителя арбитражному
    управляющему. До этой даты такая процедура у юрлица — противоречие в сведениях.
    """
    port = ctx.ports.bankruptcy
    org_restructuring_from = date.fromisoformat(ctx.pack.get("R-EIO-004").param("org_debt_restructuring_from"))
    out = []
    for who, inn, is_org in (
        ("Доверитель", ctx.case.organization.inn, True),
        ("Представитель", ctx.case.requester.inn, False),
    ):
        if not inn:
            continue
        status = port.status(inn)
        if status in (BankruptcyStatus.NONE, BankruptcyStatus.NOT_CHECKED):
            continue
        ref = EvidenceRef(
            f"efrsb:{port.name}",
            sha256_json({"inn": inn, "status": status.value}),
            f"efrsb:{inn}",
            quote=status.value,
        )
        if status is BankruptcyStatus.UNRECOGNIZED:
            text = f"{who} (ИНН {inn}): статус банкротства из источника не распознан, сведения нужно перепроверить"
            out.append(ctx.emit("R-EIO-004", E.NEEDS_REVIEW, text, [ref]))
            continue
        effect, why = BANKRUPTCY_RULES[status]
        if (
            is_org
            and status is BankruptcyStatus.DEBT_RESTRUCTURING
            and ctx.case.operation.on_date >= org_restructuring_from
        ):
            effect = E.NEEDS_REVIEW
            why = (
                "реструктуризация долгов юрлица (127-ФЗ в ред. 253-ФЗ): органы управления действуют с ограничениями "
                "плана реструктуризации, план может передать полномочия руководителя арбитражному управляющему; "
                "МЧД нужно сверить с планом"
            )
        elif is_org != (status in ORG_PROCEDURES):
            # Процедура не того вида лица: данные противоречат друг другу, решает человек.
            effect = E.NEEDS_REVIEW
            why = f"процедура {status.value} не подходит к этому лицу, сведения нужно перепроверить"
        out.append(ctx.emit("R-EIO-004", effect, f"{who} (ИНН {inn}): {why}", [ref]))
    return out


@rule("R-BNK-001")
def bankruptcy_checked(ctx: RuleContext) -> list[Finding]:
    """Проверка банкротства выполнена, только если источник дал распознанный ответ по доверителю и заявителю.

    Отсутствие ответа не означает отсутствия процедуры. Последствия найденной процедуры оценивает R-EIO-004.
    """
    port = ctx.ports.bankruptcy
    parties = [("Доверитель", ctx.case.organization.inn), ("Заявитель", ctx.case.requester.inn)]
    statuses = {inn: port.status(inn) for _, inn in parties if inn}
    unchecked = [
        f"{who} (ИНН {inn or 'не указан'})"
        for who, inn in parties
        if not inn or statuses[inn] in (BankruptcyStatus.NOT_CHECKED, BankruptcyStatus.UNRECOGNIZED)
    ]
    ref = EvidenceRef(
        f"efrsb:{port.name}",
        sha256_json({inn: st.value for inn, st in sorted(statuses.items())}),
        "efrsb:" + ",".join(sorted(statuses)),
    )
    if unchecked:
        # Пробел источника (ЕФРСБ не подключён или ответ не распознан), а не документов кейса:
        # ссылка source-trust делает его пробелом профиля, см. ``domain.verdict.profile_gap``.
        gap = EvidenceRef("source-trust", ref.doc_sha256, ref.locator)
        text = "Сведения о банкротстве не получены или не распознаны: " + ", ".join(unchecked)
        return [ctx.emit("R-BNK-001", E.NOT_VERIFIED, text, [gap])]
    return [ctx.emit("R-BNK-001", E.SUPPORTS, "Сведения о банкротстве получены по доверителю и заявителю", [ref])]


def _org_status_egrul(ctx: RuleContext) -> list[Finding]:
    eg = ctx.case.egrul
    if eg is None or eg.status == "active":
        return []
    ref = _egrul_ref(ctx, "$.status")
    if eg.status == "unknown":
        return [
            ctx.emit(
                "R-EIO-004",
                E.NOT_VERIFIED,
                "В снимке ЕГРЮЛ не указан статус организации: это не сведения о действующем юридическом лице",
                [ref],
            )
        ]
    if eg.status == "liquidated":
        return [ctx.emit("R-EIO-004", E.REFUTES, "Организация ликвидирована по данным ЕГРЮЛ", [ref])]
    if eg.status == "terminated":
        # ГК РФ, ст. 188 п. 1 подп. 4: прекращение юрлица, в том числе реорганизацией в форме разделения,
        # слияния или присоединения; исключение недействующего юрлица из ЕГРЮЛ (ст. 64.2).
        return [
            ctx.emit(
                "R-EIO-004",
                E.REFUTES,
                "Организация прекратила деятельность (реорганизация с прекращением или исключение из ЕГРЮЛ)",
                [ref],
            )
        ]
    if eg.status == "reorganizing":
        return [
            ctx.emit(
                "R-EIO-004",
                E.NEEDS_REVIEW,
                "Организация в процессе реорганизации: при слиянии, присоединении или разделении доверенность "
                "прекратится с прекращением юрлица (ГК РФ, ст. 188 п. 1 подп. 4); при выделении и "
                "преобразовании — нет. Уточните форму реорганизации",
                [ref],
            )
        ]
    return [ctx.emit("R-EIO-004", E.NEEDS_REVIEW, "Организация в процессе ликвидации", [ref])]


@rule("R-EIO-006")
def egrul_fresh(ctx: RuleContext) -> list[Finding]:
    """Сведения ЕГРЮЛ на дату операции: выписка без даты или старше порога не подтверждает руководителя."""
    eg = ctx.case.egrul
    if eg is None:
        return []
    max_age = int(ctx.pack.get("R-EIO-006").param("egrul_max_age_days"))
    on = ctx.case.operation.on_date
    ref = _egrul_ref(ctx, "$.extracted_at")
    if eg.extracted_at is None:
        return [ctx.emit("R-EIO-006", E.NOT_VERIFIED, "У сведений ЕГРЮЛ нет даты выписки", [ref])]
    if _from_future(datetime.combine(eg.extracted_at, time.min, tzinfo=_MOSCOW), ctx.now):
        text = f"Выписка ЕГРЮЛ датирована {eg.extracted_at:%d.%m.%Y}: это позже момента проверки"
        return [ctx.emit("R-EIO-006", E.NOT_VERIFIED, text, [ref])]
    age = (on - eg.extracted_at).days
    if age > max_age:
        return [
            ctx.emit(
                "R-EIO-006",
                E.NOT_VERIFIED,
                f"Выписка ЕГРЮЛ от {eg.extracted_at:%d.%m.%Y} старше {max_age} дн. на дату операции",
                [ref],
            )
        ]
    return []


@rule("R-EIO-005")
def eio_direct(ctx: RuleContext) -> list[Finding]:
    rec = ctx.chain.eio_record
    if ctx.chain.kind != "eio_direct" or rec is None:
        return []
    ref = rec.ref or _egrul_ref(ctx)
    out = [
        ctx.emit(
            "R-EIO-005",
            E.SUPPORTS,
            f"Заявитель — руководитель по ЕГРЮЛ на дату операции (ГРН {rec.grn}), действует без доверенности",
            [ref],
        )
    ]
    req = ctx.case.requester
    if req.name_differs(rec.person):
        text = (
            f"Заявитель «{req.full_name}» совпадает с руководителем по ЕГРЮЛ по ИНН или СНИЛС, а в ЕГРЮЛ он записан "
            f"как «{rec.person.full_name}» (ГРН {rec.grn}); личность сверяет сотрудник"
        )
        out.append(ctx.emit("R-EIO-005", E.NEEDS_REVIEW, text, [ref, ctx.case_ref]))
    if comparable_snils(req.snils) and not comparable_snils(rec.person.snils):
        # СНИЛС заявителя сверить не с чем, личность установлена только по ИНН.
        out.append(
            ctx.emit(
                "R-EIO-005",
                E.NEEDS_REVIEW,
                "СНИЛС заявителя не с чем сверить: в записи ЕГРЮЛ о руководителе СНИЛС нет, "
                "совпадение установлено только по ИНН",
                [ref],
            )
        )
    on = ctx.case.operation.on_date
    others = [r for r in ctx.case.egrul.executives_on(on) if r is not rec] if ctx.case.egrul else []
    if others:
        # Несколько действующих ЕИО: совместно или раздельно, из выписки не следует.
        names = ", ".join(r.person.label() for r in others)
        out.append(
            ctx.emit(
                "R-EIO-005",
                E.NEEDS_REVIEW,
                f"На дату операции в ЕГРЮЛ есть и другие руководители ({names}): порядок совместных или "
                "раздельных действий выпиской не установлен",
                [ref, *(r.ref for r in others if r.ref)],
            )
        )
    return out


@rule("R-SIG-002")
def eio_instruction_signature(ctx: RuleContext) -> list[Finding]:
    """Руководитель действует без МЧД: проверять нужно подпись самого распоряжения, а её в кейс не передают."""
    if ctx.chain.kind != "eio_direct":
        return []
    return [
        ctx.emit(
            "R-SIG-002",
            E.NOT_VERIFIED,
            "Подпись распоряжения руководителя не проверялась: в кейс не передана; статус ЕИО в ЕГРЮЛ "
            "не доказывает, что распоряжение подписал он",
            # Проверка подписи распоряжения — шаг ДБО банка, на стенде его нет: пробел источника, как у R-SIG-001.
            [EvidenceRef("source-trust", sha256_json({"rule": "R-SIG-002"}), "dbo:instruction-signature")],
        )
    ]


# --- покрытие операции и передоверие ----------------------------------------


@rule("R-COV-001")
def coverage(ctx: RuleContext) -> list[Finding]:
    op = ctx.catalog.get(ctx.case.operation.code)
    if op is None:
        return [ctx.emit("R-COV-001", E.NEEDS_REVIEW, f"Операция {ctx.case.operation.code} отсутствует в каталоге", [])]
    if ctx.chain.kind == "eio_direct" and ctx.chain.eio_record is not None:
        return [
            ctx.emit(
                "R-COV-001",
                E.SUPPORTS,
                f"«{op.name}»: руководитель действует без доверенности в пределах устава",
                [ctx.chain.eio_record.ref or _egrul_ref(ctx)],
            )
        ]
    leaf = ctx.chain.leaf
    if ctx.chain.kind != "poa" or leaf is None:
        return []
    for auth in leaf.authorities:
        if auth.kind == "machine" and auth.code in op.accepted_codes:
            refs = [auth.ref] if auth.ref else [leaf.ref("number")]
            return [ctx.emit("R-COV-001", E.SUPPORTS, f"Полномочие {auth.code} покрывает «{op.name}»", refs)]
    texts = [a for a in leaf.authorities if a.kind == "text"]
    if texts:
        refs = [a.ref for a in texts if a.ref] or [leaf.ref("number")]
        return [
            ctx.emit(
                "R-COV-001",
                E.NEEDS_REVIEW,
                f"«{op.name}» может покрываться только текстовым полномочием: решает сотрудник",
                refs,
            )
        ]
    refs = [a.ref for a in leaf.authorities if a.ref] or [leaf.ref("number")]
    return [ctx.emit("R-COV-001", E.REFUTES, f"В МЧД {leaf.number} нет полномочия на «{op.name}»", refs)]


@rule("R-COV-002")
def coverage_classifier(ctx: RuleContext) -> list[Finding]:
    op = ctx.catalog.get(ctx.case.operation.code)
    leaf = ctx.chain.leaf
    if op is None or ctx.chain.kind != "poa" or leaf is None:
        return []
    on = ctx.case.operation.on_date
    out = []
    snap = EvidenceRef(f"classifier:{ctx.classifier.classifier_id}", ctx.classifier.sha256, "snapshot_at")
    lag = ctx.classifier.stale_for(on) if on is not None else None
    if lag is not None:
        # Снимок старше допуска на дату операции: исключение кода после выгрузки снимок не покажет.
        out.append(
            ctx.emit(
                "R-COV-002",
                E.NEEDS_REVIEW,
                f"Снимок классификатора от {ctx.classifier.snapshot_day():%d.%m.%Y} старше операции на {lag} дн.",
                [leaf.ref("number"), snap],
            )
        )
    for auth in leaf.authorities:
        if auth.kind != "machine":
            continue
        entry = ctx.classifier.get(auth.code)
        ref = auth.ref or leaf.ref("number")
        cref = EvidenceRef(f"classifier:{ctx.classifier.classifier_id}", ctx.classifier.sha256, f"code:{auth.code}")
        if entry is not None and entry.ambiguous:
            # Неоднозначный код — разбор всегда, даже если операция его не требует (fail-closed).
            out.append(
                ctx.emit(
                    "R-COV-002",
                    E.NEEDS_REVIEW,
                    f"Код {auth.code} в классификаторе неоднозначен: записи с этим кодом расходятся",
                    [ref, cref],
                )
            )
            continue
        if auth.code not in op.accepted_codes:
            continue
        if entry is None:
            out.append(
                ctx.emit("R-COV-002", E.NEEDS_REVIEW, f"Кода {auth.code} нет в снимке классификатора", [ref, cref])
            )
            continue
        if entry.started is None:
            out.append(
                ctx.emit(
                    "R-COV-002",
                    E.NEEDS_REVIEW,
                    f"У кода {auth.code} в классификаторе нет даты начала действия: нельзя считать, что он действует",
                    [ref, cref],
                )
            )
            continue
        bad = [d for d in (leaf.issue_date, on) if d is not None and not entry.active_on(d)]
        if bad:
            tail = f"исключён {entry.revoked:%d.%m.%Y}" if entry.revoked else f"введён {entry.started:%d.%m.%Y}"
            out.append(
                ctx.emit(
                    "R-COV-002",
                    E.NEEDS_REVIEW,
                    f"Код {auth.code} не действует в классификаторе на {bad[-1]:%d.%m.%Y}: {tail}",
                    [ref, cref],
                )
            )
        else:
            out.append(ctx.emit("R-COV-002", E.SUPPORTS, f"Код {auth.code} действует в классификаторе", [ref, cref]))
    return out


@rule("R-JNT-001")
def joint_powers(ctx: RuleContext) -> list[Finding]:
    leaf = ctx.chain.leaf
    if leaf is None:
        return []
    # Нет признака — не значит «представитель действует один».
    if leaf.joint is None:
        if len(leaf.representatives) > 1:
            message = f"В МЧД {leaf.number} несколько представителей, а признак совместных полномочий не указан"
        else:
            message = (
                f"В МЧД {leaf.number} не указан признак совместных полномочий: "
                "нельзя считать, что представитель действует один"
            )
        return [ctx.emit("R-JNT-001", E.NEEDS_REVIEW, message, [leaf.ref("joint")])]
    if not leaf.joint:
        return []
    others = [p.label() for p in leaf.representatives if not p.same_as(ctx.case.requester)]
    who = ", ".join(others) or "другими представителями"
    return [
        ctx.emit(
            "R-JNT-001",
            E.NEEDS_REVIEW,
            f"В МЧД {leaf.number} полномочия совместные: операцию подписывают вместе с {who}",
            [leaf.ref("joint")],
        )
    ]


def _pairs(chain: AuthorityChain) -> list[tuple[int, PowerOfAttorney, PowerOfAttorney]]:
    return [(i, chain.links[i - 1], chain.links[i]) for i in range(1, len(chain.links))]


@rule("R-SUB-001")
def sub_allowed(ctx: RuleContext) -> list[Finding]:
    out = []
    for i, parent, child in _pairs(ctx.chain):
        ref = parent.ref("subdelegation")
        grand = ctx.chain.links[i - 2] if i >= 2 else None
        if parent.subdelegation is Subdelegation.NONE:
            out.append(
                ctx.emit(
                    "R-SUB-001",
                    E.REFUTES,
                    f"МЧД {parent.number} выдана без права передоверия, а МЧД {child.number} — передоверие",
                    [ref, child.ref("parent_number")],
                )
            )
        elif grand is not None and grand.subdelegation is Subdelegation.ONCE:
            out.append(
                ctx.emit(
                    "R-SUB-001",
                    E.REFUTES,
                    f"Однократное передоверие по МЧД {grand.number} уже использовано МЧД {parent.number}",
                    [grand.ref("subdelegation"), child.ref("parent_number")],
                )
            )
        elif parent.subdelegation is Subdelegation.UNKNOWN:
            out.append(
                ctx.emit(
                    "R-SUB-001",
                    E.NEEDS_REVIEW,
                    f"Признак передоверия МЧД {parent.number} не распознан",
                    [ref],
                )
            )
        else:
            out.append(ctx.emit("R-SUB-001", E.SUPPORTS, f"МЧД {parent.number} разрешает передоверие", [ref]))
    return out


@rule("R-SUB-002")
def sub_narrower(ctx: RuleContext) -> list[Finding]:
    out = []
    for _, parent, child in _pairs(ctx.chain):
        if any(a.kind == "text" for a in (*parent.authorities, *child.authorities)):
            out.append(
                ctx.emit(
                    "R-SUB-002",
                    E.NEEDS_REVIEW,
                    f"Объём передоверия {parent.number} → {child.number} включает текстовые полномочия",
                    [child.ref("number")],
                )
            )
            continue
        parent_codes = {a.code for a in parent.authorities}
        extra = sorted({a.code for a in child.authorities} - parent_codes, key=str)
        if extra:
            out.append(
                ctx.emit(
                    "R-SUB-002",
                    E.REFUTES,
                    f"МЧД {child.number} передаёт полномочия, которых нет в МЧД {parent.number}: "
                    + ", ".join(str(c) for c in extra),
                    [child.ref("number"), parent.ref("number")],
                )
            )
        else:
            out.append(
                ctx.emit(
                    "R-SUB-002",
                    E.SUPPORTS,
                    f"Полномочия МЧД {child.number} не шире родительской",
                    [child.ref("number")],
                )
            )
    return out


@rule("R-SUB-003")
def sub_term(ctx: RuleContext) -> list[Finding]:
    out = []
    for _, parent, child in _pairs(ctx.chain):
        parent_until, child_until = parent.effective_until(), child.effective_until()
        if parent_until is None or child_until is None:
            continue
        if child_until > parent_until:
            out.append(
                ctx.emit(
                    "R-SUB-003",
                    E.REFUTES,
                    f"Срок МЧД {child.number} ({child_until:%d.%m.%Y}) дольше срока МЧД "
                    f"{parent.number} ({parent_until:%d.%m.%Y})",
                    [child.ref("valid_until"), parent.ref("valid_until")],
                )
            )
        else:
            out.append(
                ctx.emit(
                    "R-SUB-003",
                    E.SUPPORTS,
                    f"Срок МЧД {child.number} в пределах родительской",
                    [child.ref("valid_until")],
                )
            )
    return out


@rule("R-SUB-004")
def sub_complete(ctx: RuleContext) -> list[Finding]:
    leaf = ctx.chain.links[0] if ctx.chain.links else None
    return [
        ctx.emit(
            "R-SUB-004",
            E.NOT_VERIFIED,
            f"Родительская МЧД {number} не предоставлена",
            [leaf.ref("parent_number")] if leaf else [],
        )
        for number in ctx.chain.missing_parents
    ]


@rule("R-SUB-005")
def sub_same_principal(ctx: RuleContext) -> list[Finding]:
    return [
        ctx.emit(
            "R-SUB-005",
            E.REFUTES,
            f"МЧД {child.number} и {parent.number} выданы от разных доверителей",
            [child.ref("principal.inn"), parent.ref("principal.inn")],
        )
        for _, parent, child in _pairs(ctx.chain)
        if parent.principal.inn != child.principal.inn
    ]


@rule("R-SUB-006")
def sub_cascade(ctx: RuleContext) -> list[Finding]:
    on = ctx.case.operation.on_date
    out = []
    links = ctx.chain.links
    for i, parent, _child in _pairs(ctx.chain):
        obs = ctx.registry(parent.number)
        status = obs.status
        until = parent.effective_until()
        if status in (RegistryStatus.REVOKED, RegistryStatus.EXPIRED) and _status_not_shown_on(obs, on):
            continue  # отмена не доказана на дату операции: это разбор по R-REG-001, а не каскад
        if status in (RegistryStatus.REVOKED, RegistryStatus.EXPIRED):
            why = "отменена" if status is RegistryStatus.REVOKED else "истекла"
        elif until is not None and on > until:
            why = f"истекла {until:%d.%m.%Y}"
        else:
            continue
        # Одна находка на звено и две ссылки: размер отчёта линейный по длине цепочки.
        out.append(
            ctx.emit(
                "R-SUB-006",
                E.REFUTES,
                f"Звено {i} из {len(links) - 1}: МЧД {parent.number} {why}, "
                f"вместе с ней теряет силу передоверие начиная с МЧД {links[i].number}",
                [parent.ref("number"), links[i].ref("parent_number")],
            )
        )
    return out


@rule("R-SUB-007")
def sub_lost_authority(ctx: RuleContext) -> list[Finding]:
    leaf = ctx.chain.leaf
    if ctx.chain.kind != "poa" or leaf is None or not leaf.number:
        return []
    on = ctx.case.operation.on_date
    out = []
    for child in ctx.case.poas:
        if child.parent_number != leaf.number or not child.loses_authority:
            continue
        if child.issue_date is not None and child.issue_date > on:
            continue
        when = f"{child.issue_date:%d.%m.%Y}" if child.issue_date else "дата не указана"
        if not any(child.signer.match_status(rep) == "match" for rep in leaf.representatives):
            # Утрату полномочий доказывает только МЧД, выданная представителем по этой доверенности.
            # Посторонний документ со ссылкой на неё отказом не становится: это вопрос для разбора.
            out.append(
                ctx.emit(
                    "R-SUB-007",
                    E.NEEDS_REVIEW,
                    f"МЧД {child.number} ссылается на МЧД {leaf.number} с утратой полномочий (ПрУтрПолн = 2), "
                    "но подписана не представителем по ней: утрата полномочий не подтверждена",
                    [child.ref("loses_authority"), child.ref("parent_number")],
                )
            )
            continue
        out.append(
            ctx.emit(
                "R-SUB-007",
                E.REFUTES,
                f"По МЧД {child.number} полномочия переданы с утратой (ПрУтрПолн = 2): "
                f"{ctx.case.requester.label()} не вправе действовать по МЧД {leaf.number} с {when}",
                [child.ref("loses_authority"), child.ref("parent_number")],
            )
        )
    return out


@rule("R-SUB-008")
def sub_long_chain(ctx: RuleContext) -> list[Finding]:
    max_links = int(ctx.pack.get("R-SUB-008").param("max_links"))
    if ctx.chain.too_long:
        limit = int(ctx.pack.get("R-SUB-008").param("max_chain_links"))
        return [
            ctx.emit(
                "R-SUB-008",
                E.NOT_VERIFIED,
                f"Цепочка передоверия длиннее {limit} звеньев: автоматически не разбирается, "
                "нужно подтверждение реестра МЧД",
                [],
            )
        ]
    links = ctx.chain.links
    if len(links) <= max_links:
        return []
    statuses = {p.number: ctx.registry(p.number).status for p in links}
    unconfirmed = [n for n, st in statuses.items() if st is not RegistryStatus.ACTIVE]
    refs = [p.ref("number") for p in links]
    if unconfirmed:
        return [
            ctx.emit(
                "R-SUB-008",
                E.NEEDS_REVIEW,
                f"Цепочка из {len(links)} МЧД длиннее {max_links}: по справке оператора ЭДО реестр ФНС "
                f"такую длину может не принять; звенья без подтверждения в реестре: "
                + ", ".join(str(n) for n in unconfirmed),
                refs,
            )
        ]
    return [
        ctx.emit(
            "R-SUB-008",
            E.INFO,
            f"Цепочка из {len(links)} МЧД длиннее {max_links}, но реестр подтвердил каждое звено",
            refs,
        )
    ]


_FORM_TEXT = {
    "notarized": "удостоверена нотариально",
    "legal_entity": "передоверие юридическим лицом",
    "branch": "передоверие филиалом или представительством через его руководителя",
}
_KIND_TEXT = {
    "individual": "физическое лицо",
    "entrepreneur": "индивидуальный предприниматель",
    "foreign_branch": "филиал иностранного юрлица",
    "unknown": "не определяется",
}


def _subdelegator_kind(parent: PowerOfAttorney, child: PowerOfAttorney) -> str:
    """Кто передоверяет: по дочерней МЧД (ветвь ``Передов``) и по представителям родительской МЧД.

    Если представителей несколько и они разного вида или дочерняя МЧД называет другой вид, передоверителя
    по документам не определить.
    """
    kinds = set(parent.representative_kinds)
    by_parent = kinds.pop() if len(kinds) == 1 else "unknown"
    if child.subdelegator_kind is None:
        return by_parent
    if by_parent not in ("unknown", child.subdelegator_kind):
        return "unknown"
    return child.subdelegator_kind


def _notary_registry(ctx: RuleContext, child: PowerOfAttorney, answer: NotaryAnswer) -> Finding:
    """Ответ реестра нотариальных действий по нотариально удостоверенной дочерней МЧД.

    О нотариальной отмене третьи лица считаются извещёнными на следующий день после внесения сведений в реестр
    (п. 1 ст. 189 ГК РФ). Отмена, внесённая раньше дня операции, опровергает, как отмена в реестре ФНС у R-REG-001.
    Внесённая в день операции — разбор: извещённым банк считается только со следующего дня. Внесённая позже
    операции — разбор, как поздняя отмена у R-REG-001. Отмена без даты внесения, «не найдено» и нераспознанный
    ответ — тоже разбор.
    """
    on = ctx.case.operation.on_date
    number = child.number
    ref = EvidenceRef(
        f"notary:{ctx.ports.notary.name}",
        sha256_json({"number": number, "notary": child.notary_reg_number, **answer.as_dict()}),
        f"notary:{number}",
        quote=answer.status.value,
    )
    refs = [child.ref("document"), ref]
    entry = answer.entry_date
    if answer.status is NotaryStatus.VALID:
        text = (
            f"МЧД {number}: {_FORM_TEXT['notarized']} (п. 3 ст. 187 ГК РФ), по реквизитам в МЧД; "
            "сверено с реестром нотариальных действий, сведений об отмене нет"
        )
        return ctx.emit("R-SUB-010", E.INFO, text, refs)
    if answer.status is NotaryStatus.REVOKED and entry is not None and entry < on:
        text = (
            f"МЧД {number} отменена по данным реестра нотариальных действий: сведения об отмене внесены "
            f"{entry:%d.%m.%Y}, третьи лица считаются извещёнными с {entry + timedelta(days=1):%d.%m.%Y} "
            "(п. 1 ст. 189 ГК РФ)"
        )
        return ctx.emit("R-SUB-010", E.REFUTES, text, refs)
    if answer.status is NotaryStatus.REVOKED and entry == on:
        why = (
            f"сведения о нотариальной отмене внесены в реестр нотариальных действий в день операции {on:%d.%m.%Y}, "
            "а третьи лица считаются извещёнными со следующего дня (п. 1 ст. 189 ГК РФ): знал ли банк об отмене "
            "до операции, решает сотрудник"
        )
    elif answer.status is NotaryStatus.REVOKED and entry is not None:
        why = (
            f"сведения о нотариальной отмене внесены в реестр нотариальных действий {entry:%d.%m.%Y}, после даты "
            f"операции {on:%d.%m.%Y}: действие на дату операции реестр не подтверждает"
        )
    elif answer.status is NotaryStatus.REVOKED:
        why = (
            "реестр нотариальных действий сообщил об отмене без даты внесения сведений: к дате операции отмену "
            "не привязать (п. 1 ст. 189 ГК РФ)"
        )
    elif answer.status is NotaryStatus.NOT_FOUND:
        why = (
            f"в реестре нотариальных действий нет удостоверения этой МЧД нотариусом {child.notary_reg_number}: "
            "подлинность удостоверения сотрудник сверяет у нотариуса"
        )
    else:
        why = "ответ реестра нотариальных действий не распознан, сведения об удостоверении нужно перепроверить"
    return ctx.emit("R-SUB-010", E.NEEDS_REVIEW, f"МЧД {number}: {why}", refs)


@rule("R-SUB-010")
def sub_form(ctx: RuleContext) -> list[Finding]:
    """П. 3 ст. 187 ГК РФ: доверенность в порядке передоверия удостоверяется нотариально.

    Исключение — передоверие юридическим лицом, руководителем филиала или представительства. Вид передоверителя
    берётся из самой МЧД: в ветви ``Передов`` его задаёт элемент внутри ``ПередПолн``, иначе это представитель
    по родительской доверенности и его вид задаёт элемент внутри ``Пред``. Если оба источника есть и расходятся,
    вид не определяется.
    Нотариальное удостоверение — элемент ``СвНотУд`` дочерней МЧД с реквизитами, обязательными по XSD. Его
    сверяет реестр нотариальных действий (порт ``NotaryRegistryPort``) по номеру МЧД и регистрационному номеру
    нотариуса, что значит ответ — в ``_notary_registry``. Реестр не ответил («не проверено») — справка по
    реквизитам в МЧД, как до подключения порта.
    Со слов клиента вид передоверителя не принимается. Отметку ``subdelegation_forms`` = ``notarized``
    принимает только профиль demo: у неё нет документа-основания.
    """
    trusted = ctx.profile_name == "demo" and not protected()
    out = []
    for _, parent, child in _pairs(ctx.chain):
        kind = _subdelegator_kind(parent, child)
        if child.notarized:
            answer = ctx.notary(child)
            if answer.status is not NotaryStatus.NOT_CHECKED:
                out.append(_notary_registry(ctx, child, answer))
                continue
            form = "notarized"
            source = "по реквизитам в МЧД; с реестром нотариальных действий не сверялось"
        elif kind in ("legal_entity", "branch"):
            form = kind
            source = f"по родительской МЧД {parent.number}"
        elif trusted and ctx.case.subdelegation_forms.get(child.number or "") == "notarized":
            form = "notarized"
            source = "по отметке в кейсе, документ-основание не проверялся"
        else:
            form = None
        if form:
            out.append(
                ctx.emit(
                    "R-SUB-010",
                    E.INFO,
                    f"МЧД {child.number}: {_FORM_TEXT[form]} (п. 3 ст. 187 ГК РФ), {source}",
                    [child.ref("document")],
                )
            )
            continue
        mark = ctx.case.subdelegation_forms.get(child.number or "")
        if mark in ("legal_entity", "branch_head"):
            why = f"по МЧД передоверитель — {_KIND_TEXT[kind]}, отметка в кейсе о виде передоверителя не принимается"
        elif mark:
            why = "отметка в кейсе в этом профиле не принимается"
        else:
            why = f"нотариального удостоверения в МЧД нет, передоверитель по МЧД — {_KIND_TEXT[kind]}"
        out.append(
            ctx.emit(
                "R-SUB-010",
                E.NEEDS_REVIEW,
                f"МЧД {child.number} выдана в порядке передоверия: нужно нотариальное удостоверение или "
                f"подтверждение, что передоверитель — юрлицо, руководитель филиала или представительства "
                f"(п. 3 ст. 187 ГК РФ); {why}",
                [child.ref("document")],
            )
        )
    return out


@rule("R-SUB-009")
def sub_edge(ctx: RuleContext) -> list[Finding]:
    """Каждое ребро: подписант дочерней МЧД — представитель родительской, и родитель ещё действовал в день выдачи."""
    out = []
    root_number = ctx.chain.root.number if ctx.chain.root else None
    for _, parent, child in _pairs(ctx.chain):
        if child.co_signers:
            # Ребро сверяется по одному подписанту. Если лиц без доверенности несколько, сверить каждого
            # с представителями родительской МЧД должен сотрудник: автоматического подтверждения ребра нет.
            names = ", ".join(p.label() for p in child.signers)
            text = f"МЧД {child.number} подписали несколько лиц без доверенности ({names}): ребро сверяет сотрудник"
            refs = [child.signer_ref(i) for i in range(1, len(child.signers) + 1)]
            out.append(ctx.emit("R-SUB-009", E.NEEDS_REVIEW, text, refs))
        if child.issue_date is None:
            out.append(
                ctx.emit(
                    "R-SUB-009",
                    E.NOT_VERIFIED,
                    f"У МЧД {child.number} нет даты выдачи: нельзя проверить ребро передоверия",
                    [child.ref("number")],
                )
            )
            continue
        if parent.issue_date and child.issue_date < parent.issue_date:
            out.append(
                ctx.emit(
                    "R-SUB-009",
                    E.REFUTES,
                    f"МЧД {child.number} выдана раньше родительской МЧД {parent.number}",
                    [child.ref("issue_date"), parent.ref("issue_date")],
                )
            )
            continue
        until = parent.effective_until()
        if until is not None and child.issue_date > until:
            out.append(
                ctx.emit(
                    "R-SUB-009",
                    E.REFUTES,
                    f"МЧД {child.number} выдана, когда МЧД {parent.number} уже не действовала",
                    [child.ref("issue_date"), parent.ref("valid_until")],
                )
            )
            continue
        # Частичное совпадение (ИНН свой, СНИЛС чужой) на ребре — не тот подписант:
        # передоверить мог только представитель.
        compared = [
            False if rep.conflicts_with(child.signer) else rep.same_as(child.signer) for rep in parent.representatives
        ]
        if any(flag is True for flag in compared):
            index = next(i for i, flag in enumerate(compared, start=1) if flag is True)
            ref = parent.ref(f"representative.{index}")
            if parent.issue_date is None:
                message = f"У МЧД {parent.number} нет даты выдачи: нельзя утверждать, что она действовала"
                effect = E.NOT_VERIFIED
            elif parent.joint is None:
                message = f"У МЧД {parent.number} не указан признак совместных полномочий"
                effect = E.NEEDS_REVIEW
            elif parent.joint:
                message = f"МЧД {parent.number}: совместные полномочия, одного подписанта мало"
                effect = E.NEEDS_REVIEW
            elif child.original_number and root_number and child.original_number != root_number:
                message = f"Первоначальная доверенность в МЧД {child.number} не совпадает с корнем {root_number}"
                effect = E.NEEDS_REVIEW
            else:
                message = (
                    f"МЧД {child.number} подписал представитель МЧД {parent.number}, "
                    f"и на {child.issue_date:%d.%m.%Y} родительская ещё действовала"
                )
                effect = E.SUPPORTS
            out.append(ctx.emit("R-SUB-009", effect, message, [child.ref("signer.inn"), ref]))
            rep = parent.representatives[index - 1]
            if child.signer.name_differs(rep):
                text = (
                    f"МЧД {child.number} подписал «{child.signer.full_name}», а представитель МЧД {parent.number} "
                    f"с тем же ИНН или СНИЛС записан как «{rep.full_name}»; личность подписанта сверяет сотрудник"
                )
                out.append(ctx.emit("R-SUB-009", E.NEEDS_REVIEW, text, [child.ref("signer.inn"), ref]))
        elif compared and all(flag is False for flag in compared):
            out.append(
                ctx.emit(
                    "R-SUB-009",
                    E.REFUTES,
                    f"Подписант МЧД {child.number} не совпадает с представителем МЧД {parent.number} по ИНН или СНИЛС",
                    [child.ref("signer.inn"), parent.ref("representative.1")],
                )
            )
        else:
            out.append(
                ctx.emit(
                    "R-SUB-009",
                    E.NOT_VERIFIED,
                    f"Подписанта МЧД {child.number} нельзя сверить с представителем МЧД {parent.number}",
                    [child.ref("signer.inn"), parent.ref("representative.1")],
                )
            )
    out.extend(_same_day_transfers(ctx))
    return out


def _same_day_transfers(ctx: RuleContext) -> list[Finding]:
    """Два разных передоверия от одной МЧД в один день: какое действует, норма не задаёт.

    Одинаковый документ (тот же sha256) — повтор, не конфликт. Разный текст в один день
    не выбирается молча и не гасит оба: это «на разбор», не опровержение.
    """
    groups: dict[tuple[str, date], list[Any]] = {}
    for poa in ctx.case.poas:
        if poa.parent_number and poa.issue_date is not None and poa.number:
            groups.setdefault((poa.parent_number, poa.issue_date), []).append(poa)
    out = []
    for (parent_number, day), group in groups.items():
        if len({poa.sha256 for poa in group}) < 2:
            continue
        numbers = ", ".join(sorted({poa.number for poa in group}))
        out.append(
            ctx.emit(
                "R-SUB-009",
                E.NEEDS_REVIEW,
                (
                    f"От МЧД {parent_number} {day:%d.%m.%Y} выданы разные передоверия ({numbers}): "
                    "какое из них действует, правило не задаёт"
                ),
                [group[0].ref("number")],
            )
        )
    return out


# --- устав, текст, бумага, подпись ------------------------------------------


@rule("R-CHR-001")
def charter_limits(ctx: RuleContext) -> list[Finding]:
    """Ограничения устава: найденные в тексте шаблонами или записанные в применённом заключении юриста.

    Ограничение из заключения проверяется так же, как найденное в тексте, и в сообщении назван номер заключения.
    """
    amount = ctx.case.operation.amount_rub
    out = []
    thresholds = [fact for fact in ctx.charter_facts if fact.value is not None]
    if thresholds and (amount is None or amount <= 0):
        out.append(
            ctx.emit(
                "R-CHR-001",
                E.NEEDS_REVIEW,
                "Сумма операции не задана или неположительна: порог устава не с чем сравнить"
                + registry.source(thresholds[0]),
                [thresholds[0].ref],
            )
        )
    for fact in ctx.charter_facts:
        if fact.kind == "joint_signature":
            out.append(
                ctx.emit(
                    "R-CHR-001",
                    E.NEEDS_REVIEW,
                    "Устав требует совместных действий или подписей" + registry.source(fact),
                    [fact.ref],
                )
            )
        elif fact.kind == "large_deal_approval" and fact.value is None:
            out.append(
                ctx.emit(
                    "R-CHR-001",
                    E.NEEDS_REVIEW,
                    "В уставе есть положение о крупных сделках без числового порога: "
                    "применимость к этой операции не установлена и одобрение не показано" + registry.source(fact),
                    [fact.ref],
                )
            )
        elif (
            fact.value is not None
            and amount is not None
            and (amount > fact.value or (fact.inclusive and amount == fact.value))
        ):
            word = "не ниже" if amount == fact.value else "выше"
            out.append(
                ctx.emit(
                    "R-CHR-001",
                    E.NEEDS_REVIEW,
                    f"Сумма операции {amount:,} ₽ {word} порога устава {fact.value:,} ₽".replace(",", " ")
                    + registry.source(fact),
                    [fact.ref],
                )
            )
    return out


# Виды положений устава — словами для сотрудника, а не идентификаторами разбора.
_CHARTER_KIND_RU = {
    "approval_threshold": "порог одобрения сделки",
    "joint_signature": "совместная подпись",
    "large_deal_approval": "одобрение крупной сделки",
}


@rule("R-CHR-002")
def charter_info(ctx: RuleContext) -> list[Finding]:
    """Отметка ``charter_disposition`` приходит из манифеста клиента; заключение юриста — из реестра банка.

    Отметку принимает только профиль demo: у неё нет согласующего, основания, версии документа и
    области действия. Профиль demo вне demo/dev/test не запускается (``services.env_policy``), а
    ``protected()`` оставлен как второй рубеж для прямых вызовов. Об игнорировании сказано в отчёте.

    Строгий профиль принимает вместо отметки заключение из реестра (``rules.conclusions``): утверждённое вторым
    юристом, действующее, по той же редакции устава и с областью, которая покрывает операцию. Находка называет
    заключение. Заключение, которое не подошло, названо с причиной, а кейс идёт тем же путём, что и без реестра.
    """
    found = ctx.conclusion_match
    if found is not None and found.applied:
        return _applied_conclusions(ctx, found)
    if ctx.case.charter_disposition is None or (ctx.profile_name == "demo" and not protected()):
        base = _charter_info(ctx, cleared=ctx.case.charter_disposition == "no_applicable_restriction")
    else:
        note = ctx.emit(
            "R-CHR-002",
            E.NEEDS_REVIEW,
            "Отметка манифеста об отсутствии ограничений устава в этом профиле не принимается: "
            "нужно заключение уполномоченного сотрудника",
            [],
        )
        base = [note, *_charter_info(ctx, cleared=False)]
    if found is None:
        return base
    # Неприменённое заключение — справка, если без реестра кейс идёт дальше, и повод для разбора рядом с таким же.
    effect = E.NEEDS_REVIEW if any(f.effect is E.NEEDS_REVIEW for f in base) else E.INFO
    notes = [
        ctx.emit("R-CHR-002", effect, registry.skipped_message(item, why), [registry.ref(item)])
        for item, why in found.skipped[: registry.MAX_NOTES]
    ]
    return [*base, *notes]


def _applied_conclusions(ctx: RuleContext, found: registry.Match) -> list[Finding]:
    """Устав закрыт заключением: справка о каждом применённом, расхождение выводов — на разбор."""
    doc = ctx.case.charter
    refs = [EvidenceRef(doc.doc_id, doc.sha256, "text")] if doc is not None else []
    kinds = ", ".join(sorted({_CHARTER_KIND_RU.get(f.kind, f.kind) for f in ctx.heuristic_facts}))
    code = ctx.case.operation.code
    out = [
        ctx.emit("R-CHR-002", E.INFO, registry.applied_message(item, code, kinds), [registry.ref(item), *refs])
        for item in found.applied
    ]
    out += [
        ctx.emit("R-CHR-002", E.NEEDS_REVIEW, registry.skipped_message(item, why), [registry.ref(item)])
        for item, why in found.conflict[: registry.MAX_NOTES]
    ]
    if ctx.case.charter_disposition is not None:
        out.append(
            ctx.emit(
                "R-CHR-002",
                E.INFO,
                "Отметка манифеста об уставе не учитывается: устав закрыт заключением юриста из реестра",
                [],
            )
        )
    return out


def _charter_info(ctx: RuleContext, *, cleared: bool) -> list[Finding]:
    doc = ctx.case.charter
    op = ctx.catalog.get(ctx.case.operation.code)
    required = bool(op and op.charter_required)
    if doc is None:
        if not required:
            return []
        return [
            ctx.emit(
                "R-CHR-002",
                E.NOT_VERIFIED,
                f"Для операции {ctx.case.operation.code} политика доказательств требует устав; документа нет",
                [],
            )
        ]
    ref = EvidenceRef(doc.doc_id, doc.sha256, "text")
    max_chars = int(ctx.pack.get("R-CHR-002").param("charter_max_chars"))
    if len(doc.text) > max_chars:
        return [
            ctx.emit(
                "R-CHR-002",
                E.NEEDS_REVIEW,
                f"Устав слишком велик для автоматического разбора ({len(doc.text)} символов, порог {max_chars})",
                [ref],
            )
        ]
    unparsed = [f for f in ctx.charter_facts if f.kind == "unparsed_restriction"]
    if unparsed:
        return [
            ctx.emit(
                "R-CHR-002",
                E.NEEDS_REVIEW,
                f"Ограничение устава не разобрано: «{fact.quote[:200]}»",
                [fact.ref],
            )
            for fact in unparsed
        ]
    if not ctx.charter_facts:
        if cleared:
            return [
                ctx.emit(
                    "R-CHR-002",
                    E.INFO,
                    "В кейсе есть отметка, что для операции не нашли применимого ограничения. Это не вывод шаблонов",
                    [ref],
                )
            ]
        if required or (op and op.high_risk):
            return [
                ctx.emit(
                    "R-CHR-002",
                    E.NEEDS_REVIEW,
                    "Шаблоны не классифицировали устав: автоматического подтверждения нет",
                    [ref],
                )
            ]
        return [
            ctx.emit(
                "R-CHR-002",
                E.INFO,
                "Шаблоны не нашли ограничений в уставе; это не доказывает, что ограничений нет",
                [ref],
            )
        ]
    kinds = ", ".join(sorted({_CHARTER_KIND_RU.get(f.kind, f.kind) for f in ctx.charter_facts}))
    # Найденный фрагмент не доказывает, что остальной устав прочитан. Для обязательного устава
    # и для высокого риска это «на разбор», а не справка. Отметка demo «ограничений нет» (cleared)
    # по-прежнему справка: у неё нет согласующего вне стенда.
    if (required or (op and op.high_risk)) and not cleared:
        return [
            ctx.emit(
                "R-CHR-002",
                E.NEEDS_REVIEW,
                f"Найдены положения ({kinds}), но остальной текст устава шаблонами не закрыт",
                [ref],
            )
        ]
    return [ctx.emit("R-CHR-002", E.INFO, f"В уставе найдены положения: {kinds}", [ref])]


@rule("R-TXT-001")
def text_authorities(ctx: RuleContext) -> list[Finding]:
    leaf = ctx.chain.leaf
    if leaf is None:
        return []
    return [
        ctx.emit(
            "R-TXT-001",
            E.NEEDS_REVIEW,
            f"Текстовое полномочие: «{(a.text or '')[:160]}» — машинная проверка невозможна",
            [a.ref] if a.ref else [leaf.ref("number")],
        )
        for a in leaf.authorities
        if a.kind == "text"
    ]


@rule("R-PAP-001")
def paper_poa(ctx: RuleContext) -> list[Finding]:
    return [
        ctx.emit(
            "R-PAP-001",
            E.NEEDS_REVIEW,
            f"Бумажная доверенность {doc.doc_id}: нужна проверка сотрудником",
            [EvidenceRef(doc.doc_id, doc.sha256, "text", quote=doc.text[:200])],
        )
        for doc in ctx.case.paper_poas
    ]


@rule("R-SIG-001")
def signature(ctx: RuleContext) -> list[Finding]:
    out = []
    for poa in _poas_in_scope(ctx):
        result = ctx.ports.signature.verify(poa)
        ref = EvidenceRef(f"signature:{ctx.ports.signature.name}", poa.sha256, f"poa:{poa.number}", quote=result.detail)
        effect = {SignatureStatus.VERIFIED: E.SUPPORTS, SignatureStatus.INVALID: E.REFUTES}.get(
            result.status, E.NOT_VERIFIED
        )
        out.append(ctx.emit("R-SIG-001", effect, f"Подпись МЧД {poa.number}: {result.detail}", [ref]))
    return out


def run_rules(ctx: RuleContext) -> list[Finding]:
    """Все правила пакета. Исключение внутри правила — «не проверено», а не 500 и не «подтверждено»."""
    charter = ctx.case.charter
    max_chars = int(ctx.pack.get("R-CHR-002").param("charter_max_chars"))
    ctx.charter_facts = extract_charter_facts(charter) if charter and len(charter.text) <= max_chars else []
    ctx.heuristic_facts = list(ctx.charter_facts)
    # Реестр заключений юриста читает только строгий профиль: demo по-прежнему верит отметке манифеста.
    ctx.conclusion_match = (
        registry.match(ctx.conclusions, ctx.case, ctx.now) if ctx.conclusions and ctx.profile_name == "strict" else None
    )
    if ctx.conclusion_match is not None and ctx.conclusion_match.applied:
        ctx.charter_facts = registry.facts(ctx.conclusion_match.applied)
    findings: list[Finding] = []
    for rule_id in ctx.pack.rules:
        if ctx.pack.rules[rule_id].status == "retired":
            continue
        try:
            findings.extend(RULES[rule_id](ctx))
        except Exception as exc:  # noqa: BLE001 - страховка: любое падение правила закрывает проверку
            findings.append(
                ctx.emit(
                    rule_id,
                    E.NOT_VERIFIED,
                    f"Внутренняя ошибка правила {rule_id} ({type(exc).__name__}): проверка не выполнена",
                    [],
                )
            )
    findings.extend(legal_horizon(ctx, findings))
    return findings


def legal_horizon(ctx: RuleContext, findings: list[Finding]) -> list[Finding]:
    """Правило, чей нормативный акт на дату операции утратил силу, «подтверждено» не даёт.

    Его «подтверждает» уходит на разбор, пока пакет правил не пересверят с актом, который пришёл на смену.
    Каталог актов и сроков — ``norms`` в пакете правил; сама норма к правилу не дописывается.
    """
    on = ctx.case.operation.on_date
    supported = {f.rule_id for f in findings if f.effect == E.SUPPORTS}
    expired: dict[str, list[str]] = {}
    for norm in ctx.pack.norms:
        if norm.in_force_until is None or on < norm.in_force_until:
            continue
        for rule_id in norm.rules:
            if rule_id in supported:
                expired.setdefault(rule_id, []).append(f"{norm.title} (действует до {norm.in_force_until:%d.%m.%Y})")
    return [
        ctx.emit(
            rule_id,
            E.NEEDS_REVIEW,
            f"На дату операции {on:%d.%m.%Y} основание правила утратило силу: "
            + "; ".join(titles)
            + ". Правило нужно пересверить с действующей нормой",
            [],
        )
        for rule_id, titles in expired.items()
    ]
