"""Façade de services du module Finance.

Finance de gestion, pas comptabilité générale (décision 09). En phase 05, elle ne
répond qu'à Sales, et à trois questions : encaisser une vente, ouvrir la dette de
ce qui reste dû, éteindre cette dette quand la vente est annulée.

Ce que ce module n'écrit **jamais** en Python :

* `sales.paid_total` — maintenu par `sale_paid_rollup` et `pa_sale_rollup` : paiements
  directs et lettrages sur la dette de la vente (ADR 0062) ;
* `debts.amount_paid`, `balance` et `status` — maintenus par `pa_rollup` depuis
  `payment_allocations`, et `balance` est une colonne générée.

La phase 06 lui ajoute le remboursement d'un retour, et la compensation d'une dette
par ce remboursement. Les dépenses arrivent en phase 07.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, NamedTuple, cast
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import cache, clock, codes
from app.core.audit import AuditAction, audit_critical
from app.core.errors import (
    BusinessRuleError,
    CogesError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
    constraint_name,
    sqlstate,
)
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.tenancy import TenantContext
from app.modules.customers import service as customers_service
from app.modules.finance.events import (
    DEBT_AGGREGATE,
    PAYMENT_AGGREGATE,
    debt_created_payload,
    debt_settled_payload,
    payment_cancelled_payload,
    payment_received_payload,
)
from app.modules.finance.models import (
    Debt,
    Payment,
    PaymentAllocation,
    SaleReturnRefund,
    Settlement,
    SettlementLine,
)
from app.modules.finance.repository import (
    DebtRepository,
    PaymentAllocationRepository,
    PaymentRepository,
    SaleReturnRefundRepository,
    SettlementLineRepository,
    SettlementRepository,
)
from app.modules.finance.schemas import (
    OFFSET_METHOD,
    AllocationInput,
    AllocationRead,
    DebtCreate,
    DebtDetail,
    DebtStatus,
    PaymentCreate,
    PaymentDetail,
    PaymentMethod,
    PaymentPart,
    PaymentRead,
    RefundMethod,
    SettlementCreate,
    SettlementLineRead,
    SettlementRead,
)
from app.modules.suppliers import service as suppliers_service

# --------------------------------------------------------------- erreurs métier


class CreditLimitExceededError(BusinessRuleError):
    code = "credit_limit_exceeded"
    default_message = "Plafond de crédit dépassé : cette vente à crédit ne peut pas être ouverte."


class CustomerRequiredForCreditError(BusinessRuleError):
    code = "customer_required_for_credit"
    default_message = "Vente à crédit : un client identifié est obligatoire."


class RefundExceedsDueError(BusinessRuleError):
    code = "refund_exceeds_due"
    default_message = "Remboursement supérieur au reste dû de ce retour."


class RefundExceedsPaidError(BusinessRuleError):
    """On ne rend pas en argent plus que le client n'a versé sur la vente (ADR 0097).

    Le cas qui l'exige : une vente payée en partie dont la dette a été abandonnée. Le
    remboursable du retour (CG041) compte la valeur des articles, pas ce qui est entré
    en caisse.
    """

    code = "refund_exceeds_paid"
    default_message = "On ne peut pas rendre plus que ce que le client a payé sur cette vente."


class PaymentAlreadyRefundedError(BusinessRuleError):
    """Annuler cet encaissement laisserait la vente avec plus de rendu que de versé (C2).

    Même code que le plafond du remboursement : c'est la même règle vue de l'autre côté,
    tenue en base par `payments_reversal_refund_guard` (`CG054`, ADR 0103).
    """

    code = "refund_exceeds_paid"
    default_message = (
        "Cet argent a déjà été rendu au client sur un retour : annulez d'abord le remboursement."
    )


class RefundRequiresOutflowError(BusinessRuleError):
    code = "refund_requires_outflow"
    default_message = (
        "Un remboursement de retour est une sortie : il ne peut pas être un encaissement."
    )


class PaymentOverAllocatedError(BusinessRuleError):
    code = "payment_over_allocated"
    default_message = (
        "Paiement sur-affecté : le montant disponible ne couvre pas cette affectation."
    )


class AllocationExceedsBalanceError(BusinessRuleError):
    code = "allocation_exceeds_balance"
    default_message = "Affectation supérieure au solde restant de la dette."


class DebtPartiallyPaidError(BusinessRuleError):
    code = "debt_partially_paid"
    default_message = (
        "Cette dette a déjà reçu un règlement : elle doit être traitée "
        "financièrement avant que la vente puisse être annulée."
    )


class DebtAlreadyClosedError(BusinessRuleError):
    code = "debt_already_closed"
    default_message = "Cette dette est soldée ou abandonnée : elle ne reçoit plus de règlement."


class AllocationDirectionMismatchError(BusinessRuleError):
    """Sens financier incompatible avec la nature de la dette.

    Ni le § 8.7 ni le § 5.5 ne posent cette règle, et `allocation_check` ne regarde
    pas `direction` — la compensation de l'ADR 0024 en dépend. Elle reste donc
    **applicative** : on ne durcit pas la base sur une contrainte que les documents
    n'écrivent pas. Elle n'en est pas moins vraie : une créance client s'éteint
    quand de l'argent entre, une dette fournisseur quand de l'argent sort.
    """

    code = "allocation_direction_mismatch"
    default_message = (
        "Sens du paiement incompatible : une créance client s'éteint par un encaissement, "
        "une dette fournisseur par un décaissement."
    )


class PaymentReferenceTakenError(BusinessRuleError):
    code = "payment_reference_taken"
    default_message = "Un paiement porte déjà cette référence."


class PaymentAlreadyCancelledError(BusinessRuleError):
    code = "payment_already_cancelled"
    default_message = "Ce paiement a déjà été annulé."


class CannotCancelAReversalError(BusinessRuleError):
    code = "cannot_cancel_a_reversal"
    default_message = (
        "Ce paiement est lui-même une annulation : il ne s'annule pas. "
        "Saisissez un nouveau paiement si nécessaire."
    )


class PaymentCancelledError(BusinessRuleError):
    code = "payment_cancelled"
    default_message = "Ce paiement est annulé, ou est une annulation : il ne s'impute plus."


class PaymentDebtWrittenOffError(BusinessRuleError):
    code = "payment_debt_written_off"
    default_message = (
        "Ce paiement est imputé sur une dette abandonnée : l'annuler rendrait la dette incohérente."
    )


class OffsetPairAmbiguousError(BusinessRuleError):
    code = "offset_pair_ambiguous"
    default_message = (
        "Impossible d'identifier l'autre moitié de cette compensation : annulation refusée."
    )


class AllocationsExceedPaymentError(ValidationFailedError):
    """Somme des affectations supérieure au versement.

    422 et non 409 : la requête se contredit elle-même, sans qu'il soit besoin de
    lire l'état de la moindre dette.
    """

    code = "allocations_exceed_payment"
    default_message = "La somme des affectations dépasse le montant du paiement."


class DuplicateAllocationError(ValidationFailedError):
    code = "duplicate_allocation"
    default_message = "La même dette apparaît deux fois dans les affectations."


class PaymentMethodDuplicatedError(ValidationFailedError):
    """Deux parts d'un même règlement par le même moyen (ADR 0141)."""

    code = "payment_method_duplicated"
    default_message = "Chaque moyen de paiement ne sert qu'une fois : additionnez les montants."


class SettlementAmountMismatchError(ValidationFailedError):
    """Les parts ne font pas la somme des factures réglées (ADR 0141)."""

    code = "settlement_amount_mismatch"
    default_message = "Les montants reçus ne font pas la somme des factures réglées."


class SettlementMixedPartiesError(ValidationFailedError):
    """Un règlement règle les factures d'une seule personne (ADR 0141)."""

    code = "settlement_mixed_parties"
    default_message = "Un règlement ne concerne qu'un seul client ou un seul fournisseur."


#: Clés étrangères composites du § 8.6 dont la violation ne peut venir que d'un
#: identifiant inexistant — ou appartenant à une autre entreprise, ce qui revient
#: au même du point de vue du client (404, jamais 403).
#:
#: Ce détour par la contrainte remplace un contrôle applicatif impossible : Sales
#: et Expenses sont **au-dessus** de Finance dans l'ordre des dépendances, Finance
#: ne peut donc pas leur demander si la pièce existe.
_FK_NOT_FOUND: dict[str, str] = {
    "payments_sale_fk": "Vente introuvable.",
    "payments_expense_fk": "Dépense introuvable.",
    "debts_sale_fk": "Vente introuvable.",
    "debts_expense_fk": "Dépense introuvable.",
    "debts_customer_fk": "Client introuvable.",
    "debts_supplier_fk": "Fournisseur introuvable.",
    "pa_debt_fk": "Dette introuvable.",
    "payments_reversal_fk": "Paiement introuvable.",
}

#: Contraintes d'unicité traduites en refus nommés.
_UNIQUE_ERRORS: dict[str, type[BusinessRuleError]] = {
    "payments_ref_uq": PaymentReferenceTakenError,
    # L'autorité sous concurrence : deux annulations simultanées, une seule passe.
    "payments_reversal_uq": PaymentAlreadyCancelledError,
}


#: SQLSTATE applicatifs levés par les triggers financiers (ADR 0023 et 0026).
#: Sans eux, ces refus arriveraient tous en `check_violation`, indistinguables.
_TRIGGER_ERRORS: dict[str, type[BusinessRuleError]] = {
    "CG030": CreditLimitExceededError,
    "CG041": RefundExceedsDueError,
    "CG042": RefundRequiresOutflowError,
    "CG043": PaymentOverAllocatedError,
    "CG044": AllocationExceedsBalanceError,
    "CG045": PaymentOverAllocatedError,
    "CG051": CannotCancelAReversalError,
    "CG052": PaymentCancelledError,
    "CG053": PaymentDebtWrittenOffError,
    "CG054": PaymentAlreadyRefundedError,
}


