"""Façade de services du module Expenses.

Invariants et transaction ici, jamais dans le router. La transaction n'est ni
ouverte ni validée par ce module : c'est la dépendance `get_tenant_session` qui l'a
ouverte et qui la validera.

Ce que ce module n'écrit pas lui-même : un règlement. Un décaissement s'écrit dans
`payments` avec `expense_id`, et une dette fournisseur s'ouvre à la main — les deux
appartiennent à `finance`, dont Expenses dépend (Diagramme 3). Une dépense « payée
maintenant » passe donc par la façade Finance, dans la même transaction (ADR 0053).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import clock, restore
from app.core.audit import AuditAction, audit_critical
from app.core.codes import next_document_number
from app.core.errors import BusinessRuleError, NotFoundError, PermissionDeniedError, sqlstate
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.tenancy import TenantContext
from app.modules.companies import service as companies_service
from app.modules.expenses.events import EXPENSE_AGGREGATE, expense_created_payload
from app.modules.expenses.models import Expense, ExpenseCategory
from app.modules.expenses.repository import (
    ExpenseCategoryRepository,
    ExpenseRepository,
    ExpenseTotalsRepository,
)
from app.modules.expenses.schemas import (
    ExpenseCategoryCreate,
    ExpenseCategoryRead,
    ExpenseCategoryUpdate,
    ExpenseCreate,
    ExpenseRead,
    ExpenseUpdate,
)
from app.modules.finance import service as finance_service
from app.modules.finance.schemas import PaymentCreate
from app.modules.suppliers import service as suppliers_service

#: Type de document de la numérotation (`D-000001`, ADR 0021).
DOCUMENT_TYPE = "expense"

# --------------------------------------------------------------- erreurs métier


class ExpenseCategoryNameTakenError(BusinessRuleError):
    code = "expense_category_name_taken"
    default_message = "Un type de dépense porte déjà ce nom. Choisissez-le dans la liste."


class ExpenseCategoryInUseError(BusinessRuleError):
    code = "expense_category_in_use"
    default_message = "Cette catégorie porte encore des dépenses : elle ne peut pas changer."


class ExpenseCategoryHasExpensesError(BusinessRuleError):
    code = "expense_category_has_expenses"
    default_message = "Ce type a déjà des dépenses : il ne se retire pas. Cachez-le plutôt."


# ------------------------------------------------------------------- catégories


class ExpensePaidError(BusinessRuleError):
    """Une dépense réglée ne change plus de montant et ne se supprime pas (ADR 0088)."""

    code = "expense_paid"
    default_message = (
        "Cette dépense est déjà payée : annulez d'abord le paiement, puis corrigez-la."
    )


def _assert_unpaid(session: Session, ctx: TenantContext, expense: Expense) -> None:
    """Le décaissement reste en caisse : sa dépense doit rester celle qu'il a payée."""
    paid = finance_service.paid_by_expenses(session, ctx, [expense.id]).get(expense.id)
    if paid:
        raise ExpensePaidError(details={"expense_id": str(expense.id), "amount_paid": str(paid)})


#: Fenêtre des « types les plus utilisés » du formulaire (prompt 51, bloc D).
USAGE_DAYS = 90


def category_read(
    category: ExpenseCategory, *, uses_90d: int = 0, has_expenses: bool = False
) -> ExpenseCategoryRead:
    """Vue publique d'un type de dépense."""
    return ExpenseCategoryRead.model_validate(
        {
            "id": category.id,
            "name": category.name,
            "kind": category.kind,
            "created_at": category.created_at,
            "icon": category.icon,
            "hidden": category.hidden_at is not None,
            "uses_90d": uses_90d,
            "has_expenses": has_expenses,
        }
    )


