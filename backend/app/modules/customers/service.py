"""Façade de services du module Customers.

Customers ne dépend que de Companies, c'est-à-dire du contexte tenant : aucun
import d'un autre module métier (Diagramme 3).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import restore
from app.core.audit import AuditAction, audit_critical
from app.core.codes import CODE_ATTEMPTS, format_code
from app.core.errors import BusinessRuleError, NotFoundError, PermissionDeniedError, sqlstate
from app.core.search import normalise_term
from app.core.tenancy import TenantContext
from app.modules.customers.models import Customer
from app.modules.customers.repository import CustomerRepository
from app.modules.customers.schemas import CustomerCreate, CustomerUpdate

#: Préfixe des codes attribués automatiquement (ADR 0013).
CODE_PREFIX = "CLI"

#: Chiffres comparés pour reconnaître un client par son téléphone : le numéro national
#: sénégalais, sans l'indicatif (ADR 0136).
PHONE_MATCH_DIGITS = 9

#: `unique_violation` : deux clients de la même entreprise pour un seul code.
_UNIQUE_VIOLATION = "23505"

# --------------------------------------------------------------- erreurs métier


class CustomerCodeTakenError(BusinessRuleError):
    code = "customer_code_taken"
    default_message = "Un client utilise déjà ce code."


# ------------------------------------------------------------------- lectures


def list_customers(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    search: str | None = None,
    exclude_ids: Sequence[UUID] = (),
) -> tuple[Sequence[Customer], int]:
    """Page de clients vivants. `exclude_ids` sert la liste de vente, qui montre les
    clients récents en tête et ne doit pas les répéter ensuite (ADR 0063)."""
    repository = CustomerRepository(session, ctx)
    term = normalise_term(search)
    return (
        repository.page_live(page=page, page_size=page_size, search=term, exclude_ids=exclude_ids),
        repository.count_live(search=term, exclude_ids=exclude_ids),
    )


#: Plafond des clients retenus pour chercher des ventes par nom : au-delà, le nom tapé
#: est trop vague pour servir, et la clause `IN` resterait bornée.
SEARCH_IDS_LIMIT = 200


def ids_matching(session: Session, ctx: TenantContext, search: str) -> list[UUID]:
    """Clients dont le nom ou le code répond à la recherche (liste des ventes, ADR 0070)."""
    term = normalise_term(search)
    if term is None:
        return []
    return CustomerRepository(session, ctx).ids_matching(term, limit=SEARCH_IDS_LIMIT)


def get_many(session: Session, ctx: TenantContext, customer_ids: Sequence[UUID]) -> list[Customer]:
    """Clients vivants de ce lot, **dans l'ordre demandé**. Un client supprimé est absent."""
    found = {c.id: c for c in CustomerRepository(session, ctx).live_by_ids(customer_ids)}
    return [found[customer_id] for customer_id in customer_ids if customer_id in found]


def get_customer(session: Session, ctx: TenantContext, customer_id: UUID) -> Customer:
    """Client du tenant courant. Celui d'une autre entreprise donne 404."""
    customer = CustomerRepository(session, ctx).get_live(customer_id)
    if customer is None:
        raise NotFoundError("Client introuvable.")
    return customer


def names_by_ids(
    session: Session, ctx: TenantContext, customer_ids: Sequence[UUID]
) -> dict[UUID, str]:
    """Noms des clients d'un lot d'identifiants, pour les listes de la bande E.

    Un client supprimé est simplement absent : une liste d'accueil affiche alors
    « client anonyme » plutôt que de disparaître.
    """
    return CustomerRepository(session, ctx).names_by_ids(customer_ids)


def assert_exists(session: Session, ctx: TenantContext, customer_id: UUID) -> None:
    """Façade pour les modules qui référencent un client (Sales, Debts)."""
    get_customer(session, ctx, customer_id)


def is_vat_liable(session: Session, ctx: TenantContext, customer_id: UUID) -> bool:
    """« Facturer avec TVA » : façade pour Sales et Quotes (ADR 0147)."""
    return get_customer(session, ctx, customer_id).vat_liable


#: Ce qui décide de la TVA facturée : changé, il entre au journal d'audit critique.
VAT_FIELDS = ("vat_liable", "ninea", "trade_register")


def _vat_view(customer: Customer) -> dict[str, Any]:
    return {field: getattr(customer, field) for field in VAT_FIELDS}