def _translate(exc: DBAPIError, *, details: dict[str, Any]) -> CogesError | None:
    """Traduit un refus de PostgreSQL en erreur nommée, ou rend None.

    Trois familles, dans cet ordre : les SQLSTATE applicatifs des triggers, les
    clés étrangères composites (une pièce qui n'existe pas, ou pas ici), et les
    unicités. Le texte du message n'est jamais lu — seuls le SQLSTATE et le nom de
    la contrainte sont stables (ADR 0014).
    """
    trigger_error = _TRIGGER_ERRORS.get(sqlstate(exc) or "")
    if trigger_error is not None:
        return trigger_error(details=details)

    name = constraint_name(exc) or ""
    missing = _FK_NOT_FOUND.get(name)
    if missing is not None:
        return NotFoundError(missing, details=details)

    unique_error = _UNIQUE_ERRORS.get(name)
    if unique_error is not None:
        return unique_error(details=details)
    return None


def _flush(
    session: Session,
    entity: Payment | Debt | PaymentAllocation | SaleReturnRefund | Settlement,
    *,
    details: dict[str, Any],
) -> None:
    """Pousse l'écriture, traduit le refus éventuel, puis relit la ligne.

    La relecture n'est pas une précaution : `debts.balance` est une colonne
    générée et `status` peut être réécrit par trigger. Sans `refresh`, l'API
    renverrait ce qu'on a envoyé, pas ce que la base a écrit (ADR 0018).
    """
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        named_error = _translate(exc, details=details)
        if named_error is None:
            raise
        raise named_error from exc
    session.refresh(entity)


# ------------------------------------------------------------------- lectures


def payment_reads_for_sale(
    session: Session, ctx: TenantContext, sale_id: UUID
) -> list[PaymentRead]:
    """Règlements d'une vente, annulations signalées, pour son détail et son reçu."""
    return _payment_reads(session, ctx, PaymentRepository(session, ctx).for_sale(sale_id))


def payment_reads_for_return(
    session: Session, ctx: TenantContext, sale_return_id: UUID
) -> list[PaymentRead]:
    """Décaissements d'un retour, annulations signalées."""
    return _payment_reads(session, ctx, PaymentRepository(session, ctx).for_return(sale_return_id))


def _payment_reads(
    session: Session, ctx: TenantContext, payments: Sequence[Payment]
) -> list[PaymentRead]:
    reversals = reversals_of_payments(session, ctx, [payment.id for payment in payments])
    return [
        PaymentRead(
            id=payment.id,
            direction=payment.direction,
            method=payment.method,
            amount=payment.amount,
            paid_at=payment.paid_at,
            reference=payment.reference,
            **_cancellation_fields(payment, reversals.get(payment.id)),
        )
        for payment in payments
    ]


def reversals_of_payments(
    session: Session, ctx: TenantContext, payment_ids: Sequence[UUID]
) -> dict[UUID, Payment]:
    """Contre-écriture de chaque paiement annulé d'un lot, indexée par l'origine."""
    return {
        reversal.reversal_of_payment_id: reversal
        for reversal in PaymentRepository(session, ctx).reversals_for(payment_ids)
        if reversal.reversal_of_payment_id is not None
    }


def _cancellation_fields(payment: Payment, reversal: Payment | None) -> dict[str, Any]:
    """Ce qu'un paiement dit de son annulation, ou de ce qu'il annule."""
    return {
        "cancelled": reversal is not None,
        "cancelled_at": None if reversal is None else reversal.created_at,
        "cancel_reason": None if reversal is None else reversal.cancel_reason,
        "cancellation_id": None if reversal is None else reversal.id,
        "reversal_of_payment_id": payment.reversal_of_payment_id,
    }


def debt_for_sale(session: Session, ctx: TenantContext, sale_id: UUID) -> Debt | None:
    """La dette née de cette vente, s'il y en a une."""
    return DebtRepository(session, ctx).for_sale(sale_id)


def lock_sale_debt(session: Session, ctx: TenantContext, sale_id: UUID) -> None:
    """Verrouille la dette d'une vente **avant** la vente elle-même (ADR 0062).

    Un règlement prend la dette puis la vente (`pa_sale_rollup`) ; l'annulation d'une
    vente doit suivre le même ordre, sans quoi les deux s'interbloqueraient.
    """
    DebtRepository(session, ctx).lock_for_sale(sale_id)


def debt_statuses_for_sales(
    session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]
) -> dict[UUID, DebtStatus]:
    """Statut de la dette de chaque vente qui en porte une, pour les listes de ventes."""
    statuses = DebtRepository(session, ctx).statuses_by_sale_ids(sale_ids)
    return {sale_id: cast(DebtStatus, status) for sale_id, status in statuses.items()}


def payment_methods_for_sales(
    session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]
) -> dict[UUID, list[PaymentMethod]]:
    """Moyens encaissés à la confirmation de chaque vente, pour « Dernières ventes »
    (prompt 47, bloc I ; ADR 0145) : vivants, sans compensation, un par moyen."""
    found = PaymentRepository(session, ctx).methods_by_sale(sale_ids)
    return {
        sale_id: [cast(PaymentMethod, m) for m in methods] for sale_id, methods in found.items()
    }


def open_balances_by_customer(
    session: Session, ctx: TenantContext, customer_ids: Sequence[UUID]
) -> dict[UUID, Decimal]:
    """Ce que doit chaque client du lot (dettes ouvertes), pour la liste de vente."""
    return DebtRepository(session, ctx).open_balances_by_customer(customer_ids)


def cash_left_to_refund(
    session: Session, ctx: TenantContext, sale_id: UUID, return_ids: Sequence[UUID]
) -> Decimal:
    """Argent encore remboursable sur une vente : versé, moins déjà rendu (ADR 0097).

    Versé : l'encaissement direct et ce qui a été lettré sur sa dette, en vrais
    mouvements de caisse seulement (ni compensation, ni paiement annulé). Rendu : les
    remboursements en argent de ses retours, que Sales nomme (`return_ids`).
    """
    repository = PaymentRepository(session, ctx)
    return repository.cash_received_for_sale(sale_id) - repository.cash_refunded_for_returns(
        return_ids
    )


def has_settled_payment(session: Session, ctx: TenantContext, sale_id: UUID) -> bool:
    """La vente porte-t-elle un encaissement non remboursé ?

    Le § 5.2 refuse l'annulation dans ce cas : de l'argent est entré en caisse, et
    l'effacer d'un trait de plume ferait diverger la trésorerie du réel. La
    correction passe par un retour (phase 06). Tant que les remboursements
    n'existent pas, tout encaissement compte.
    """
    return PaymentRepository(session, ctx).inflow_count_for_sale(sale_id) > 0


def sale_debt_moved(session: Session, ctx: TenantContext, sale_id: UUID) -> bool:
    """La dette de la vente a-t-elle bougé depuis la confirmation ?

    Un règlement lettré (même partiel), une compensation ou un abandon : la dette
    n'est plus celle que la confirmation a ouverte. Une vente sans dette répond non.
    Sert à « Corriger cette vente » (ADR 0119), qui ne défait que la confirmation.
    """
    debt = DebtRepository(session, ctx).for_sale(sale_id)
    return debt is not None and (debt.amount_paid > 0 or debt.status != "open")


def cancel_sale_payments(
    session: Session,
    ctx: TenantContext,
    *,
    sale_id: UUID,
    reason: str,
    ip_address: str | None = None,
) -> list[Payment]:
    """Contre-passe les encaissements de la confirmation d'une vente (ADR 0119).

    Chacun par `cancel_payment` (ADR 0038) : contre-écriture, audit critique et
    `payment.cancelled`, rien de nouveau. Aucun argent ne sort : la caisse revient à
    ce qu'elle était avant la vente. Rend les contre-écritures.
    """
    payments = PaymentRepository(session, ctx).live_inflows_for_sale(sale_id)
    return [
        cancel_payment(session, ctx, payment.id, reason=reason, ip_address=ip_address)[1]
        for payment in payments
    ]


def refunds_for_return(
    session: Session, ctx: TenantContext, sale_return_id: UUID
) -> list[SaleReturnRefund]:
    """Lettrages d'un retour : « quels remboursements pour ce retour » (§ 5.4)."""
    return list(SaleReturnRefundRepository(session, ctx).for_return(sale_return_id))


def refunds_for_payment(
    session: Session, ctx: TenantContext, payment_id: UUID
) -> list[SaleReturnRefund]:
    """Lettrages d'un paiement : « quel retour a provoqué cette sortie » (§ 5.4)."""
    return list(SaleReturnRefundRepository(session, ctx).for_payment(payment_id))


def get_payment(session: Session, ctx: TenantContext, payment_id: UUID) -> Payment:
    """Paiement du tenant courant. Celui d'une autre entreprise donne 404."""
    payment = PaymentRepository(session, ctx).get(payment_id)
    if payment is None:
        raise NotFoundError("Paiement introuvable.")
    return payment


def open_debt_for_sale(session: Session, ctx: TenantContext, sale_id: UUID) -> Debt | None:
    """La dette encore vivante née de cette vente, verrouillée.

    Verrouillée parce que la compensation qui suit va la réduire : sans ce verrou,
    deux retours concurrents liraient le même solde et l'épuiseraient deux fois. Le
    trigger `allocation_check` prend le même verrou — celui-ci ne fait que l'avancer
    pour que le refus applicatif parle du bon chiffre.
    """
    debt = DebtRepository(session, ctx).get_open_for_sale_for_update(sale_id)
    return debt


# ------------------------------------------------------------------- écritures


def record_sale_payment(
    session: Session,
    ctx: TenantContext,
    *,
    sale_id: UUID,
    amount: Decimal,
    method: PaymentMethod,
    ip_address: str | None = None,
) -> Payment:
    """Encaisse la part réglée d'une vente (§ 5.1 étape 7).

    Paiement **direct** : `sale_id` renseigné, sans dette ni allocation (§ 5.5).
    `sales.paid_total` est recalculé par `sale_paid_rollup` ; rien n'est écrit ici.
    """
    payment = PaymentRepository(session, ctx).add(
        Payment(
            company_id=ctx.company_id,
            direction="inflow",
            method=method,
            amount=amount,
            sale_id=sale_id,
            created_by=ctx.user_id,
        )
    )
    _flush(session, payment, details={"sale_id": str(sale_id)})

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="payments",
        entity_id=payment.id,
        after=_audited_payment(payment),
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.PAYMENT_RECEIVED,
        aggregate_type=PAYMENT_AGGREGATE,
        aggregate_id=payment.id,
        payload=payment_received_payload(
            payment_id=payment.id,
            amount=payment.amount,
            method=payment.method,
            sale_id=payment.sale_id,
        ),
    )
    return payment