def list_categories(
    session: Session, ctx: TenantContext, *, page: int, page_size: int
) -> tuple[list[ExpenseCategoryRead], int]:
    """Types vivants (cachés compris), avec leurs dépenses des 90 derniers jours."""
    repository = ExpenseCategoryRepository(session, ctx)
    items = repository.page_ordered(page=page, page_size=page_size)
    today = clock.today_in(companies_service.get_timezone(session, ctx))
    ids = [item.id for item in items]
    uses = repository.uses_since(ids, since=today - timedelta(days=USAGE_DAYS - 1))
    used = repository.with_expenses(ids)
    reads = [
        category_read(item, uses_90d=uses.get(item.id, 0), has_expenses=item.id in used)
        for item in items
    ]
    return reads, repository.count_live()


def get_category(session: Session, ctx: TenantContext, category_id: UUID) -> ExpenseCategory:
    """Type vivant du tenant courant. Retiré, ou d'une autre entreprise : 404."""
    category = ExpenseCategoryRepository(session, ctx).get_live(category_id)
    if category is None:
        raise NotFoundError("Catégorie de dépense introuvable.")
    return category


def _category_for_use(session: Session, ctx: TenantContext, category_id: UUID) -> ExpenseCategory:
    """Le type où ranger une dépense, verrouillé en partage : un retrait en cours attend
    (ou s'achève avant), jamais une dépense dans un type retiré."""
    category = ExpenseCategoryRepository(session, ctx).get_live(category_id, lock=True, share=True)
    if category is None:
        raise NotFoundError("Catégorie de dépense introuvable.")
    return category


def create_category(
    session: Session, ctx: TenantContext, payload: ExpenseCategoryCreate
) -> ExpenseCategory:
    """Ouvre une famille de charges, depuis le formulaire ou « Gérer les types ».

    Aucun audit critique ni événement : une catégorie n'est pas une donnée
    financière, c'est un vocabulaire. Ce sont les dépenses qu'elle range qui le sont.
    Un nom déjà pris parmi les types vivants est refusé sans tenir compte des accents
    ni des majuscules (« ELECTRICITE » contre « Électricité »).
    """
    repository = ExpenseCategoryRepository(session, ctx)
    if repository.get_by_name(payload.name) is not None:
        raise ExpenseCategoryNameTakenError(details={"name": payload.name})

    category = repository.add(
        ExpenseCategory(
            company_id=ctx.company_id, name=payload.name, kind=payload.kind, icon=payload.icon
        )
    )
    session.flush()
    return category


def update_category(
    session: Session,
    ctx: TenantContext,
    category_id: UUID,
    payload: ExpenseCategoryUpdate,
) -> ExpenseCategory:
    """Renomme une famille, ou corrige sa nature.

    Changer `kind` alors que des dépenses y sont rangées **réécrirait le passé** :
    une charge classée variable en janvier deviendrait fixe rétroactivement, et la
    ventilation de tous les mois déjà présentés changerait. Le refus est donc la
    règle, et la sortie est de créer une nouvelle catégorie.
    """
    repository = ExpenseCategoryRepository(session, ctx)
    category = get_category(session, ctx, category_id)
    changes = payload.model_dump(exclude_unset=True)

    name = changes.get("name")
    if name is not None and name != category.name:
        if repository.get_by_name(name, excluding=category_id) is not None:
            raise ExpenseCategoryNameTakenError(details={"name": name})
        category.name = name

    kind = changes.get("kind")
    if kind is not None and kind != category.kind:
        if repository.count_live_expenses(category_id) > 0:
            raise ExpenseCategoryInUseError(details={"category_id": str(category_id)})
        category.kind = kind

    if "icon" in changes:
        category.icon = changes["icon"]

    hidden = changes.get("hidden")
    if hidden is not None and hidden != (category.hidden_at is not None):
        before = {"name": category.name, "hidden": category.hidden_at is not None}
        category.hidden_at = datetime.now(UTC) if hidden else None
        session.flush()
        audit_critical(
            session,
            ctx,
            action=AuditAction.UPDATE,
            entity_table="expense_categories",
            entity_id=category.id,
            before=before,
            after={"name": category.name, "hidden": hidden},
        )

    session.flush()
    return category


