"""Проверка кейса: граф полномочий → правила → свёртка → следующий шаг → отчёт.

Отчёт воспроизводим: ``reproducibility_hash`` считается по всему, кроме времени
формирования, поэтому одинаковый вход даёт одинаковый хеш (проверено тестом).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any

from mandat import ENGINE
from mandat.data import sha256_json
from mandat.domain.conclusion import Conclusion
from mandat.domain.graph import AuthorityChain, build_chain
from mandat.domain.model import Case, EvidenceRef, Finding, PowerOfAttorney
from mandat.domain.verdict import CHECK_LABEL_RU, VERDICT_LABEL_RU, LegalEffect, Verdict, fold, get_profile
from mandat.domain.verdict_oracle import oracle_verdict
from mandat.ports import (
    FixtureBankruptcy,
    FixtureEgrul,
    FixtureNotaryRegistry,
    FixtureRegistry,
    NotConnectedSignature,
    Ports,
)
from mandat.rules.approvals import Approvals, effective_pack
from mandat.rules.checks import RuleContext, run_rules
from mandat.rules.classifier import Classifier, default_classifier
from mandat.rules.pack import OperationCatalog, RulePack, default_catalog, default_pack
from mandat.services.env_policy import resolve_profile
from mandat.services.next_steps import SIGNAL_RULES, build_next_steps, route, strongest_objection
from mandat.services.rights import propose_right

_SEVERITY = {
    LegalEffect.REFUTES: 0,
    LegalEffect.NOT_VERIFIED: 1,
    LegalEffect.NEEDS_REVIEW: 2,
    LegalEffect.SUPPORTS: 3,
    LegalEffect.INFO: 4,
}


@dataclass(frozen=True)
class CaseReport:
    case_id: str
    verdict: Verdict
    profile: str
    findings: tuple[Finding, ...]
    checks: dict[str, str]
    chain: AuthorityChain
    warnings: tuple[str, ...]
    next_steps: tuple[dict[str, Any], ...]
    routing: dict[str, Any]
    proposed_right: dict[str, Any] | None
    operation: dict[str, Any]
    organization: dict[str, Any]
    requester: dict[str, Any]
    inputs: tuple[dict[str, str], ...]
    rule_pack: dict[str, Any]
    catalog: dict[str, Any]
    classifier: dict[str, Any]
    stand: tuple[str, ...]
    objection: str
    generated_at: str
    # Что дал реестр заключений юриста (только строгий профиль и только если у ОГРН кейса есть заключения).
    # Без заключений поля в отчёте нет, и хеш отчёта прежний.
    conclusions: dict[str, Any] | None = None

    @property
    def verdict_label(self) -> str:
        return VERDICT_LABEL_RU[self.verdict]

    def body(self) -> dict[str, Any]:
        out = self._body()
        if self.conclusions is not None:
            out["charter_conclusions"] = self.conclusions
        return out

    def _body(self) -> dict[str, Any]:
        return {
            "engine": ENGINE,
            "case_id": self.case_id,
            "verdict": self.verdict.value,
            "verdict_label": self.verdict_label,
            "profile": self.profile,
            "operation": self.operation,
            "organization": self.organization,
            "requester": self.requester,
            "chain": {
                "kind": self.chain.kind,
                "links": self.chain.describe(),
                "poa_numbers": [p.number for p in self.chain.links if p.number],
                "notes": list(self.chain.notes),
                "documents": [_document(p) for p in self.chain.links],
            },
            "checks": {
                k: {"status": self.checks[k], "label": CHECK_LABEL_RU.get(k, k)}
                for k in sorted(self.checks, key=lambda c: list(CHECK_LABEL_RU).index(c) if c in CHECK_LABEL_RU else 99)
            },
            "findings": [f.as_dict() for f in self.findings],
            "warnings": list(self.warnings),
            "next_steps": list(self.next_steps),
            "routing": self.routing,
            "proposed_right": self.proposed_right,
            "inputs": list(self.inputs),
            "rule_pack": self.rule_pack,
            "catalog": self.catalog,
            "classifier": self.classifier,
            "stand": list(self.stand),
            "objection": self.objection,
            "signals": [f.message for f in self.findings if f.effect is LegalEffect.INFO and f.rule_id in SIGNAL_RULES],
        }

    @property
    def reproducibility_hash(self) -> str:
        return sha256_json(self.body())

    def as_dict(self) -> dict[str, Any]:
        body = self.body()  # тело строится один раз: хеш воспроизводимости — от того же тела
        return {**body, "generated_at": self.generated_at, "reproducibility_hash": sha256_json(body)}


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _document(poa: PowerOfAttorney) -> dict[str, Any]:
    """Сведения о документе, на котором основаны полномочия представителя (115-ФЗ, ст. 7, п. 1, пп. 1):
    номер, дата выдачи, срок действия, кто выдал и кому. Срок «по закону» — год со дня выдачи (ст. 186 ГК РФ).
    Если МЧД подписали несколько лиц без доверенности, остальные перечислены в ``co_signers``; у МЧД с одним
    подписантом этого поля нет, и хеш отчёта у неё прежний."""
    document = {
        "number": poa.number,
        "issue_date": _iso(poa.issue_date),
        "valid_until": _iso(poa.valid_until),
        "effective_until": _iso(poa.effective_until()),
        "term_by_law": poa.valid_until is None and poa.effective_until() is not None,
        "principal_inn": poa.principal.inn,
        "signer": poa.signer.full_name,
        "representatives": [r.full_name for r in poa.representatives],
        "parent_number": poa.parent_number,
    }
    if poa.co_signers:
        document["co_signers"] = [p.full_name for p in poa.co_signers]
    return document


def _stand(profile: str, notes: list[str]) -> list[str]:
    if profile == "demo":
        notes.append("Профиль demo считает результат на фикстурах кейса. Это не допуск к операции в банке")
    elif profile == "strict":
        notes.append("Профиль strict не подтверждает полномочия по черновикам правил и снимкам из пакета кейса")
    return notes


def stand_notes(
    ports: Ports, catalog: OperationCatalog, classifier: Classifier, *, notary_answered: bool = False
) -> list[str]:
    """Честная плашка стенда: что в этой проверке заглушка, а не система банка.

    ``notary_answered`` — заглушка реестра нотариальных действий дала ответ по МЧД кейса: без ответа отчёт и так
    пишет, что с реестром не сверялось.
    """
    notes = []
    if getattr(ports.registry, "is_stub", False):
        notes.append("Реестр МЧД — заглушка: статусы взяты из пакета кейса, а не из реестра ФНС")
    if getattr(ports.signature, "is_stub", False):
        notes.append("КЭП не проверялась: СКЗИ не подключены. Подпись Ed25519 — не ГОСТ и не внешний контроль W3C")
    if notary_answered and getattr(ports.notary, "is_stub", False):
        notes.append("Реестр нотариальных действий — заглушка: ответ взят из пакета кейса, а не из ЕИС нотариата")
    if ports.egrul is None or isinstance(ports.egrul, FixtureEgrul):
        notes.append("ЕГРЮЛ — сведения из пакета кейса в нормализованном JSON, а не ответ ФНС")
    elif getattr(ports.egrul, "is_stub", False):
        notes.append("ЕГРЮЛ не подключён: выписки нет, руководитель по ЕГРЮЛ не подтверждается")
    if catalog.synthetic_codes or classifier.synthetic:
        notes.append("Коды полномочий синтетические (SYN-…), а не коды классификатора из ЕСНСИ")
    return notes


def default_ports(case: Case) -> Ports:
    return Ports(
        registry=FixtureRegistry(case.registry),
        signature=NotConnectedSignature(),
        bankruptcy=FixtureBankruptcy(case.bankruptcy),
        notary=FixtureNotaryRegistry(case.notary_registry),
        egrul=FixtureEgrul(case.egrul),
    )


def _untrusted(
    case: Case, chain: AuthorityChain, ports: Ports, trusted: frozenset[str], *, notary_answered: bool = False
) -> list[Finding]:
    """В strict фикстура не закрывает обязательный источник. Клиентский JSON это поле не задаёт.

    Реестр нотариальных действий проверяется, только если он ответил по МЧД кейса: без ответа R-SUB-010 и так
    пишет, что удостоверение с реестром не сверялось.
    """
    ref = EvidenceRef("source-trust", "0" * 64, "strict-gate")
    out: list[Finding] = []
    applicable = chain.applicable_checks(case)
    if "registry" in applicable and "registry" not in trusted:
        out.append(
            Finding(
                "R-REG-001",
                "registry",
                LegalEffect.NOT_VERIFIED,
                "Профиль strict: реестр МЧД не из доверенного источника",
                "порт реестра",
                (ref,),
            )
        )
    if "eio" in applicable and case.egrul is not None and "egrul" not in trusted:
        out.append(
            Finding(
                "R-EIO-001",
                "eio",
                LegalEffect.NOT_VERIFIED,
                "Профиль strict: снимок ЕГРЮЛ из пакета кейса не является доверенным ответом",
                "порт ЕГРЮЛ",
                (ref,),
            )
        )
    if "bankruptcy" in applicable and "bankruptcy" not in trusted:
        # Сведения о банкротстве из манифеста — слова клиента, а не ответ ЕФРСБ.
        out.append(
            Finding(
                "R-BNK-001",
                "bankruptcy",
                LegalEffect.NOT_VERIFIED,
                "Профиль strict: сведения о банкротстве не из доверенного источника (ЕФРСБ)",
                "порт ЕФРСБ",
                (ref,),
            )
        )
    if notary_answered and "notary" not in trusted:
        # Ответ реестра нотариальных действий из манифеста — слова клиента, а не ответ ЕИС нотариата.
        out.append(
            Finding(
                "R-SUB-010",
                "subdelegation",
                LegalEffect.NOT_VERIFIED,
                "Профиль strict: сведения реестра нотариальных действий не из доверенного источника (ЕИС нотариата)",
                "порт реестра нотариальных действий",
                (ref,),
            )
        )
    if "signature" in applicable and "signature" not in trusted:
        out.append(
            Finding(
                "R-SIG-001",
                "signature",
                LegalEffect.NOT_VERIFIED,
                "Профиль strict: подпись не подтверждена доверенным контуром",
                "порт подписи",
                (ref,),
            )
        )
    return out


def verify_case(
    case: Case,
    *,
    profile: str | None = None,
    ports: Ports | None = None,
    pack: RulePack | None = None,
    catalog: OperationCatalog | None = None,
    classifier: Classifier | None = None,
    advisory: list[Finding] | None = None,
    trusted_sources: frozenset[str] = frozenset(),
    now: datetime | None = None,
    conclusions: Sequence[Conclusion] = (),
    approvals: Approvals | None = None,
) -> CaseReport:
    """``advisory`` — находки модели: попадают в отчёт как справка и не влияют на вердикт (ADR-001).

    ``conclusions`` — заключения юриста по уставам из реестра банка (``api/storage.py``); их читает только
    строгий профиль (R-CHR-002). Из манифеста клиента они не приходят. ``approvals`` — набор подписанных
    утверждений правил вместо файлов из окружения: так оценка строит конфигурацию пилота
    (``eval/repeat.py``); HTTP API этот параметр не передаёт.
    """
    # Профиль проверяется серверной политикой: в pilot/prod demo недоступен ни явно, ни по умолчанию.
    prof = get_profile(resolve_profile(profile))
    catalog = catalog or default_catalog()
    # Статус «approved» — только по действующей подписанной записи юриста (rules/approvals.py), в любом профиле;
    # для правил, читающих каталог операций, запись привязана и к этому каталогу.
    pack, approval_notes = effective_pack(pack or default_pack(), now or datetime.now(UTC), approvals, catalog.sha256)
    classifier = classifier or default_classifier()
    ports = ports or default_ports(case)
    if ports.egrul is not None:
        # Выписку даёт порт ЕГРЮЛ: адаптер банка в пилоте, на стенде — выписка из пакета кейса.
        snapshot = ports.egrul.snapshot(case.organization.inn, case.operation.on_date)
        if snapshot is not case.egrul:
            case = replace(case, egrul=snapshot)
    chain = build_chain(case, max_links=int(pack.get("R-SUB-008").param("max_chain_links")))
    ctx = RuleContext(
        case=case,
        chain=chain,
        pack=pack,
        catalog=catalog,
        ports=ports,
        classifier=classifier,
        profile_name=prof.name,
        # Сверка снимков с часами — только при явно переданном моменте: синтетика демо живёт в своих датах.
        now=now,
        conclusions=tuple(conclusions),
    )
    findings = run_rules(ctx)
    if prof.name == "strict":
        findings.extend(_untrusted(case, chain, ports, trusted_sources, notary_answered=ctx.notary_answered))
    findings.extend(f for f in (advisory or []) if f.origin == "advisory")
    findings.sort(key=lambda f: (_SEVERITY[f.effect], f.rule_id, f.finding_id))
    applicable = set(chain.applicable_checks(case))
    op_spec = catalog.get(case.operation.code)
    if op_spec and op_spec.charter_required:
        applicable.add("charter")
    result = fold(findings, prof, applicable)
    warnings = list(result.warnings)
    verdict = result.verdict
    second = oracle_verdict(findings, prof, applicable)
    if second is not verdict:
        # Две независимые свёртки разошлись: это ошибка движка, решение за человеком.
        warnings.insert(
            0,
            f"Две независимые свёртки разошлись ({verdict.value} и {second.value}), кейс передан человеку",
        )
        verdict = Verdict.INSUFFICIENT_DATA
    if any(f.message.startswith("Внутренняя ошибка правила") for f in findings):
        warnings.insert(0, "Внутренняя ошибка правила: проверка не завершена, нужен разбор")
    warnings.extend(chain.notes)
    warnings.extend(case.manifest_notes)
    warnings.extend(approval_notes)
    objection = strongest_objection(verdict, findings, warnings)
    # Проверки, которые профиль не выполняет, не попадают в список действий: они уже названы в предупреждениях.
    next_steps = build_next_steps([f for f in findings if f.check not in prof.waived], verdict)
    return CaseReport(
        case_id=case.case_id,
        verdict=verdict,
        profile=prof.name,
        findings=tuple(findings),
        checks=result.checks,
        chain=chain,
        warnings=tuple(dict.fromkeys(warnings)),
        next_steps=tuple(next_steps),
        routing=route(verdict, findings, high_risk=bool(op_spec and op_spec.high_risk)),
        proposed_right=propose_right(verdict, case, chain, op_spec),
        operation={
            "code": case.operation.code,
            "name": op_spec.name if op_spec else None,
            "date": case.operation.on_date.isoformat(),
            "amount_rub": case.operation.amount_rub,
        },
        organization={
            "inn": case.organization.inn,
            "ogrn": case.organization.ogrn,
            "name": case.organization.name,
        },
        requester={"full_name": case.requester.full_name, "inn": case.requester.inn},
        inputs=case.inputs,
        rule_pack=pack.summary(),
        catalog={"catalog_id": catalog.catalog_id, "version": catalog.version, "sha256": catalog.sha256},
        classifier=classifier.summary(),
        stand=tuple(_stand(prof.name, stand_notes(ports, catalog, classifier, notary_answered=ctx.notary_answered))),
        objection=objection,
        generated_at=(now or datetime.now(UTC)).isoformat(timespec="seconds"),
        conclusions=ctx.conclusion_match.section() if ctx.conclusion_match is not None else None,
    )