def open_customer_debt(
    session: Session,
    ctx: TenantContext,
    *,
    sale_id: UUID,
    customer_id: UUID | None,
    principal: Decimal,
    due_date: date | None = None,
    ip_address: str | None = None,
) -> Debt:
    """Ouvre la dette du solde impayé d'une vente (§ 5.1 étape 7).

    Une vente à crédit exige un client identifié : sans nom, il n'y a personne à
    qui réclamer, et le plafond de crédit ne veut plus rien dire.

    Le plafond est vérifié deux fois, à dessein. Ici, pour nommer l'encours, le
    plafond et le montant qui ne passe pas ; et en base, par `debt_credit_limit`,
    qui est l'autorité. Ce contrôle-ci lit sans verrou : sous concurrence, il peut
    laisser passer une demande que le trigger refusera ensuite en `CG030`. C'est
    voulu — le trigger, lui, verrouille la ligne client avant de sommer l'encours
    (révision 0007), et deux caisses qui ouvrent un crédit au même client s'y
    sérialisent. Redondance assumée, dans l'esprit de l'ADR 0014.
    """
    if customer_id is None:
        raise CustomerRequiredForCreditError(details={"sale_id": str(sale_id)})

    repository = DebtRepository(session, ctx)
    limit = customers_service.get_credit_limit(session, ctx, customer_id)
    outstanding = repository.open_balance_for_customer(customer_id)
    details: dict[str, Any] = {
        "customer_id": str(customer_id),
        "requested": str(principal),
        "outstanding": str(outstanding),
        "credit_limit": None if limit is None else str(limit),
    }
    if limit is not None and outstanding + principal > limit:
        raise CreditLimitExceededError(details=details)

    debt = repository.add(
        Debt(
            company_id=ctx.company_id,
            party_type="customer",
            customer_id=customer_id,
            sale_id=sale_id,
            principal=principal,
            amount_paid=Decimal("0"),
            due_date=due_date,
            status="open",
        )
    )
    _flush(session, debt, details=details)

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="debts",
        entity_id=debt.id,
        after=_audited_debt(debt),
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.DEBT_CREATED,
        aggregate_type=DEBT_AGGREGATE,
        aggregate_id=debt.id,
        payload=debt_created_payload(
            debt_id=debt.id,
            party_type=debt.party_type,
            customer_id=customer_id,
            supplier_id=None,
            principal=debt.principal,
            sale_id=debt.sale_id,
            expense_id=None,
            due_date=debt.due_date,
        ),
    )
    return debt


def write_off_sale_debt(
    session: Session,
    ctx: TenantContext,
    *,
    sale_id: UUID,
    reason: str,
    ip_address: str | None = None,
) -> Debt | None:
    """Éteint la dette d'une vente annulée (§ 5.2 étape 4), ou ne fait rien.

    `principal` n'est jamais réécrit (§ 5.5) : la dette est close, pas effacée.
    Rend `None` si la vente n'avait pas de dette — une vente payée comptant.

    Une dette déjà partiellement réglée n'est **pas** abandonnable : l'argent reçu
    devrait d'abord être remboursé ou réaffecté. L'appelant l'apprend par le refus,
    pas par un silence.
    """
    debt = DebtRepository(session, ctx).for_sale(sale_id)
    if debt is None:
        return None
    if debt.amount_paid > 0:
        raise DebtPartiallyPaidError(
            details={"debt_id": str(debt.id), "amount_paid": str(debt.amount_paid)}
        )

    before = _audited_debt(debt)
    debt.status = "written_off"
    debt.closed_at = datetime.now(UTC)
    session.flush()
    session.refresh(debt)

    audit_critical(
        session,
        ctx,
        action=AuditAction.CANCEL,
        entity_table="debts",
        entity_id=debt.id,
        before=before,
        # `by_sale_cancel` sépare cette extinction d'un abandon choisi (ADR 0075) :
        # l'Historique raconte l'annulation de la vente, pas une dette abandonnée.
        after={**_audited_debt(debt), "reason": reason, "by_sale_cancel": True},
        ip_address=ip_address,
    )
    return debt


# -------------------------------------------------------------------- privés


def _audited_payment(payment: Payment) -> dict[str, Any]:
    """Vue d'un paiement pour l'audit : ce qui engage, rien de plus."""
    return {
        "id": str(payment.id),
        "direction": payment.direction,
        "method": payment.method,
        "amount": str(payment.amount),
        "sale_id": None if payment.sale_id is None else str(payment.sale_id),
        # La dépense payée a sa propre ligne d'historique (ADR 0075).
        "expense_id": None if payment.expense_id is None else str(payment.expense_id),
    }


def _audited_debt(debt: Debt) -> dict[str, Any]:
    """Vue d'une dette pour l'audit."""
    return {
        "id": str(debt.id),
        "customer_id": None if debt.customer_id is None else str(debt.customer_id),
        "principal": str(debt.principal),
        "amount_paid": str(debt.amount_paid),
        "status": debt.status,
        "sale_id": None if debt.sale_id is None else str(debt.sale_id),
    }


def record_return_refund(
    session: Session,
    ctx: TenantContext,
    *,
    sale_return_id: UUID,
    amount: Decimal,
    method: RefundMethod,
    reference: str | None = None,
    note: str | None = None,
    ip_address: str | None = None,
) -> tuple[Payment, SaleReturnRefund]:
    """Rembourse un retour en trésorerie (§ 5.4 étapes 2-3).

    Le paiement porte `direction = 'outflow'` et `sale_return_id` : le CHECK
    `payments_return_outflow` rejette tout encaissement rattaché à un retour (T21),
    et `payments_context_one` interdit qu'il pointe aussi la vente. Le rattachement
    fin passe par le lettrage, qui autorise l'échelonnement et le versement couvrant
    deux retours.

    Aucun événement n'est émis ici. La liste des neuf types de la V1 est fermée et
    n'a pas de `payment.sent` ; `payment.received` dirait le contraire de ce qui se
    passe. C'est `sale_return.refunded`, émis par Sales, qui porte le fait.
    """
    payment = PaymentRepository(session, ctx).add(
        Payment(
            company_id=ctx.company_id,
            direction="outflow",
            method=method,
            amount=amount,
            sale_return_id=sale_return_id,
            reference=reference,
            note=note,
            created_by=ctx.user_id,
        )
    )
    details: dict[str, Any] = {"sale_return_id": str(sale_return_id), "amount": str(amount)}
    _flush(session, payment, details=details)

    refund = SaleReturnRefundRepository(session, ctx).add(
        SaleReturnRefund(
            company_id=ctx.company_id,
            sale_return_id=sale_return_id,
            payment_id=payment.id,
            amount=amount,
        )
    )
    # C'est ce flush-ci que `refund_check` arbitre : reste dû du retour, sens du
    # paiement, et part encore libre du versement. Les trois sous verrou.
    _flush(session, refund, details=details)

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="payments",
        entity_id=payment.id,
        after=_audited_payment(payment),
        ip_address=ip_address,
    )
    return payment, refund


def record_return_offset(
    session: Session,
    ctx: TenantContext,
    *,
    sale_return_id: UUID,
    debt_id: UUID,
    amount: Decimal,
    ip_address: str | None = None,
) -> tuple[Payment, Payment]:
    """Éteint une dette du client par le remboursement qui lui est dû (ADR 0024).

    Le § 4.6 prévoit cette extinction « via `payment_allocations` », sans dire comment
    l'écrire : une allocation exige un paiement, et un paiement lié à un retour doit
    être un `outflow`. Avec les cinq moyens de paiement existants, la compensation
    s'écrirait comme une sortie de caisse qui n'a pas eu lieu, puis une entrée qui n'a
    pas eu lieu non plus.

    D'où **deux** paiements en `offset`, dans la même transaction :

    1. un `outflow` rattaché au retour et lettré dans `sale_return_refunds` — le
       retour est remboursé, `refunded_total` monte, `refund_status` suit ;
    2. un `inflow` **sans contexte**, alloué à la dette — `pa_rollup` recalcule
       `amount_paid`, `status` et `closed_at`.

    L'`inflow` ne porte pas `sale_id` : il passe par la dette, qui porte déjà `sale_id`.
    Depuis la révision 0014, `pa_sale_rollup` compte ce lettrage dans le `paid_total`
    de la vente, qui veut dire « réglé » et non « encaissé » (ADR 0062) : le reste dû
    de la vente suit celui de sa dette. L'argent, lui, n'a pas bougé.

    Les deux écritures sont marquées `offset` : la trésorerie les exclut, les lettrages
    les gardent.
    """
    details: dict[str, Any] = {
        "sale_return_id": str(sale_return_id),
        "debt_id": str(debt_id),
        "amount": str(amount),
    }

    outflow, _refund = record_return_refund(
        session,
        ctx,
        sale_return_id=sale_return_id,
        amount=amount,
        method=OFFSET_METHOD,
        note="Compensation d'une dette du client",
        ip_address=ip_address,
    )

    inflow = PaymentRepository(session, ctx).add(
        Payment(
            company_id=ctx.company_id,
            direction="inflow",
            method=OFFSET_METHOD,
            amount=amount,
            note="Compensation par un retour",
            created_by=ctx.user_id,
        )
    )
    _flush(session, inflow, details=details)

    allocation = PaymentAllocationRepository(session, ctx).add(
        PaymentAllocation(
            company_id=ctx.company_id,
            payment_id=inflow.id,
            debt_id=debt_id,
            amount=amount,
        )
    )
    _flush(session, allocation, details=details)

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="payment_allocations",
        entity_id=allocation.id,
        after={
            "id": str(allocation.id),
            "debt_id": str(debt_id),
            "payment_id": str(inflow.id),
            "amount": str(amount),
            "sale_return_id": str(sale_return_id),
        },
        ip_address=ip_address,
    )
    return outflow, inflow