def find_or_create(
    session: Session, ctx: TenantContext, *, name: str, phone: str | None
) -> Customer:
    """Fiche d'un client rapide, à la transformation d'un devis en vente (ADR 0136).

    Un client vivant au même téléphone (9 derniers chiffres, signes ignorés) est repris ;
    sinon la fiche est créée, avec un code attribué d'office. Sans téléphone, une fiche
    neuve : un nom seul ne suffit pas à reconnaître quelqu'un.
    """
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= PHONE_MATCH_DIGITS:
        existing = CustomerRepository(session, ctx).live_by_phone_digits(
            digits[-PHONE_MATCH_DIGITS:]
        )
        if existing is not None:
            return existing
    return create_customer(session, ctx, CustomerCreate(name=name, phone=phone))


def get_credit_limit(session: Session, ctx: TenantContext, customer_id: UUID) -> Decimal | None:
    """Encours autorisé du client, ou `None` s'il n'a aucun plafond.

    Façade pour Finance, qui refuse une vente à crédit avant de l'écrire. Les deux
    absences de plafond ne se confondent pas : `None` veut dire « aucune limite »,
    `0` veut dire « crédit interdit ». Le trigger `debt_credit_limit` reste
    l'autorité — ce contrôle-ci sert à nommer le montant qui manque (ADR 0014).
    """
    return get_customer(session, ctx, customer_id).credit_limit


# ------------------------------------------------------------------- écritures


def _assert_code_is_free(
    repository: CustomerRepository, code: str, *, excluding: UUID | None = None
) -> None:
    existing = repository.get_by_code(code)
    if existing is not None and existing.id != excluding:
        raise CustomerCodeTakenError(details={"code": code})


def create_customer(session: Session, ctx: TenantContext, payload: CustomerCreate) -> Customer:
    """Crée un client, avec un code attribué d'office si l'appelant n'en donne pas.

    Le code proposé vient du plus grand compteur du tenant. Deux créations
    simultanées peuvent viser le même numéro : `customers_code_uq` en refuse une,
    et la boucle en calcule un autre. L'unicité vient de la base, jamais du calcul.
    """
    # « Facturer avec TVA » se règle par qui peut modifier un client (ADR 0147), même à la
    # création : un vendeur qui crée un client à la caisse ne coche pas la case.
    if (payload.vat_liable or payload.ninea or payload.trade_register) and not ctx.has_permission(
        "customers:update"
    ):
        raise PermissionDeniedError(details={"permission": "customers:update"})
    repository = CustomerRepository(session, ctx)
    if payload.code is not None:
        _assert_code_is_free(repository, payload.code)

    for attempt in range(CODE_ATTEMPTS):
        code = payload.code or format_code(CODE_PREFIX, repository.max_code_number(CODE_PREFIX) + 1)
        savepoint = session.begin_nested()
        customer = repository.add(
            Customer(
                company_id=ctx.company_id,
                code=code,
                name=payload.name,
                phone=payload.phone,
                email=None if payload.email is None else str(payload.email),
                credit_limit=payload.credit_limit,
                vat_liable=payload.vat_liable,
                ninea=payload.ninea,
                trade_register=payload.trade_register,
            )
        )
        try:
            session.flush()
        except IntegrityError as exc:
            savepoint.rollback()
            # Un code imposé par l'appelant ne se corrige pas tout seul, et une
            # violation d'une autre contrainte n'a rien à voir avec la numérotation.
            if payload.code is not None or sqlstate(exc) != _UNIQUE_VIOLATION:
                raise
            if attempt == CODE_ATTEMPTS - 1:
                raise CustomerCodeTakenError(details={"code": code}) from exc
            continue
        savepoint.commit()
        if customer.vat_liable or customer.ninea or customer.trade_register:
            audit_critical(
                session,
                ctx,
                action=AuditAction.INSERT,
                entity_table="customers",
                entity_id=customer.id,
                before=None,
                after={"name": customer.name, **_vat_view(customer)},
            )
        return customer

    raise AssertionError("boucle de numérotation sortie sans résultat")  # pragma: no cover