def delete_category(
    session: Session,
    ctx: TenantContext,
    category_id: UUID,
    *,
    ip_address: str | None = None,
) -> ExpenseCategory:
    """Retire un type **sans dépense** (suppression logique, audit critique).

    Le type est verrouillé avant le compte : une dépense qui s'y range en même temps
    attend la fin du retrait, puis le trouve retiré (`get_category_for_use`).
    """
    repository = ExpenseCategoryRepository(session, ctx)
    category = repository.get_live(category_id, lock=True)
    if category is None:
        raise NotFoundError("Catégorie de dépense introuvable.")
    if repository.count_all_expenses(category_id) > 0:
        raise ExpenseCategoryHasExpensesError(details={"category_id": str(category_id)})
    before = {"name": category.name, "deleted_at": None}
    category.deleted_at = datetime.now(UTC)
    session.flush()
    audit_critical(
        session,
        ctx,
        action=AuditAction.DELETE,
        entity_table="expense_categories",
        entity_id=category.id,
        before=before,
        after={"name": category.name, "deleted_at": category.deleted_at},
        ip_address=ip_address,
    )
    return category


def restore_category(
    session: Session,
    ctx: TenantContext,
    category_id: UUID,
    *,
    ip_address: str | None = None,
) -> ExpenseCategory:
    """« Annuler » juste après un retrait (ADR 0150) : le type redevient vivant.

    Déjà vivant : rendu tel quel (second appui). Retiré depuis plus de
    `restore.RESTORE_WINDOW` : refusé. Nom repris entre-temps : refusé, rien n'est remis.
    """
    repository = ExpenseCategoryRepository(session, ctx)
    category = repository.get_for_restore(category_id)
    if category is None:
        raise NotFoundError("Catégorie de dépense introuvable.")
    if category.deleted_at is None:
        return category
    details = {"category_id": str(category.id)}
    restore.check_window(category.deleted_at, details=details)
    if repository.get_by_name(category.name, excluding=category.id) is not None:
        raise restore.RestoreConflictError(details=details)
    before = {"name": category.name, "deleted_at": category.deleted_at}
    category.deleted_at = None
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        if sqlstate(exc) != "23505":
            raise
        raise restore.RestoreConflictError(details=details) from exc
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="expense_categories",
        entity_id=category.id,
        before=before,
        after={"name": category.name, "deleted_at": None, "restored": True},
        ip_address=ip_address,
    )
    return category


# --------------------------------------------------------------------- dépenses


def list_expenses(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    period_from: date | None = None,
    period_to: date | None = None,
    category_id: UUID | None = None,
    supplier_id: UUID | None = None,
) -> tuple[Sequence[Row[tuple[Expense, str, str]]], int]:
    """Page de dépenses vivantes, jointes à leur catégorie."""
    repository = ExpenseRepository(session, ctx)
    items = repository.page_live(
        page=page,
        page_size=page_size,
        period_from=period_from,
        period_to=period_to,
        category_id=category_id,
        supplier_id=supplier_id,
    )
    total = repository.count_live(
        period_from=period_from,
        period_to=period_to,
        category_id=category_id,
        supplier_id=supplier_id,
    )
    return items, total


def get_expense(session: Session, ctx: TenantContext, expense_id: UUID) -> Expense:
    """Dépense vivante du tenant. Celle d'une autre entreprise donne 404."""
    expense = ExpenseRepository(session, ctx).get_live(expense_id)
    if expense is None:
        raise NotFoundError("Dépense introuvable.")
    return expense


def build_read(session: Session, ctx: TenantContext, expense: Expense) -> ExpenseRead:
    """Vue publique d'une dépense, sa catégorie jointe.

    `kind` n'est pas stocké sur la dépense (§ 8.6) : il est lu sur la catégorie à
    chaque fois. C'est le prix d'une seule source de vérité pour la nature d'une
    charge.
    """
    category = ExpenseRepository(session, ctx).category_of(expense)
    paid = finance_service.paid_by_expenses(session, ctx, [expense.id])
    return _to_read(expense, category.name, category.kind, paid.get(expense.id))