# ------------------------------------------- écritures autonomes (phase 07)

#: Sens d'un versement qui éteint la dette de chaque partie. Une créance client
#: se solde quand de l'argent **entre** ; une dette fournisseur quand il **sort**.
_SETTLING_DIRECTION: dict[str, str] = {"customer": "inflow", "supplier": "outflow"}


def _allocation_total(allocations: Sequence[AllocationInput]) -> Decimal:
    return sum((item.amount for item in allocations), Decimal("0"))


def _allocate(
    session: Session,
    ctx: TenantContext,
    payment: Payment,
    allocations: Sequence[AllocationInput],
) -> list[Debt]:
    """Impute un versement sur des dettes, dans l'ordre de leurs identifiants.

    L'ordre n'est pas cosmétique : deux versements affectant les deux mêmes dettes
    en sens inverse s'interbloqueraient. Trier par `id` donne à toutes les
    transactions la même séquence de verrous — la discipline déjà tenue par
    `confirm_sale` sur les lignes de vente.

    Chaque dette est lue `FOR UPDATE` **avant** d'être comparée à l'affectation.
    Le trigger `pa_check` reprend ce verrou et reste l'autorité ; le contrôle
    applicatif ne sert qu'à nommer le solde dans le refus (ADR 0014).
    """
    repository = DebtRepository(session, ctx)
    allocation_repository = PaymentAllocationRepository(session, ctx)
    settled: list[Debt] = []

    for item in sorted(allocations, key=lambda entry: entry.debt_id):
        debt = repository.get_for_update(item.debt_id)
        if debt is None:
            raise NotFoundError("Dette introuvable.", details={"debt_id": str(item.debt_id)})

        details: dict[str, Any] = {
            "debt_id": str(debt.id),
            "balance": str(debt.balance),
            "requested": str(item.amount),
        }
        if debt.status in ("paid", "written_off"):
            raise DebtAlreadyClosedError(details={**details, "status": debt.status})
        if payment.direction != _SETTLING_DIRECTION[debt.party_type]:
            raise AllocationDirectionMismatchError(
                details={**details, "party_type": debt.party_type, "direction": payment.direction}
            )
        if item.amount > debt.balance:
            raise AllocationExceedsBalanceError(details=details)

        allocation = allocation_repository.add(
            PaymentAllocation(
                company_id=ctx.company_id,
                payment_id=payment.id,
                debt_id=debt.id,
                amount=item.amount,
            )
        )
        _flush(session, allocation, details=details)

        # `pa_rollup` vient de réécrire `amount_paid`, `status` et `closed_at` :
        # l'objet en mémoire est périmé tant qu'on ne le relit pas.
        session.refresh(debt)
        if debt.status == "paid":
            settled.append(debt)

    return settled


#: « Gérer les dettes, les dépenses et les paiements » (ADR 0099) : sans ce droit, une saisie
#: à la main n'est qu'un encaissement de dettes client (prompt 32, D1, ADR 0103).
FREE_PAYMENT_PERMISSION = "payments:update"


def record_manual_payment(
    session: Session,
    ctx: TenantContext,
    payload: PaymentCreate,
    *,
    ip_address: str | None = None,
) -> Payment:
    """Paiement saisi à la main (`POST /payments`), borné par le geste de qui le saisit.

    « Encaisser une dette » (`debts:read` + `payments:create`) ne permet que cela : une
    entrée d'argent lettrée sur des dettes — une entrée ne se lettre que sur une dette
    client. Sortir de l'argent, payer un fournisseur, régler une dépense ou encaisser sans
    dette demande `payments:update`. La caisse, elle, encaisse par la confirmation d'une
    vente, sans passer par ici.
    """
    if not ctx.has_permission(FREE_PAYMENT_PERMISSION) and (
        payload.direction != "inflow" or not payload.allocations or payload.expense_id is not None
    ):
        raise PermissionDeniedError(
            "Vous pouvez seulement encaisser une dette d'un client.",
            details={"required_permission": FREE_PAYMENT_PERMISSION},
        )
    return record_payment(session, ctx, payload, ip_address=ip_address)


def record_payment(
    session: Session,
    ctx: TenantContext,
    payload: PaymentCreate,
    *,
    ip_address: str | None = None,
    settlement_id: UUID | None = None,
) -> Payment:
    """Enregistre un encaissement ou un décaissement, et l'impute (Diagramme 5).

    L'ordre est celui du diagramme : cohérence de la demande, paiement, lettrages
    sous verrou, soldes recalculés par trigger, dettes soldées annoncées, audit
    critique, outbox. La clé d'idempotence, première étape du diagramme, est posée
    **avant** par le router — elle appartient au transport, pas à la règle.

    Le sur-paiement est refusé : la somme des affectations ne peut dépasser ni le
    versement (422, la demande se contredit) ni le solde de chaque dette (409,
    l'état refuse). Aucun avoir, aucun solde créditeur en V1.
    """
    debt_ids = [item.debt_id for item in payload.allocations]
    if len(set(debt_ids)) != len(debt_ids):
        raise DuplicateAllocationError(details={"debt_ids": [str(value) for value in debt_ids]})

    allocated = _allocation_total(payload.allocations)
    if allocated > payload.amount:
        raise AllocationsExceedPaymentError(
            details={"allocated": str(allocated), "amount": str(payload.amount)}
        )

    payment = PaymentRepository(session, ctx).add(
        Payment(
            company_id=ctx.company_id,
            direction=payload.direction,
            method=payload.method,
            amount=payload.amount,
            expense_id=payload.expense_id,
            reference=payload.reference,
            note=payload.note,
            settlement_id=settlement_id,
            created_by=ctx.user_id,
        )
    )
    if payload.paid_at is not None:
        # Sans date saisie, on laisse le `DEFAULT now()` de PostgreSQL : affecter
        # `None` enverrait un NULL sur une colonne qui n'en accepte pas.
        payment.paid_at = payload.paid_at
    _flush(session, payment, details={"amount": str(payload.amount)})

    settled = _allocate(session, ctx, payment, payload.allocations)

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="payments",
        entity_id=payment.id,
        after={
            **_audited_payment(payment),
            "allocations": [
                {"debt_id": str(item.debt_id), "amount": str(item.amount)}
                for item in payload.allocations
            ],
        },
        ip_address=ip_address,
    )

    if payment.direction == "inflow":
        # Aucun `payment.sent` dans la liste fermée des neuf événements : un
        # décaissement n'émet rien plutôt que de se faire passer pour une recette
        # (ADR 0026, décision 3).
        emit(
            session,
            ctx,
            event_type=EventType.PAYMENT_RECEIVED,
            aggregate_type=PAYMENT_AGGREGATE,
            aggregate_id=payment.id,
            payload=payment_received_payload(
                payment_id=payment.id,
                amount=payment.amount,
                method=payment.method,
                sale_id=payment.sale_id,
            ),
        )

    for debt in settled:
        emit(
            session,
            ctx,
            event_type=EventType.DEBT_SETTLED,
            aggregate_type=DEBT_AGGREGATE,
            aggregate_id=debt.id,
            payload=debt_settled_payload(
                debt_id=debt.id,
                party_type=debt.party_type,
                customer_id=debt.customer_id,
                supplier_id=debt.supplier_id,
                principal=debt.principal,
                payment_id=payment.id,
                closed_at=debt.closed_at,
            ),
        )
    return payment


# ---------------------------------------------------------------- règlements


def check_payment_parts(parts: Sequence[PaymentPart]) -> Decimal:
    """Parts d'un règlement en plusieurs moyens (ADR 0141) : chaque moyen une seule fois.

    Rend leur somme. Partagée par la confirmation d'une vente et par `record_settlement`.
    """
    methods = [part.method for part in parts]
    if len(set(methods)) != len(methods):
        raise PaymentMethodDuplicatedError(details={"methods": methods})
    return sum((part.amount for part in parts), Decimal("0"))


def _split_over_parts(
    parts: Sequence[PaymentPart], allocations: Sequence[AllocationInput]
) -> list[list[AllocationInput]]:
    """Remplit les factures part après part, dans l'ordre donné (ADR 0141).

    La première part couvre les premières factures ; la suivante reprend où elle s'est
    arrêtée. Les sommes sont égales (vérifié avant) : rien ne reste d'aucun côté.
    """
    queue: list[tuple[UUID, Decimal]] = [(item.debt_id, item.amount) for item in allocations]
    chunks: list[list[AllocationInput]] = []
    for part in parts:
        left = part.amount
        chunk: list[AllocationInput] = []
        while left > 0 and queue:
            debt_id, amount = queue[0]
            share = min(left, amount)
            chunk.append(AllocationInput(debt_id=debt_id, amount=share))
            left -= share
            if share == amount:
                queue.pop(0)
            else:
                queue[0] = (debt_id, amount - share)
        chunks.append(chunk)
    return chunks