def update_customer(
    session: Session, ctx: TenantContext, customer_id: UUID, payload: CustomerUpdate
) -> Customer:
    """Modifie la fiche client, code compris."""
    repository = CustomerRepository(session, ctx)
    customer = get_customer(session, ctx, customer_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return customer

    if changes.get("code") is not None:
        _assert_code_is_free(repository, changes["code"], excluding=customer.id)
    if "email" in changes and changes["email"] is not None:
        changes["email"] = str(changes["email"])

    before = _vat_view(customer)
    for field, value in changes.items():
        setattr(customer, field, value)
    session.flush()
    after = _vat_view(customer)
    if after != before:
        audit_critical(
            session,
            ctx,
            action=AuditAction.UPDATE,
            entity_table="customers",
            entity_id=customer.id,
            before=before,
            after=after,
        )
    return customer


def record_reminder(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    ip_address: str | None = None,
) -> Customer:
    """Note une relance WhatsApp (ADR 0143) : date et personne, plus le journal.

    Appelé quand on touche « Ouvrir WhatsApp » : CoGes ne sait pas si le message est
    parti. Rien d'autre ne change, et aucune tâche ne relit ces colonnes.
    """
    customer = get_customer(session, ctx, customer_id)
    before = {"last_reminded_at": customer.last_reminded_at}
    customer.last_reminded_at = datetime.now(UTC)
    customer.last_reminded_by = ctx.user_id
    session.flush()
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="customers",
        entity_id=customer.id,
        before=before,
        after={"last_reminded_at": customer.last_reminded_at, "reminder": "whatsapp"},
        ip_address=ip_address,
    )
    return customer


class CustomerHasOpenDebtsError(BusinessRuleError):
    """`CG005` (révision 0025, ADR 0088) : la créance resterait sans débiteur visible."""

    code = "customer_has_open_debts"
    default_message = "Ce client doit encore de l'argent : il ne peut pas être supprimé."


def delete_customer(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    ip_address: str | None = None,
) -> Customer:
    """Suppression **logique**, auditée : un client porte des dettes et un historique."""
    customer = get_customer(session, ctx, customer_id)

    before = {"name": customer.name, "deleted_at": customer.deleted_at}
    details = {"customer_id": str(customer.id)}  # lu avant un refus possible (ADR 0010)
    customer.deleted_at = datetime.now(UTC)
    try:
        session.flush()
    except DBAPIError as exc:
        if sqlstate(exc) != "CG005":
            raise
        raise CustomerHasOpenDebtsError(details=details) from exc

    audit_critical(
        session,
        ctx,
        action=AuditAction.DELETE,
        entity_table="customers",
        entity_id=customer.id,
        before=before,
        after={"name": customer.name, "deleted_at": customer.deleted_at},
        ip_address=ip_address,
    )
    return customer


#: Plafond de la liste des écrans 13 à 16 : une boutique compte quelques centaines de
#: clients, la liste entière se lit donc en une requête (ADR 0072).
DIRECTORY_LIMIT = 5000


def directory(
    session: Session, ctx: TenantContext, *, search: str | None = None
) -> tuple[Sequence[Customer], int]:
    """Tous les clients vivants qui répondent à la recherche ; leur nombre sans recherche.

    Restitution les classe elle-même (ceux qui doivent d'abord) : elle a besoin de toute
    la liste, pas d'une page déjà triée par nom.
    """
    repository = CustomerRepository(session, ctx)
    term = normalise_term(search)
    return (
        repository.page_live(page=1, page_size=DIRECTORY_LIMIT, search=term),
        repository.count_live(),
    )


def restore_customer(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    ip_address: str | None = None,
) -> Customer:
    """« Annuler » juste après une suppression (ADR 0150) : la fiche redevient vivante.

    Déjà vivante : rendue telle quelle (second appui). Supprimée depuis plus de
    `restore.RESTORE_WINDOW` : refusé. Nom ou code repris entre-temps : l'index unique
    des lignes vivantes refuse, rien n'est remis.
    """
    repo = CustomerRepository(session, ctx)
    customer = repo.get_for_restore(customer_id)
    if customer is None:
        raise NotFoundError("Client introuvable.")
    if customer.deleted_at is None:
        return customer
    details = {"customer_id": str(customer.id)}
    restore.check_window(customer.deleted_at, details=details)
    before = {"name": customer.name, "deleted_at": customer.deleted_at}
    customer.deleted_at = None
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
        entity_table="customers",
        entity_id=customer.id,
        before=before,
        after={"name": customer.name, "deleted_at": None, "restored": True},
        ip_address=ip_address,
    )
    return customer