def build_reads(
    session: Session, ctx: TenantContext, rows: Sequence[Row[tuple[Expense, str, str]]]
) -> list[ExpenseRead]:
    """Vues publiques d'une page, le décaissé de chaque dépense lu en une requête."""
    paid = finance_service.paid_by_expenses(session, ctx, [row[0].id for row in rows])
    return [
        _to_read(expense, category_name, kind, paid.get(expense.id))
        for expense, category_name, kind in rows
    ]


def _to_read(expense: Expense, category_name: str, kind: str, paid: Decimal | None) -> ExpenseRead:
    return ExpenseRead.model_validate(
        {
            "id": expense.id,
            "expense_no": expense.expense_no,
            "category_id": expense.category_id,
            "category_name": category_name,
            "kind": kind,
            "supplier_id": expense.supplier_id,
            "label": expense.label,
            "note": expense.note,
            "amount": expense.amount,
            "spent_at": expense.spent_at,
            "created_at": expense.created_at,
            "amount_paid": paid if paid is not None else Decimal("0"),
        }
    )


def assert_exists(session: Session, ctx: TenantContext, expense_id: UUID) -> None:
    """Façade pour les modules qui rattachent une écriture à une dépense (Finance).

    La FK composite `payments_expense_fk` refuserait de toute façon l'écriture ;
    cet appel sert à rendre un 404 lisible plutôt qu'une violation de contrainte.
    """
    get_expense(session, ctx, expense_id)


def _audited(expense: Expense) -> dict[str, str | None]:
    """État d'une dépense tel qu'il est consigné en audit critique."""
    return {
        "expense_no": expense.expense_no,
        "category_id": str(expense.category_id),
        "supplier_id": None if expense.supplier_id is None else str(expense.supplier_id),
        "label": expense.label,
        "note": expense.note,
        "amount": str(expense.amount),
        "spent_at": expense.spent_at.isoformat(),
    }


def create_expense(
    session: Session,
    ctx: TenantContext,
    payload: ExpenseCreate,
    *,
    ip_address: str | None = None,
) -> Expense:
    """Constate une charge. Écriture financière : audit critique et événement."""
    category = _category_for_use(session, ctx, payload.category_id)
    if payload.supplier_id is not None:
        suppliers_service.assert_exists(session, ctx, payload.supplier_id)

    expense = ExpenseRepository(session, ctx).add(
        Expense(
            company_id=ctx.company_id,
            expense_no=next_document_number(session, ctx, DOCUMENT_TYPE),
            category_id=payload.category_id,
            supplier_id=payload.supplier_id,
            label=payload.label,
            note=payload.note,
            amount=payload.amount,
            spent_at=payload.spent_at,
            created_by=ctx.user_id,
        )
    )
    session.flush()

    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="expenses",
        entity_id=expense.id,
        after=_audited(expense),
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.EXPENSE_CREATED,
        aggregate_type=EXPENSE_AGGREGATE,
        aggregate_id=expense.id,
        payload=expense_created_payload(
            expense_id=expense.id,
            expense_no=expense.expense_no,
            category_id=expense.category_id,
            kind=category.kind,
            amount=expense.amount,
            spent_at=expense.spent_at,
        ),
    )

    if payload.payment is not None:
        # Même transaction, même clé d'idempotence : la charge n'existe jamais
        # « payée à moitié ». Le décaissement garde son propre audit critique.
        if not ctx.has_permission("payments:create"):
            raise PermissionDeniedError(
                "Vous n'avez pas la permission d'effectuer cette action.",
                details={"required_permission": "payments:create"},
            )
        finance_service.record_payment(
            session,
            ctx,
            PaymentCreate(
                direction="outflow",
                method=payload.payment.method,
                amount=expense.amount,
                paid_at=payload.payment.paid_at,
                reference=payload.payment.reference,
                expense_id=expense.id,
            ),
            ip_address=ip_address,
        )
    return expense