def record_settlement(
    session: Session,
    ctx: TenantContext,
    payload: SettlementCreate,
    *,
    ip_address: str | None = None,
) -> tuple[Settlement, list[Payment]]:
    """Encaisse un client ou paie un fournisseur sur ses factures, en un ou plusieurs
    moyens (prompt 47, bloc M ; ADR 0141).

    Un règlement, puis une part = un vrai paiement (`record_payment` : lettrages sous
    verrou, audit critique, `payment.received` pour une entrée). Tout dans la transaction
    du cas d'usage : une part refusée annule tout. Les mêmes droits que `POST /payments` :
    sortir de l'argent demande `payments:update` (ADR 0103).
    """
    if payload.direction != "inflow" and not ctx.has_permission(FREE_PAYMENT_PERMISSION):
        raise PermissionDeniedError(
            "Vous pouvez seulement encaisser une dette d'un client.",
            details={"required_permission": FREE_PAYMENT_PERMISSION},
        )
    received = check_payment_parts(payload.parts)
    debt_ids = [item.debt_id for item in payload.allocations]
    if len(set(debt_ids)) != len(debt_ids):
        raise DuplicateAllocationError(details={"debt_ids": [str(value) for value in debt_ids]})
    allocated = _allocation_total(payload.allocations)
    if allocated != received:
        raise SettlementAmountMismatchError(
            details={"received": str(received), "allocated": str(allocated)}
        )

    repository = DebtRepository(session, ctx)
    parties: set[tuple[str, UUID | None, UUID | None]] = set()
    # Ce que chaque facture avait reçu avant ce règlement, lu sous le verrou (ADR 0142).
    before: dict[UUID, tuple[Decimal, Decimal, UUID | None]] = {}
    for debt_id in sorted(debt_ids):
        debt = repository.get_for_update(debt_id)
        if debt is None:
            raise NotFoundError("Dette introuvable.", details={"debt_id": str(debt_id)})
        parties.add((debt.party_type, debt.customer_id, debt.supplier_id))
        before[debt_id] = (debt.principal, debt.amount_paid, debt.sale_id)
    if len(parties) != 1:
        raise SettlementMixedPartiesError()
    party_type, customer_id, supplier_id = parties.pop()
    if payload.direction != _SETTLING_DIRECTION[party_type]:
        raise AllocationDirectionMismatchError(
            details={"party_type": party_type, "direction": payload.direction}
        )

    settlement = SettlementRepository(session, ctx).add(
        Settlement(
            company_id=ctx.company_id,
            direction=payload.direction,
            customer_id=customer_id,
            supplier_id=supplier_id,
            created_by=ctx.user_id,
        )
    )
    _flush(session, settlement, details={"direction": payload.direction})

    payments = [
        record_payment(
            session,
            ctx,
            PaymentCreate(
                direction=payload.direction,
                method=part.method,
                amount=part.amount,
                allocations=chunk,
            ),
            ip_address=ip_address,
            settlement_id=settlement.id,
        )
        for part, chunk in zip(
            payload.parts, _split_over_parts(payload.parts, payload.allocations), strict=True
        )
    ]
    _write_receipt(
        session,
        ctx,
        settlement,
        payload.allocations,
        before,
        customer_id=customer_id,
        supplier_id=supplier_id,
    )
    session.refresh(settlement)
    return settlement, payments


def _write_receipt(
    session: Session,
    ctx: TenantContext,
    settlement: Settlement,
    allocations: Sequence[AllocationInput],
    before: dict[UUID, tuple[Decimal, Decimal, UUID | None]],
    *,
    customer_id: UUID | None,
    supplier_id: UUID | None,
) -> None:
    """Numéro et lignes figées de la pièce, dans la transaction du règlement : reçu
    `RG-…` d'un client (ADR 0142), pièce de paiement `PF-…` d'un fournisseur (ADR 0144).

    Le numéro vient de `document_counters` (ADR 0021) : un ROLLBACK le rend, aucun trou.
    Les montants sont ceux de ce moment-là ; la pièce ne relira jamais les dettes.
    """
    lines = SettlementLineRepository(session, ctx)
    for position, item in enumerate(allocations):
        principal, paid_before, _ = before[item.debt_id]
        lines.add(
            SettlementLine(
                company_id=ctx.company_id,
                settlement_id=settlement.id,
                debt_id=item.debt_id,
                position=position,
                principal=principal,
                paid_before=paid_before,
                paid_now=item.amount,
                balance_after=principal - paid_before - item.amount,
            )
        )
    session.flush()
    # Lus avant de toucher au règlement : une lecture déclenche l'autoflush, et le numéro
    # ne s'écrit jamais sans le reste dû (`settlements_receipt_check`).
    balance_after = DebtRepository(session, ctx).open_balance_of_party(
        customer_id=customer_id, supplier_id=supplier_id
    )
    receipt_no = codes.next_document_number(
        session, ctx, "settlement_receipt" if customer_id is not None else "supplier_payment"
    )
    settlement.receipt_no = receipt_no
    settlement.balance_after = balance_after
    _flush(session, settlement, details={"settlement_id": str(settlement.id)})


_METHOD_ORDER = {
    method: index
    for index, method in enumerate(
        ("cash", "wave", "orange_money", "mobile_money", "bank_transfer", "card", "cheque")
    )
}


def _sale_of_debt(debts: DebtRepository, debt_id: UUID) -> UUID | None:
    debt = debts.get(debt_id)
    return None if debt is None else debt.sale_id


def get_settlement(session: Session, ctx: TenantContext, settlement_id: UUID) -> SettlementRead:
    """Un règlement de l'entreprise et ses parts ; 404 sinon (autre entreprise comprise)."""
    settlement = SettlementRepository(session, ctx).get(settlement_id)
    if settlement is None:
        raise NotFoundError("Règlement introuvable.", details={"settlement_id": str(settlement_id)})
    return build_settlement_read(session, ctx, settlement)


def customer_receipts(
    session: Session, ctx: TenantContext, customer_id: UUID, *, page: int, page_size: int
) -> tuple[list[SettlementRead], int]:
    """Les règlements à reçu d'un client, du plus récent au plus ancien (ADR 0142)."""
    rows, total = SettlementRepository(session, ctx).receipts_of_customer(
        customer_id, limit=page_size, offset=(page - 1) * page_size
    )
    return [build_settlement_read(session, ctx, row) for row in rows], total


def supplier_payment_slips(
    session: Session, ctx: TenantContext, supplier_id: UUID, *, page: int, page_size: int
) -> tuple[list[SettlementRead], int]:
    """Les paiements à pièce `PF-…` d'un fournisseur, du plus récent au plus ancien."""
    rows, total = SettlementRepository(session, ctx).slips_of_supplier(
        supplier_id, limit=page_size, offset=(page - 1) * page_size
    )
    return [build_settlement_read(session, ctx, row) for row in rows], total


def build_settlement_read(
    session: Session, ctx: TenantContext, settlement: Settlement
) -> SettlementRead:
    """Le règlement et ses parts, telles qu'elles ont été écrites."""
    payment_repository = PaymentRepository(session, ctx)
    # Les parts naissent dans la même transaction, à la même heure : l'ordre fixe des
    # moyens les rend stables d'une lecture à l'autre (écran, reçu, PDF).
    payments = sorted(
        payment_repository.of_settlement(settlement.id),
        key=lambda payment: _METHOD_ORDER.get(payment.method, len(_METHOD_ORDER)),
    )
    allocations = allocations_of_payments(session, ctx, [payment.id for payment in payments])
    # Une part annulée (ADR 0038) le dit : le reçu porte alors « annulé » (ADR 0142).
    reversals = {
        reversal.reversal_of_payment_id: reversal
        for reversal in payment_repository.reversals_for([payment.id for payment in payments])
        if reversal.reversal_of_payment_id is not None
    }
    lines = SettlementLineRepository(session, ctx).of_settlement(settlement.id)
    debts = DebtRepository(session, ctx)
    sale_of = {line.debt_id: _sale_of_debt(debts, line.debt_id) for line in lines}
    return SettlementRead(
        receipt_no=settlement.receipt_no,
        created_by=settlement.created_by,
        balance_after=settlement.balance_after,
        lines=[
            SettlementLineRead(
                debt_id=line.debt_id,
                sale_id=sale_of[line.debt_id],
                principal=line.principal,
                paid_before=line.paid_before,
                paid_now=line.paid_now,
                balance_after=line.balance_after,
            )
            for line in lines
        ],
        id=settlement.id,
        direction=settlement.direction,
        customer_id=settlement.customer_id,
        supplier_id=settlement.supplier_id,
        amount=sum((payment.amount for payment in payments), Decimal("0")),
        created_at=settlement.created_at,
        payments=[
            build_payment_detail(
                payment, allocations.get(payment.id, []), reversals.get(payment.id)
            )
            for payment in payments
        ],
    )


def create_debt(
    session: Session,
    ctx: TenantContext,
    payload: DebtCreate,
    *,
    delivery: bool = False,
    ip_address: str | None = None,
) -> Debt:
    """Ouvre une dette à la main : engagement fournisseur, ou créance hors vente.

    `delivery` : la dette porte une livraison reçue, qui prend son numéro (ADR 0161).

    Le tiers est vérifié par sa façade — Customers et Suppliers sont **sous**
    Finance, elle a le droit de les interroger. La pièce d'origine facultative
    (`expense_id`), elle, appartient à un module situé **au-dessus** : c'est la clé
    étrangère composite qui la valide, et sa violation ressort en 404.
    """
    details: dict[str, Any] = {
        "party_type": payload.party_type,
        "principal": str(payload.principal),
    }

    if payload.party_type == "customer" and payload.customer_id is not None:
        customers_service.assert_exists(session, ctx, payload.customer_id)
        limit = customers_service.get_credit_limit(session, ctx, payload.customer_id)
        outstanding = DebtRepository(session, ctx).open_balance_for_customer(payload.customer_id)
        details |= {
            "customer_id": str(payload.customer_id),
            "outstanding": str(outstanding),
            "credit_limit": None if limit is None else str(limit),
        }
        if limit is not None and outstanding + payload.principal > limit:
            raise CreditLimitExceededError(details=details)
    elif payload.supplier_id is not None:
        suppliers_service.assert_exists(session, ctx, payload.supplier_id)
        details["supplier_id"] = str(payload.supplier_id)

    debt = DebtRepository(session, ctx).add(
        Debt(
            company_id=ctx.company_id,
            party_type=payload.party_type,
            customer_id=payload.customer_id,
            supplier_id=payload.supplier_id,
            expense_id=payload.expense_id,
            delivery_no=(
                codes.next_document_number(session, ctx, "supplier_delivery") if delivery else None
            ),
            principal=payload.principal,
            amount_paid=Decimal("0"),
            due_date=payload.due_date,
            status="open",
        )
    )
    _flush(session, debt, details=details)

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="debts",
        entity_id=debt.id,
        after=_audited_debt(debt),
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.DEBT_CREATED,
        aggregate_type=DEBT_AGGREGATE,
        aggregate_id=debt.id,
        payload=debt_created_payload(
            debt_id=debt.id,
            party_type=debt.party_type,
            customer_id=debt.customer_id,
            supplier_id=debt.supplier_id,
            principal=debt.principal,
            sale_id=debt.sale_id,
            expense_id=debt.expense_id,
            due_date=debt.due_date,
        ),
    )
    return debt


def write_off_debt(
    session: Session,
    ctx: TenantContext,
    debt_id: UUID,
    *,
    reason: str,
    ip_address: str | None = None,
) -> Debt:
    """Abandonne une créance : renonciation à un actif, donc audit critique.

    `principal` n'est **jamais** réécrit (§ 5.5) : la dette est close, pas effacée,
    et son reste dû reste lisible. `closed_at` est renseigné, sans quoi le `CHECK`
    `debts_closed_coherent` refuserait le statut.

    Une dette déjà partiellement réglée **est** abandonnable, contrairement à
    `write_off_sale_debt` : renoncer au reliquat d'un client qui a payé la moitié
    puis disparu est le cas réel. L'autre fonction sert l'annulation d'une vente,
    où de l'argent reçu doit d'abord être rendu — deux gestes, deux règles.

    Aucun événement : `debt.settled` dirait qu'elle a été réglée. Elle ne l'a pas été.
    """
    debt = DebtRepository(session, ctx).get_for_update(debt_id)
    if debt is None:
        raise NotFoundError("Dette introuvable.")
    if debt.status in ("paid", "written_off"):
        raise DebtAlreadyClosedError(details={"debt_id": str(debt.id), "status": debt.status})

    before = _audited_debt(debt)
    debt.status = "written_off"
    debt.closed_at = datetime.now(UTC)
    session.flush()
    session.refresh(debt)

    audit_critical(
        session,
        ctx,
        action=AuditAction.CANCEL,
        entity_table="debts",
        entity_id=debt.id,
        before=before,
        after={**_audited_debt(debt), "reason": reason},
        ip_address=ip_address,
    )
    # Sans événement, le worker ne viderait pas le tableau de bord : les créances
    # ouvertes y resteraient jusqu'au TTL (ADR 0061).
    cache.invalidate_after_commit(session, ctx.company_id, cache.DASHBOARD_KEY)
    return debt


# ------------------------------------------- annulation d'un paiement (phase 10)

#: Sens de la contre-écriture. Le trigger `payment_reversal_check` le réécrit de
#: toute façon depuis l'origine ; le poser ici évite d'envoyer un NULL.
_OPPOSITE_DIRECTION: dict[str, str] = {"inflow": "outflow", "outflow": "inflow"}


def cancel_payment(
    session: Session,
    ctx: TenantContext,
    payment_id: UUID,
    *,
    reason: str,
    ip_address: str | None = None,
) -> tuple[Payment, Payment]:
    """Annule un paiement erroné par contre-écriture (ADR 0038).

    Rien n'est modifié ni supprimé : une ligne `payments` de sens opposé, même
    montant et même moyen, pointe l'origine par `reversal_of_payment_id`. Les
    rollups ne somment plus que les lettrages vivants ; le trigger
    `payment_reversal_rollup` recalcule, sous verrou, les dettes (qui repassent
    `open` ou `partially_paid`, `closed_at` remis à NULL), les retours
    (`refunded_total`, `refund_status`) et la vente (`paid_total`).

    Une compensation (`offset`) s'annule **par paire** : ses deux moitiés sont nées
    ensemble, et n'en annuler qu'une laisserait un retour remboursé par une dette
    qui ne baisse plus, ou l'inverse.

    Les contrôles applicatifs ne font que nommer le refus : `payments_reversal_uq`
    reste l'autorité quand deux annulations se croisent (même leçon que l'ADR 0017).

    Verrous, toujours dans l'ordre des ids : les paiements d'origine, **puis** les
    dettes, avant d'en photographier le « before » de l'audit. Les triggers prennent
    les mêmes verrous ; les avancer ici garantit que l'audit décrit l'état que
    l'annulation a réellement verrouillé, et non celui qu'un paiement concurrent
    s'apprêtait à changer (ADR 0039).

    Renvoie le paiement d'origine et sa contre-écriture.
    """
    repository = PaymentRepository(session, ctx)
    payment = get_payment(session, ctx, payment_id)
    details: dict[str, Any] = {"payment_id": str(payment.id)}

    if payment.reversal_of_payment_id is not None:
        raise CannotCancelAReversalError(details=details)

    targets = [payment]
    if payment.method == OFFSET_METHOD:
        partners = repository.offset_partners(payment)
        if len(partners) != 1:
            raise OffsetPairAmbiguousError(details={**details, "candidates": len(partners)})
        targets.append(partners[0])
    # Même discipline de verrous que `_allocate` : toujours dans l'ordre des ids.
    targets.sort(key=lambda entry: entry.id)
    target_ids = [target.id for target in targets]

    # Contrôlé **après** le verrou : une annulation concurrente, désormais commitée,
    # est vue ici et nommée, au lieu de buter plus loin sur l'index unique.
    repository.lock_for_update(target_ids)
    for target in targets:
        if repository.reversal_of(target.id) is not None:
            raise PaymentAlreadyCancelledError(details={"payment_id": str(target.id)})

    allocations = PaymentAllocationRepository(session, ctx).for_payments(target_ids)
    refunds = [
        refund
        for target in targets
        for refund in SaleReturnRefundRepository(session, ctx).for_payment(target.id)
    ]
    debt_repository = DebtRepository(session, ctx)
    debt_ids = sorted({allocation.debt_id for allocation in allocations})
    debts = [
        debt for debt in (debt_repository.get_for_update(debt_id) for debt_id in debt_ids) if debt
    ]
    debts_before = [_audited_debt(debt) for debt in debts]

    reversals: dict[UUID, Payment] = {}
    for target in targets:
        reversal = repository.add(
            Payment(
                company_id=ctx.company_id,
                direction=_OPPOSITE_DIRECTION[target.direction],
                method=target.method,
                amount=target.amount,
                reversal_of_payment_id=target.id,
                cancel_reason=reason.strip(),
                created_by=ctx.user_id,
            )
        )
        _flush(session, reversal, details={"payment_id": str(target.id)})
        reversals[target.id] = reversal

    # `payment_reversal_rollup` vient de réécrire les soldes : relire.
    for debt in debts:
        session.refresh(debt)

    audit_critical(
        session,
        ctx,
        action=AuditAction.CANCEL,
        entity_table="payments",
        entity_id=payment.id,
        before={
            "payments": [{**_audited_payment(target), "cancelled": False} for target in targets],
            "debts": debts_before,
        },
        after={
            "payments": [
                {
                    **_audited_payment(target),
                    "cancelled": True,
                    "cancellation_id": str(reversals[target.id].id),
                }
                for target in targets
            ],
            "debts": [_audited_debt(debt) for debt in debts],
            # Soldes de Sales, que Finance ne lit pas (ordre des dépendances) : ce
            # qui revient en arrière est dit par les lettrages neutralisés.
            "refunds_reverted": [
                {"sale_return_id": str(refund.sale_return_id), "amount": str(refund.amount)}
                for refund in refunds
            ],
            "reason": reason.strip(),
        },
        ip_address=ip_address,
    )

    for target in targets:
        emit(
            session,
            ctx,
            event_type=EventType.PAYMENT_CANCELLED,
            aggregate_type=PAYMENT_AGGREGATE,
            aggregate_id=target.id,
            payload=payment_cancelled_payload(
                payment_id=target.id,
                cancellation_id=reversals[target.id].id,
                direction=target.direction,
                method=target.method,
                amount=target.amount,
                sale_id=target.sale_id,
                debt_ids=sorted(
                    {item.debt_id for item in allocations if item.payment_id == target.id}
                ),
                sale_return_ids=sorted(
                    {item.sale_return_id for item in refunds if item.payment_id == target.id}
                ),
            ),
        )
    return payment, reversals[payment.id]


# ---------------------------------------------- lectures paginées (phase 07)


def get_debt(session: Session, ctx: TenantContext, debt_id: UUID) -> Debt:
    """Dette du tenant courant. Celle d'une autre entreprise donne 404."""
    debt = DebtRepository(session, ctx).get(debt_id)
    if debt is None:
        raise NotFoundError("Dette introuvable.")
    return debt


def list_payments(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    direction: str | None = None,
    period_from: datetime | None = None,
    period_to: datetime | None = None,
) -> tuple[Sequence[Payment], int]:
    repository = PaymentRepository(session, ctx)
    items = repository.page_filtered(
        page=page,
        page_size=page_size,
        direction=direction,
        period_from=period_from,
        period_to=period_to,
    )
    total = repository.count_filtered(
        direction=direction, period_from=period_from, period_to=period_to
    )
    return items, total


def list_debts(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    party_type: str | None = None,
    status: str | None = None,
    overdue: bool = False,
    customer_id: UUID | None = None,
    supplier_id: UUID | None = None,
) -> tuple[Sequence[Debt], int]:
    """Page de dettes. `overdue` borne sur aujourd'hui, pas sur une date saisie.

    `customer_id` / `supplier_id` servent les fiches client et fournisseur (ADR 0050).
    """
    repository = DebtRepository(session, ctx)
    overdue_on = clock.today_utc() if overdue else None
    filters: dict[str, Any] = {
        "party_type": party_type,
        "status": status,
        "overdue_on": overdue_on,
        "customer_id": customer_id,
        "supplier_id": supplier_id,
    }
    items = repository.page_filtered(page=page, page_size=page_size, **filters)
    total = repository.count_filtered(**filters)
    return items, total


def allocations_of_payments(
    session: Session, ctx: TenantContext, payment_ids: Sequence[UUID]
) -> dict[UUID, list[PaymentAllocation]]:
    """Affectations d'un lot de versements, groupées — une requête, pas N."""
    grouped: dict[UUID, list[PaymentAllocation]] = {}
    for allocation in PaymentAllocationRepository(session, ctx).for_payments(payment_ids):
        grouped.setdefault(allocation.payment_id, []).append(allocation)
    return grouped