def update_expense(
    session: Session,
    ctx: TenantContext,
    expense_id: UUID,
    payload: ExpenseUpdate,
    *,
    ip_address: str | None = None,
) -> Expense:
    """Corrige une charge. Audit critique avec la valeur avant et après."""
    expense = get_expense(session, ctx, expense_id)
    before = _audited(expense)
    changes = payload.model_dump(exclude_unset=True)

    if "category_id" in changes and changes["category_id"] is not None:
        _category_for_use(session, ctx, changes["category_id"])
        expense.category_id = changes["category_id"]
    if "supplier_id" in changes:
        if changes["supplier_id"] is not None:
            suppliers_service.assert_exists(session, ctx, changes["supplier_id"])
        expense.supplier_id = changes["supplier_id"]
    if changes.get("amount") is not None and changes["amount"] != expense.amount:
        _assert_unpaid(session, ctx, expense)
    for field in ("label", "amount", "spent_at"):
        if changes.get(field) is not None:
            setattr(expense, field, changes[field])
    if "note" in changes:
        expense.note = changes["note"]

    session.flush()
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="expenses",
        entity_id=expense.id,
        before=before,
        after=_audited(expense),
        ip_address=ip_address,
    )
    return expense


def delete_expense(
    session: Session,
    ctx: TenantContext,
    expense_id: UUID,
    *,
    ip_address: str | None = None,
) -> None:
    """Supprime **logiquement** une charge, sous audit critique.

    Jamais de suppression physique : `coges_app` n'a pas le droit `DELETE`, et une
    charge effacée sans trace est une trésorerie qu'on ne peut plus expliquer. Le
    numéro reste consommé — la suite des pièces émises ne se réécrit pas.
    """
    expense = get_expense(session, ctx, expense_id)
    _assert_unpaid(session, ctx, expense)
    before = _audited(expense)
    expense.deleted_at = datetime.now(UTC)
    session.flush()
    audit_critical(
        session,
        ctx,
        action=AuditAction.DELETE,
        entity_table="expenses",
        entity_id=expense.id,
        before=before,
        ip_address=ip_address,
    )


# ------------------------------------- façade de restitution (bande E)


def totals_by_kind(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> dict[str, Decimal]:
    """Charges de la période, ventilées `fixed` / `variable`.

    Façade **lecture seule** pour la bande E : Analytics compose, Expenses calcule
    sur ses propres tables.
    """
    return ExpenseTotalsRepository(session, ctx).totals_by_kind(
        period_from=period_from, period_to=period_to
    )


class ExpenseHead(NamedTuple):
    """Ce que l'argent dit d'une dépense : sa pièce, sa catégorie, son libellé."""

    expense_id: UUID
    expense_no: str
    category_name: str
    label: str
    amount: Decimal
    spent_at: date
    note: str | None = None


def _head(expense: Expense, category_name: str) -> ExpenseHead:
    return ExpenseHead(
        expense.id,
        expense.expense_no,
        category_name,
        expense.label,
        expense.amount,
        expense.spent_at,
        expense.note,
    )


def totals_by_category(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> list[tuple[UUID, str, Decimal]]:
    """Charges de la période par catégorie, la plus lourde d'abord (écran 20)."""
    rows = ExpenseTotalsRepository(session, ctx).totals_by_category(
        period_from=period_from, period_to=period_to
    )
    return [(row[0], row[1], Decimal(row[2])) for row in rows]


def largest(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> ExpenseHead | None:
    """La plus grosse charge de la période, ou rien (écran 17)."""
    row = ExpenseTotalsRepository(session, ctx).largest(
        period_from=period_from, period_to=period_to
    )
    return _head(row[0], row[1]) if row else None


def heads(
    session: Session, ctx: TenantContext, expense_ids: Sequence[UUID]
) -> dict[UUID, ExpenseHead]:
    """Pièce, catégorie et libellé de chaque dépense du lot (écran 21)."""
    rows = ExpenseTotalsRepository(session, ctx).heads(list(set(expense_ids)))
    return {row[0].id: _head(row[0], row[1]) for row in rows}


def recent(session: Session, ctx: TenantContext, *, limit: int) -> list[ExpenseHead]:
    """Les dernières dépenses, la plus récente d'abord (écran 20)."""
    rows = ExpenseRepository(session, ctx).page_live(page=1, page_size=limit)
    return [_head(row[0], row[1]) for row in rows]