def allocations_of_debts(
    session: Session, ctx: TenantContext, debt_ids: Sequence[UUID]
) -> dict[UUID, list[PaymentAllocation]]:
    """Règlements reçus par un lot de dettes, groupés."""
    grouped: dict[UUID, list[PaymentAllocation]] = {}
    for allocation in PaymentAllocationRepository(session, ctx).for_debts(debt_ids):
        grouped.setdefault(allocation.debt_id, []).append(allocation)
    return grouped


def build_payment_detail(
    payment: Payment,
    allocations: Sequence[PaymentAllocation],
    reversal: Payment | None = None,
) -> PaymentDetail:
    """Vue publique d'un paiement, ses affectations et son annulation comprises."""
    return PaymentDetail(
        id=payment.id,
        direction=payment.direction,
        method=payment.method,
        amount=payment.amount,
        paid_at=payment.paid_at,
        sale_id=payment.sale_id,
        expense_id=payment.expense_id,
        sale_return_id=payment.sale_return_id,
        reference=payment.reference,
        note=payment.note,
        created_at=payment.created_at,
        allocations=[AllocationRead.model_validate(item) for item in allocations],
        **_cancellation_fields(payment, reversal),
    )


def party_names_of_debts(
    session: Session, ctx: TenantContext, debts: Sequence[Debt]
) -> dict[UUID, str]:
    """Nom du tiers de chaque dette, par les façades Customers et Suppliers (ADR 0053).

    Deux requêtes pour une page entière, pas une par ligne. Un tiers supprimé est
    absent du résultat : la dette reste listée, sans nom.
    """
    customers = customers_service.names_by_ids(
        session, ctx, list({d.customer_id for d in debts if d.customer_id is not None})
    )
    suppliers = suppliers_service.names_by_ids(
        session, ctx, list({d.supplier_id for d in debts if d.supplier_id is not None})
    )
    names: dict[UUID, str] = {}
    for debt in debts:
        party_id = debt.customer_id or debt.supplier_id
        name = (customers if debt.customer_id else suppliers).get(party_id) if party_id else None
        if name is not None:
            names[debt.id] = name
    return names


def build_debt_detail(
    debt: Debt, allocations: Sequence[PaymentAllocation], party_name: str | None = None
) -> DebtDetail:
    """Vue publique d'une dette, ses règlements compris."""
    return DebtDetail(
        party_name=party_name,
        id=debt.id,
        party_type=debt.party_type,
        customer_id=debt.customer_id,
        supplier_id=debt.supplier_id,
        sale_id=debt.sale_id,
        expense_id=debt.expense_id,
        principal=debt.principal,
        amount_paid=debt.amount_paid,
        balance=debt.balance,
        due_date=debt.due_date,
        status=debt.status,
        closed_at=debt.closed_at,
        created_at=debt.created_at,
        allocations=[AllocationRead.model_validate(item) for item in allocations],
    )


# ------------------------------------- façades de restitution (bande E)


def cash_summary(
    session: Session, ctx: TenantContext, *, period_from: datetime, period_to: datetime
) -> dict[str, Decimal]:
    """Encaissé et décaissé de la période, compensations exclues (ADR 0024)."""
    return PaymentRepository(session, ctx).cash_totals(period_from=period_from, period_to=period_to)


def paid_by_sales(
    session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]
) -> dict[UUID, dict[str, Decimal]]:
    """Encaissé à la vente, par vente puis par moyen (export des ventes, ADR 0114)."""
    paid: dict[UUID, dict[str, Decimal]] = {}
    for sale_id, method, total in PaymentRepository(session, ctx).paid_by_sales(sale_ids):
        paid.setdefault(sale_id, {})[method] = total
    return paid


class OpenDebt(NamedTuple):
    """Une dette encore ouverte, pour l'ancienneté de l'export des dettes (ADR 0114)."""

    party_type: str
    party_id: UUID
    principal: Decimal
    balance: Decimal
    opened_at: datetime
    due_date: date | None


class StatementMovement(NamedTuple):
    """Un mouvement du compte d'un client (ADR 0143), en montant positif.

    `kind` : `invoice` (la dette naît, le client doit plus), `payment` (règlement),
    `offset` (retour déduit de la dette), `payment_cancelled` (un règlement ou une
    déduction annulés : la dette remonte), `write_off` (dette abandonnée ou vente
    annulée : le reste s'éteint). `debit` dit si le client doit plus après.
    """

    at: datetime
    kind: str
    amount: Decimal
    debt_id: UUID
    sale_id: UUID | None
    method: str | None = None
    settlement_id: UUID | None = None
    receipt_no: str | None = None

    @property
    def debit(self) -> bool:
        return self.kind in ("invoice", "payment_cancelled")


#: Ordre d'un même instant : la dette avant ce qui la règle, l'annulation après.
_STATEMENT_ORDER = {"invoice": 0, "payment": 1, "offset": 1, "payment_cancelled": 2, "write_off": 3}


def customer_statement_movements(
    session: Session, ctx: TenantContext, customer_id: UUID
) -> list[StatementMovement]:
    """Tous les mouvements des dettes d'un client, du plus ancien au plus récent."""
    return statement_movements(session, ctx, customer_id=customer_id)


def statement_movements(
    session: Session,
    ctx: TenantContext,
    *,
    customer_id: UUID | None = None,
    supplier_id: UUID | None = None,
) -> list[StatementMovement]:
    """Tous les mouvements des dettes d'un client ou d'un fournisseur (ADR 0143, 0144),
    du plus ancien au plus récent.

    Lus dans les dettes et leurs lettrages, jamais recalculés autrement : la somme des
    mouvements d'une dette est son reste dû, et la somme de tout est
    `open_balance_of_party` (testé). Une dette abandonnée s'éteint de son reste.
    """
    if (customer_id is None) == (supplier_id is None):
        raise ValueError("Exactement un client ou un fournisseur.")
    debts = DebtRepository(session, ctx).all_of_party(
        customer_id=customer_id, supplier_id=supplier_id
    )
    allocations = PaymentAllocationRepository(session, ctx).for_debts([d.id for d in debts])
    payment_repository = PaymentRepository(session, ctx)
    payment_ids = list({allocation.payment_id for allocation in allocations})
    payments = {payment.id: payment for payment in payment_repository.by_ids(payment_ids)}
    reversals = {
        reversal.reversal_of_payment_id: reversal
        for reversal in payment_repository.reversals_for(payment_ids)
    }
    receipt_nos = SettlementRepository(session, ctx).receipt_nos(
        list({p.settlement_id for p in payments.values() if p.settlement_id is not None})
    )
    sale_of = {debt.id: debt.sale_id for debt in debts}

    moves: list[StatementMovement] = [
        StatementMovement(debt.created_at, "invoice", debt.principal, debt.id, debt.sale_id)
        for debt in debts
    ]
    for allocation in allocations:
        payment = payments[allocation.payment_id]
        moves.append(
            StatementMovement(
                payment.paid_at,
                "offset" if payment.method == "offset" else "payment",
                allocation.amount,
                allocation.debt_id,
                sale_of[allocation.debt_id],
                payment.method,
                payment.settlement_id,
                receipt_nos.get(payment.settlement_id) if payment.settlement_id else None,
            )
        )
        reversal = reversals.get(payment.id)
        if reversal is not None:
            moves.append(
                StatementMovement(
                    reversal.paid_at,
                    "payment_cancelled",
                    allocation.amount,
                    allocation.debt_id,
                    sale_of[allocation.debt_id],
                    payment.method,
                    payment.settlement_id,
                    receipt_nos.get(payment.settlement_id) if payment.settlement_id else None,
                )
            )
    for debt in debts:
        if debt.status == "written_off" and debt.closed_at is not None and debt.balance > 0:
            moves.append(
                StatementMovement(debt.closed_at, "write_off", debt.balance, debt.id, debt.sale_id)
            )
    moves.sort(key=lambda move: (move.at, _STATEMENT_ORDER[move.kind]))
    return moves


def debts_by_ids(
    session: Session, ctx: TenantContext, debt_ids: Sequence[UUID]
) -> dict[UUID, Debt]:
    """Dettes de l'entreprise de ce lot, par identifiant (pièce fournisseur, ADR 0144)."""
    return {debt.id: debt for debt in DebtRepository(session, ctx).by_ids(list(debt_ids))}


def open_debts_of_party(
    session: Session,
    ctx: TenantContext,
    *,
    customer_id: UUID | None = None,
    supplier_id: UUID | None = None,
) -> Sequence[Debt]:
    """Dettes non soldées d'un client (ou d'un fournisseur), la plus ancienne d'abord :
    les factures qu'« Encaisser » propose de régler (ADR 0140)."""
    if (customer_id is None) == (supplier_id is None):
        raise ValueError("Exactement un client ou un fournisseur.")
    return DebtRepository(session, ctx).open_of_party(
        customer_id=customer_id, supplier_id=supplier_id
    )


def open_debts(session: Session, ctx: TenantContext) -> list[OpenDebt]:
    """Toutes les dettes ouvertes (clients et fournisseurs), la plus ancienne d'abord."""
    return [
        OpenDebt(
            party_type=debt.party_type,
            party_id=debt.customer_id or debt.supplier_id,  # type: ignore[arg-type]
            principal=debt.principal,
            balance=debt.balance,
            opened_at=debt.created_at,
            due_date=debt.due_date,
        )
        for debt in DebtRepository(session, ctx).open_debts()
        if (debt.customer_id or debt.supplier_id) is not None
    ]


def cash_journal_count(
    session: Session, ctx: TenantContext, *, period_from: datetime, period_to: datetime
) -> int:
    """Nombre de lignes du journal de caisse de la période (écran 21, par pages)."""
    return PaymentRepository(session, ctx).count_journal(
        period_from=period_from, period_to=period_to
    )


def daily_cash(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: datetime,
    period_to: datetime,
    timezone: str,
) -> list[tuple[date, str, Decimal]]:
    """Série jour × sens, dans le fuseau de l'entreprise."""
    rows = PaymentRepository(session, ctx).daily_cash(
        period_from=period_from, period_to=period_to, timezone=timezone
    )
    return [(row[0], row[1], Decimal(row[2])) for row in rows]


def paid_by_expenses(
    session: Session, ctx: TenantContext, expense_ids: Sequence[UUID]
) -> dict[UUID, Decimal]:
    """Montant réellement décaissé pour chaque dépense (paiements vivants seulement)."""
    return PaymentRepository(session, ctx).paid_by_expenses(expense_ids)


def cash_on_hand(session: Session, ctx: TenantContext) -> Decimal:
    """« Dans la caisse » : tout ce qui est entré moins sorti depuis le début (ADR 0070)."""
    return PaymentRepository(session, ctx).cash_balance()


class LargestCustomerDebt(NamedTuple):
    """Le client qui doit le plus (carte « À surveiller » de l'accueil)."""

    customer_id: UUID
    balance: Decimal
    oldest_open_at: datetime


def open_customer_count(session: Session, ctx: TenantContext) -> int:
    """Nombre de clients qui doivent encore quelque chose."""
    return DebtRepository(session, ctx).open_customer_count()


def largest_open_customer_debt(session: Session, ctx: TenantContext) -> LargestCustomerDebt | None:
    """Le client à l'encours le plus élevé, et depuis quand il doit ; `None` si personne."""
    found = DebtRepository(session, ctx).largest_open_customer_debt()
    return None if found is None else LargestCustomerDebt(*found)


def open_debt_totals(session: Session, ctx: TenantContext) -> dict[str, Decimal]:
    """Créances clients et dettes fournisseurs encore ouvertes, à l'instant t."""
    return DebtRepository(session, ctx).open_totals_by_party()


#: Plafond d'alertes de dettes par entreprise et par passage.
DUE_DEBT_SCAN_LIMIT = 200


def debts_due(
    session: Session, ctx: TenantContext, *, on: date | None = None, limit: int | None = None
) -> Sequence[Debt]:
    """Dettes encore ouvertes dont l'échéance est atteinte, la plus ancienne d'abord.

    Façade lecture seule pour les alertes de la phase 08. `on` vaut aujourd'hui par
    défaut ; le paramètre existe pour que les tests puissent fixer la date sans geler
    l'horloge du processus.
    """
    reference = on or clock.today_utc()
    return DebtRepository(session, ctx).due_on_or_before(
        reference, limit=limit or DUE_DEBT_SCAN_LIMIT
    )


# ------------------------------------------------- clients et fournisseurs (ADR 0072)


class PartyDebtSummary(NamedTuple):
    """Ce qu'une personne doit (ou ce qu'on lui doit), pour les écrans 13 à 16."""

    owed: Decimal
    oldest_open_at: datetime | None
    nearest_due: date | None
    last_at: datetime


class PersonPayment(NamedTuple):
    """Un versement d'une personne, et la dette qu'il règle s'il en règle une."""

    payment: Payment
    debt_id: UUID | None
    debt_sale_id: UUID | None
    debt_created_at: datetime | None


def debt_summaries(
    session: Session, ctx: TenantContext, party_type: str
) -> dict[UUID, PartyDebtSummary]:
    """Résumé des dettes de chaque client (ou fournisseur) qui en a eu une."""
    rows = DebtRepository(session, ctx).summaries_by_party(party_type)
    return {
        party_id: PartyDebtSummary(
            owed=Decimal(row.owed),
            oldest_open_at=row.oldest_open_at,
            nearest_due=row.nearest_due,
            last_at=row.last_at,
        )
        for party_id, row in rows.items()
    }


def supplier_totals_since(
    session: Session, ctx: TenantContext, supplier_id: UUID, since: datetime
) -> tuple[Decimal, int]:
    """Acheté chez ce fournisseur depuis `since` : montant et nombre de dettes ouvertes."""
    return DebtRepository(session, ctx).supplier_totals_since(supplier_id, since)


def supplier_debts_page(
    session: Session, ctx: TenantContext, supplier_id: UUID, *, page: int, page_size: int
) -> tuple[Sequence[Debt], int]:
    """Dettes d'un fournisseur, la plus récente d'abord."""
    return DebtRepository(session, ctx).page_of_supplier(
        supplier_id, page=page, page_size=page_size
    )


def supplier_debt_ids(session: Session, ctx: TenantContext, supplier_id: UUID) -> list[UUID]:
    """Toutes les dettes d'un fournisseur, pour retrouver ses livraisons."""
    return DebtRepository(session, ctx).ids_of_supplier(supplier_id)


def person_payments_page(
    session: Session,
    ctx: TenantContext,
    *,
    customer_id: UUID | None = None,
    supplier_id: UUID | None = None,
    sale_ids: Sequence[UUID] = (),
    page: int,
    page_size: int,
) -> tuple[list[PersonPayment], int]:
    """Versements vivants d'un client (entrées) ou d'un fournisseur (sorties).

    Ceux d'un client portent une de ses ventes (`sale_ids`) ou règlent une de ses
    dettes ; ceux d'un fournisseur règlent une de ses dettes. Chacun dit la première
    dette qu'il règle, pour que l'écran nomme la vente ou la livraison payée.
    """
    if (customer_id is None) == (supplier_id is None):
        raise ValueError("un client ou un fournisseur, l'un des deux")
    debt_filter = (
        Debt.customer_id == customer_id
        if customer_id is not None
        else Debt.supplier_id == supplier_id
    )
    payments, total = PaymentRepository(session, ctx).page_of_person(
        direction="inflow" if customer_id is not None else "outflow",
        debt_filter=debt_filter,
        sale_ids=sale_ids if customer_id is not None else (),
        page=page,
        page_size=page_size,
    )
    allocations = PaymentAllocationRepository(session, ctx).for_payments([p.id for p in payments])
    first_debt: dict[UUID, UUID] = {}
    for allocation in allocations:
        first_debt.setdefault(allocation.payment_id, allocation.debt_id)
    debts = {
        debt.id: debt
        for debt in DebtRepository(session, ctx).by_ids(list(set(first_debt.values())))
    }
    rows = []
    for payment in payments:
        debt_id = first_debt.get(payment.id)
        debt = debts.get(debt_id) if debt_id is not None else None
        rows.append(
            PersonPayment(
                payment=payment,
                debt_id=debt.id if debt else None,
                debt_sale_id=debt.sale_id if debt else None,
                debt_created_at=debt.created_at if debt else None,
            )
        )
    return rows, total


# ------------------------------------------------ l'argent et la caisse (écrans 17 et 21)


def hourly_cash(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: datetime,
    period_to: datetime,
    timezone: str,
) -> list[tuple[datetime, str, Decimal]]:
    """Série heure locale × sens, hors compensations et annulations (écran 17)."""
    rows = PaymentRepository(session, ctx).hourly_cash(
        period_from=period_from, period_to=period_to, timezone=timezone
    )
    return [(row[0], row[1], Decimal(row[2])) for row in rows]


def cash_by_method(
    session: Session, ctx: TenantContext, *, period_from: datetime, period_to: datetime
) -> dict[str, Decimal]:
    """Entré moins sorti de la période, par moyen de paiement (écran 21)."""
    net: dict[str, Decimal] = {}
    for method, direction, total in PaymentRepository(session, ctx).cash_by_method(
        period_from=period_from, period_to=period_to
    ):
        signed = Decimal(total) if direction == "inflow" else -Decimal(total)
        net[method] = net.get(method, Decimal("0")) + signed
    return net


class CashLine(NamedTuple):
    """Une ligne de la caisse, et ce qu'elle concerne (écran 21).

    `source` est le paiement qui dit de quoi il s'agit : le paiement lui-même, ou
    celui qu'une annulation contre-passe — l'annulation n'a pas d'autre sujet que lui.
    """

    payment: Payment
    source: Payment
    cancelled: bool
    debt_party: str | None
    party_id: UUID | None
    debt_sale_id: UUID | None


def cash_journal(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: datetime,
    period_to: datetime,
    limit: int,
    offset: int = 0,
) -> list[CashLine]:
    """Mouvements de la période, annulés et annulations compris, le plus récent d'abord."""
    repository = PaymentRepository(session, ctx)
    payments = list(
        repository.journal(period_from=period_from, period_to=period_to, limit=limit, offset=offset)
    )
    cancelled = {
        reversal.reversal_of_payment_id
        for reversal in repository.reversals_for([p.id for p in payments])
    }
    missing = {
        p.reversal_of_payment_id
        for p in payments
        if p.reversal_of_payment_id is not None
        and p.reversal_of_payment_id not in {q.id for q in payments}
    }
    originals = {p.id: p for p in payments}
    originals.update({p.id: p for p in repository.by_ids([i for i in missing if i])})

    def source_of(payment: Payment) -> Payment:
        if payment.reversal_of_payment_id is None:
            return payment
        return originals.get(payment.reversal_of_payment_id, payment)

    sources = [source_of(p) for p in payments]
    allocations = PaymentAllocationRepository(session, ctx).for_payments(
        list({s.id for s in sources})
    )
    first_debt: dict[UUID, UUID] = {}
    for allocation in allocations:
        first_debt.setdefault(allocation.payment_id, allocation.debt_id)
    debts = {
        debt.id: debt
        for debt in DebtRepository(session, ctx).by_ids(list(set(first_debt.values())))
    }
    lines = []
    for payment, source in zip(payments, sources, strict=True):
        debt_id = first_debt.get(source.id)
        debt = debts.get(debt_id) if debt_id is not None else None
        lines.append(
            CashLine(
                payment=payment,
                source=source,
                cancelled=payment.id in cancelled,
                debt_party=debt.party_type if debt else None,
                party_id=(debt.customer_id or debt.supplier_id) if debt else None,
                debt_sale_id=debt.sale_id if debt else None,
            )
        )
    return lines


def methods_of_expenses(
    session: Session, ctx: TenantContext, expense_ids: Sequence[UUID]
) -> dict[UUID, str]:
    """Moyen du premier paiement vivant de chaque dépense (« Payé avec »)."""
    return PaymentRepository(session, ctx).methods_of_expenses(expense_ids)
