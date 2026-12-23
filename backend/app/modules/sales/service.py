"""Façade de services du module Sales.

La confirmation est **la** transaction de référence de l'architecture (Diagramme 4,
§ 5.1) : onze étapes, une seule transaction PostgreSQL, rollback complet si l'une
échoue. Jamais de vente sans mouvement de stock, jamais d'écriture financière
orpheline, jamais d'événement publié pour une vente inexistante.

Ce que ce module n'écrit **jamais** en Python :

* `sales.subtotal`, `discount_total`, `tax_total` — recalculés par le trigger
  `sale_recompute_totals` à chaque écriture sur `sale_items` ;
* `sales.total`, `sale_items.net_amount`, `tax_amount`, `line_total` — colonnes
  générées. L'égalité comptable est **produite** par la base (T24) ;
* `sales.paid_total` — maintenu par `sale_paid_rollup` et `pa_sale_rollup` (ADR 0062) ;
* le stock — il passe par la façade Inventory, qui seule compose un mouvement.

Sales est en haut des dépendances : il lit Products, Customers, Companies,
Inventory et Finance par leurs **façades**, et aucun d'eux ne le connaît.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal, NamedTuple
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import money, units, vat
from app.core.audit import AuditAction, audit_critical
from app.core.codes import DOCUMENT_PREFIXES, DOCUMENT_WIDTH, next_document_number
from app.core.errors import (
    BusinessRuleError,
    NotFoundError,
    ValidationFailedError,
    constraint_name,
    sqlstate,
)
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.tenancy import TenantContext
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.finance import service as finance_service
from app.modules.finance.schemas import (
    OFFSET_METHOD,
    DebtRead,
    DebtStatus,
    PaymentMethod,
    RefundLinkRead,
    RefundMethod,
)
from app.modules.inventory import service as inventory_service
from app.modules.products import service as products_service
from app.modules.products.schemas import ProductSummary
from app.modules.sales import documents
from app.modules.sales.events import (
    AGGREGATE_TYPE,
    RETURN_AGGREGATE_TYPE,
    confirmed_line_payload,
    returned_line_payload,
    sale_cancelled_payload,
    sale_confirmed_payload,
    sale_return_refunded_payload,
    sale_returned_payload,
)
from app.modules.sales.models import Sale, SaleItem, SaleReturn, SaleReturnItem
from app.modules.sales.repository import (
    SaleHistoryRepository,
    SaleItemRepository,
    SaleRepository,
    SaleReturnItemRepository,
    SaleReturnRepository,
    SaleRevenueRepository,
)
from app.modules.sales.schemas import (
    CustomerChoice,
    CustomerChoicePage,
    ReceiptCompany,
    ReceiptCustomer,
    ReceiptLine,
    ReceiptRead,
    ReceiptReturn,
    RefundCreate,
    RestoreRefusal,
    SaleCancel,
    SaleConfirm,
    SaleCreate,
    SaleDayTotal,
    SaleDayTotals,
    SaleDetail,
    SaleItemCreate,
    SaleItemRead,
    SaleItemsRestore,
    SaleItemUpdate,
    SaleLink,
    SaleRead,
    SaleReturnCreate,
    SaleReturnDetail,
    SaleReturnItemRead,
    SaleReturnList,
    SaleReturnRead,
    SaleUpdate,
    TaxLine,
)
from app.modules.users import service as users_service

#: Types de documents numérotés par `document_counters` (ADR 0021).
DOCUMENT_TYPE = "sale"
RETURN_DOCUMENT_TYPE = "sale_return"

# --------------------------------------------------------------- erreurs métier
# Une classe par règle, avec son code stable en anglais et son message en français.


class SaleNotDraftError(BusinessRuleError):
    code = "sale_not_draft"
    default_message = "Cette vente n'est plus un brouillon : elle ne peut plus être modifiée."


class RestoreAlreadyDoneError(BusinessRuleError):
    code = "restore_already_done"
    default_message = "Ces articles sont déjà revenus dans le panier."


class SaleEmptyError(BusinessRuleError):
    code = "sale_empty"
    default_message = "Vente vide : ajouter au moins une ligne avant de confirmer."


class SaleNotConfirmedError(BusinessRuleError):
    code = "sale_not_confirmed"
    default_message = "Cette vente n'est pas confirmée."


class SaleAlreadyCancelledError(BusinessRuleError):
    code = "sale_already_cancelled"
    default_message = "Cette vente a déjà été annulée."


class SaleHasPaymentError(BusinessRuleError):
    code = "sale_has_payment"
    default_message = (
        "Cette vente a été encaissée : elle ne s'annule pas, elle se corrige par un retour."
    )


class SaleHasReturnsError(BusinessRuleError):
    code = "sale_has_returns"
    default_message = "Cette vente porte un retour : l'annulation n'est pas un substitut au retour."


class CorrectionWindowClosedError(BusinessRuleError):
    code = "correction_window_closed"
    default_message = (
        "Cette vente a été encaissée il y a plus de 10 minutes : elle ne se corrige plus. "
        "Faites plutôt un retour."
    )


class CorrectionAfterReturnError(BusinessRuleError):
    # Même code que le refus de l'annulation : la règle est la même, le conseil diffère.
    code = "sale_has_returns"
    default_message = "Cette vente a déjà un retour : faites plutôt un retour."


class SalePaidAfterConfirmationError(BusinessRuleError):
    code = "sale_paid_after_confirmation"
    default_message = (
        "Cette vente a déjà été réglée depuis l'encaissement : faites plutôt un retour."
    )


class SaleAlreadyCorrectedError(BusinessRuleError):
    code = "sale_already_corrected"
    default_message = "Cette vente a déjà été corrigée."


class QuoteNotConvertibleError(BusinessRuleError):
    """Le devis du brouillon n'est plus transformable (`CG060`, ADR 0136)."""

    code = "quote_not_convertible"
    default_message = (
        "Ce devis ne peut plus devenir une vente : il a été refusé, a expiré "
        "ou a déjà été transformé."
    )


class OverpaymentError(BusinessRuleError):
    code = "overpayment"
    default_message = "Le règlement dépasse le total de la vente."


class DiscountExceedsLineError(BusinessRuleError):
    code = "discount_exceeds_line"
    default_message = "La remise dépasse le montant de la ligne."


class ReturnBeforeSaleError(BusinessRuleError):
    code = "return_before_sale"
    default_message = "Date invalide : un retour ne peut pas précéder la vente."


class ReturnInFutureError(BusinessRuleError):
    code = "return_in_future"
    default_message = "Date invalide : un retour ne peut pas être daté dans le futur."


class ReturnLineNotInSaleError(BusinessRuleError):
    code = "return_line_not_in_sale"
    default_message = "Ligne rendue inconnue : elle n'appartient pas à cette vente."


class ReturnQtyExceedsSoldError(BusinessRuleError):
    code = "return_qty_exceeds_sold"
    default_message = "Quantité rendue supérieure à ce qui reste retournable sur cette ligne."


class NoDebtToOffsetError(BusinessRuleError):
    code = "no_debt_to_offset"
    default_message = "Aucune dette ouverte sur cette vente : ce retour ne peut rien compenser."


class OffsetExceedsDebtError(BusinessRuleError):
    code = "offset_exceeds_debt"
    default_message = "Compensation supérieure au solde de la dette."


#: `restrict_violation` : `sale_items_frozen` refuse d'écrire sur une vente confirmée.
_RESTRICT_VIOLATION = "23001"
_CHECK_VIOLATION = "23514"

#: SQLSTATE applicatif levé par `return_item_check()` (migration 0008, ADR 0026).
_RETURN_QTY_CAP = "CG040"
#: Levé par `sale_confirm_converts_quote()` (révision 0046, ADR 0136).
_QUOTE_NOT_CONVERTIBLE = "CG060"


def _translate(exc: DBAPIError, *, details: dict[str, Any]) -> BusinessRuleError | None:
    """Traduit un refus de PostgreSQL en erreur métier, ou rend None.

    Le SQLSTATE et le nom de contrainte sont stables ; le texte du message ne l'est
    pas (ADR 0014). Rien d'autre n'est inspecté.
    """
    state = sqlstate(exc)
    if state == _RETURN_QTY_CAP:
        return ReturnQtyExceedsSoldError(details=details)
    if state == _QUOTE_NOT_CONVERTIBLE:
        return QuoteNotConvertibleError(details=details)
    if state == _RESTRICT_VIOLATION:
        return SaleNotDraftError(details=details)
    if state == _CHECK_VIOLATION and constraint_name(exc) == "sale_items_discount_bounds":
        return DiscountExceedsLineError(details=details)
    return None


def _flush(
    session: Session,
    entity: Sale | SaleItem | SaleReturn | SaleReturnItem,
    *,
    details: dict[str, Any],
) -> None:
    """Pousse l'écriture, traduit le refus éventuel, puis relit la ligne.

    La relecture n'est pas une précaution : `sale_recompute_totals` réécrit l'en-tête
    à chaque ligne, et `net_amount`, `tax_amount`, `line_total` et `total` sont des
    colonnes générées. Sans `refresh`, l'API renverrait ce qu'on a envoyé, pas ce que
    la base a écrit (ADR 0018).
    """
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        business_error = _translate(exc, details=details)
        if business_error is None:
            raise
        raise business_error from exc
    session.refresh(entity)


# ------------------------------------------------------------------- lectures


def get_sale(session: Session, ctx: TenantContext, sale_id: UUID) -> Sale:
    """Vente du tenant courant. Celle d'une autre entreprise donne 404."""
    sale = SaleRepository(session, ctx).get(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")
    return sale


#: Clients récents en tête de la liste de vente (ADR 0063).
RECENT_CUSTOMERS = 5


def customer_choices(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    search: str | None = None,
) -> CustomerChoicePage:
    """Liste des clients de « Nouvelle vente » (ADR 0063).

    Sans recherche : la page 1 commence par les clients des dernières ventes, puis tous
    les autres par ordre alphabétique, sans doublon. Avec une recherche : l'ordre de
    pertinence de l'ADR 0050. Chaque ligne dit ce que le client doit encore.
    """
    term = search.strip() if search else None
    recent: list[Any] = []
    if not term:
        recent = customers_service.get_many(
            session,
            ctx,
            SaleRepository(session, ctx).recent_customer_ids(limit=RECENT_CUSTOMERS),
        )
    others, others_total = customers_service.list_customers(
        session,
        ctx,
        page=page,
        page_size=page_size,
        search=term or None,
        exclude_ids=[customer.id for customer in recent],
    )
    shown = [*(recent if page == 1 else []), *others]
    debts = finance_service.open_balances_by_customer(
        session, ctx, [customer.id for customer in shown]
    )
    recent_ids = {customer.id for customer in recent}
    return CustomerChoicePage(
        items=[
            CustomerChoice(
                id=customer.id,
                name=customer.name,
                phone=customer.phone,
                open_debt=debts.get(customer.id, Decimal("0")),
                recent=customer.id in recent_ids,
            )
            for customer in shown
        ],
        page=page,
        page_size=page_size,
        total=others_total + len(recent),
    )


#: Un numéro de vente tapé dans la recherche : « V-001044 », « v1044 » ou « 1044 ».
_SALE_NUMBER = re.compile(r"(?:v\s*-?\s*)?0*(\d{1,9})", re.IGNORECASE)


def sale_number_of(term: str) -> str | None:
    """Numéro de vente complet que désigne un terme tapé, ou `None` s'il n'en est pas un.

    Le commerçant lit « Vente n° 1044 » : il doit retrouver V-001044 en tapant 1044. Le
    numéro reste comparé **exactement**, jamais par `LIKE` (ADR 0013).
    """
    match = _SALE_NUMBER.fullmatch(term.strip())
    if match is None:
        return None
    return f"{DOCUMENT_PREFIXES[DOCUMENT_TYPE]}-{int(match.group(1)):0{DOCUMENT_WIDTH}d}"


def list_sales(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    status: str | None = None,
    customer_id: UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    search: str | None = None,
    state: str | None = None,
    include_drafts: bool = True,
    mine: bool = False,
    from_quote: bool | None = None,
) -> tuple[Sequence[Sale], int, dict[UUID, Decimal]]:
    """Page de ventes, avec le total retourné de celles qui portent un retour.

    Le troisième élément évite une requête par ligne : une vente absente de ce
    dictionnaire n'a aucun retour, une vente présente en a au moins un — fût-il
    intégralement remisé, donc d'un remboursable nul.

    `search` trouve un numéro exact ou les ventes des clients dont le nom répond
    (ADR 0070) ; `state` filtre par état de paiement, dérivé. `include_drafts=False` : la
    liste de la maquette, sans brouillon ; `mine` : les ventes saisies par l'utilisateur
    courant (« Nouvelle vente » reprend son brouillon du jour).
    """
    repository = SaleRepository(session, ctx)
    filters: dict[str, Any] = {
        "status": status,
        "customer_id": customer_id,
        "date_from": date_from,
        "date_to": date_to,
        "state": state,
        "include_drafts": include_drafts,
        "created_by": ctx.user_id if mine else None,
        "from_quote": from_quote,
    }
    term = search.strip() if search else ""
    if term:
        filters["sale_no"] = sale_number_of(term)
        filters["search_customer_ids"] = customers_service.ids_matching(session, ctx, term)
    sales = repository.page_filtered(page=page, page_size=page_size, **filters)
    total = repository.count_filtered(**filters)
    return sales, total, repository.returned_totals([sale.id for sale in sales])


def day_totals(
    session: Session,
    ctx: TenantContext,
    *,
    date_from: datetime,
    date_to: datetime,
    state: str | None = None,
    search: str | None = None,
) -> SaleDayTotals:
    """Ventes par jour, dans le fuseau de l'entreprise, avec les filtres de la liste
    (ADR 0070) : en tête de chaque groupe, et dans le résumé du jour."""
    filters: dict[str, Any] = {"state": state}
    term = search.strip() if search else ""
    if term:
        filters["sale_no"] = sale_number_of(term)
        filters["search_customer_ids"] = customers_service.ids_matching(session, ctx, term)
    rows = SaleRepository(session, ctx).day_totals(
        date_from=date_from,
        date_to=date_to,
        timezone=companies_service.get_timezone(session, ctx),
        **filters,
    )
    return SaleDayTotals(
        items=[
            SaleDayTotal(
                day=day, sale_count=count, confirmed_count=confirmed, total=money.amount(total)
            )
            for day, count, confirmed, total in rows
        ]
    )


def customer_names_of_lines(
    session: Session,
    ctx: TenantContext,
    *,
    sale_item_ids: Sequence[UUID],
    return_item_ids: Sequence[UUID],
) -> dict[UUID, str | None]:
    """Nom du client derrière chaque ligne de vente ou de retour (« Vendu à Awa Diop »,
    ADR 0071) ; `None` pour un client de passage."""
    repository = SaleItemRepository(session, ctx)
    customers = {
        **repository.customer_ids_by_item(sale_item_ids),
        **repository.customer_ids_by_return_item(return_item_ids),
    }
    names = customers_service.names_by_ids(
        session, ctx, [value for value in customers.values() if value is not None]
    )
    return {
        line_id: None if customer_id is None else names.get(customer_id)
        for line_id, customer_id in customers.items()
    }


def get_items(session: Session, ctx: TenantContext, sale_id: UUID) -> Sequence[SaleItem]:
    """Lignes d'une vente, dans l'ordre de saisie."""
    return SaleItemRepository(session, ctx).for_sale(sale_id)


def lock_sale(session: Session, ctx: TenantContext, sale_id: UUID) -> Sale:
    """Verrouille la vente (`FOR UPDATE`) : les bons de livraison d'une même vente passent
    l'un après l'autre (ADR 0139). Celle d'une autre entreprise donne 404."""
    sale = SaleRepository(session, ctx).get_for_update(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")
    return sale


@dataclass(frozen=True, slots=True)
class DeliveryItem:
    """Une ligne de vente vue par le bon de livraison (ADR 0139) : ce qui a été vendu,
    ce qui a été rendu, et les montants figés de la ligne."""

    id: UUID
    product_id: UUID
    name: str
    description: str | None
    unit: str
    qty: Decimal
    returned_qty: Decimal
    unit_price: Decimal
    line_total: Decimal


def delivery_items(session: Session, ctx: TenantContext, sale_id: UUID) -> list[DeliveryItem]:
    """Lignes de la vente pour le bon, dans l'ordre de saisie. Libellés relus comme sur
    le reçu ; quantités rendues en une requête."""
    items = get_items(session, ctx, sale_id)
    summaries = products_service.get_summaries(session, ctx, [item.product_id for item in items])
    returned = SaleReturnItemRepository(session, ctx).returned_qty_by_item(
        [item.id for item in items]
    )
    result: list[DeliveryItem] = []
    for item in items:
        summary = summaries.get(item.product_id)
        result.append(
            DeliveryItem(
                id=item.id,
                product_id=item.product_id,
                name="Produit supprimé" if summary is None else summary.name,
                description=None if summary is None else summary.description,
                unit="piece" if summary is None else summary.unit,
                qty=item.qty,
                returned_qty=returned.get(item.id, Decimal("0")),
                unit_price=item.unit_price,
                line_total=item.line_total,
            )
        )
    return result


def has_returns(session: Session, ctx: TenantContext, sale_id: UUID) -> bool:
    """La vente porte-t-elle au moins un retour ? Information dérivée, pas un statut."""
    return sale_id in SaleRepository(session, ctx).with_returns([sale_id])


# -------------------------------------------------------------------- brouillon


def _assert_draft(sale: Sale) -> None:
    """Un brouillon, et rien d'autre, se modifie. Le trigger reste l'autorité."""
    if sale.status != "draft":
        raise SaleNotDraftError(details={"sale_id": str(sale.id), "status": sale.status})


def _locked_draft(session: Session, ctx: TenantContext, sale_id: UUID) -> Sale:
    """Le brouillon, verrouillé comme le fait `confirm_sale` (ADR 0087).

    Sans ce verrou, une ligne écrite pendant la confirmation passait
    `sale_items_no_change` (la vente était encore `draft` pour elle), puis son recalcul
    des totaux attendait le COMMIT de la confirmation et changeait le total après le
    calcul de la dette, sans sortie de stock. Verrouillée d'abord, l'écriture attend la
    confirmation et relit `confirmed` : refus propre. Même premier verrou que
    `confirm_sale`, donc aucun interblocage entre les deux.
    """
    sale = SaleRepository(session, ctx).get_for_update(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")
    _assert_draft(sale)
    return sale


def create_sale(session: Session, ctx: TenantContext, payload: SaleCreate) -> Sale:
    """Ouvre un brouillon. **Aucun effet de bord** (§ 5.1, étape 0).

    Pas de mouvement de stock, pas d'écriture financière, pas d'audit critique, pas
    d'événement : tout cela se déclenche à la confirmation, jamais avant.

    Le numéro est attribué tout de suite (ADR 0021) : un brouillon sans numéro ne
    se retrouve ni dans une liste, ni au téléphone. Un brouillon abandonné consomme
    donc un numéro — c'est le prix d'un identifiant utilisable dès la saisie.
    """
    if payload.customer_id is not None:
        customers_service.assert_exists(session, ctx, payload.customer_id)

    sale = Sale(
        company_id=ctx.company_id,
        customer_id=payload.customer_id,
        sale_no=next_document_number(session, ctx, DOCUMENT_TYPE),
        status="draft",
        subtotal=Decimal("0"),
        discount_total=Decimal("0"),
        tax_total=Decimal("0"),
        paid_total=Decimal("0"),
        created_by=ctx.user_id,
        with_vat=_with_vat_of(session, ctx, payload.customer_id),
    )
    if payload.sold_at is not None:
        # Sans date saisie, on laisse le `DEFAULT now()` de PostgreSQL : affecter
        # `None` enverrait un NULL sur une colonne qui n'en accepte pas.
        sale.sold_at = payload.sold_at
    sale = SaleRepository(session, ctx).add(sale)
    _flush(session, sale, details={})
    return sale


def update_sale(session: Session, ctx: TenantContext, sale_id: UUID, payload: SaleUpdate) -> Sale:
    """Change le client ou la date d'un brouillon."""
    sale = _locked_draft(session, ctx, sale_id)

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return sale
    if changes.get("customer_id") is not None:
        customers_service.assert_exists(session, ctx, changes["customer_id"])

    with_vat = changes.pop("with_vat", None)
    if with_vat is not None and companies_service.tax_mode(session, ctx) != "business":
        raise ValidationFailedError(
            "La TVA par client n'est pas activée dans les réglages.",
            details={"with_vat": with_vat},
        )
    for field, value in changes.items():
        if field == "sold_at" and value is None:
            continue
        setattr(sale, field, value)
    if "customer_id" in changes:
        # Un client choisi à la caisse (ou « client de passage ») remplace le client
        # rapide du devis : sa fiche ne sera pas créée.
        sale.pending_customer_name = None
        sale.pending_customer_phone = None
        # Changer de client recalcule « Avec TVA » d'après sa fiche (ADR 0147).
        sale.with_vat = _with_vat_of(session, ctx, sale.customer_id)
    if with_vat is not None:
        # Cochée ou décochée pour cette vente seulement.
        sale.with_vat = with_vat
    _flush(session, sale, details={"sale_id": str(sale.id)})
    if "customer_id" in changes or with_vat is not None:
        _retax_draft(session, ctx, sale)
    return sale


def add_item(
    session: Session, ctx: TenantContext, sale_id: UUID, payload: SaleItemCreate
) -> SaleItem:
    """Ajoute une ligne à un brouillon.

    Le prix et le taux inscrits ici sont **provisoires** : la confirmation les
    relira et les figera (§ 5.1 étape 3). Les écrire dès maintenant n'est pas une
    anticipation inutile — sans eux, le brouillon afficherait un total à zéro, et
    le caissier ne saurait pas ce qu'il doit encaisser. `list_price` est posé au même
    prix : la ligne part au prix de la fiche (ADR 0107).
    """
    sale = _locked_draft(session, ctx, sale_id)

    price = products_service.assert_sellable(session, ctx, payload.product_id)
    products_service.assert_quantity_fits(session, ctx, payload.product_id, payload.qty)
    _assert_in_stock(session, ctx, sale, payload.product_id, payload.qty)
    tax_rate, whole_franc = _line_tax(session, ctx, sale, payload.product_id)

    item = SaleItemRepository(session, ctx).add(
        SaleItem(
            company_id=ctx.company_id,
            sale_id=sale.id,
            product_id=payload.product_id,
            price_id=price.price_id,
            qty=payload.qty,
            unit_price=price.unit_price,
            list_price=price.unit_price,
            unit_cost=Decimal("0"),
            discount=payload.discount,
            tax_rate=tax_rate,
            tax_whole_franc=whole_franc,
        )
    )
    _flush(
        session,
        item,
        details={
            "product_id": str(payload.product_id),
            "unit_price": str(price.unit_price),
            "discount": str(payload.discount),
        },
    )
    return item


def update_item(
    session: Session,
    ctx: TenantContext,
    sale_id: UUID,
    item_id: UUID,
    payload: SaleItemUpdate,
) -> SaleItem:
    """Corrige la quantité, la remise ou le prix d'une ligne de brouillon.

    Le prix se change sans limite ni droit de plus que celui de vendre (ADR 0107) ;
    le prix de la fiche, lui, reste sur la ligne. Revenir au prix de la fiche efface
    le motif. L'audit n'est écrit qu'à la confirmation : un brouillon n'a aucun effet.
    """
    sale = _locked_draft(session, ctx, sale_id)
    item = _get_item(session, ctx, sale, item_id)

    if payload.qty is not None:
        products_service.assert_quantity_fits(session, ctx, item.product_id, payload.qty)
    if payload.qty is not None and payload.qty > item.qty:
        # Baisser reste toujours permis : seul un surplus est confronté au stock.
        _assert_in_stock(session, ctx, sale, item.product_id, payload.qty, replacing=item.id)
    changes = payload.model_dump(exclude_unset=True, exclude={"price_reason"})
    old_qty, old_discount = item.qty, item.discount
    for field, value in changes.items():
        if value is not None:
            setattr(item, field, value)
    lowered = item.qty < old_qty
    if lowered and changes.get("discount") is None and item.discount > item.qty * item.unit_price:
        # Quantité baissée sur une ligne remisée (souvent celle d'un devis, dont la remise
        # globale a été répartie, ADR 0136) : la remise suit la quantité, au prorata, et ne
        # dépasse jamais le montant de la ligne (`sale_items_discount_bounds`).
        cent = Decimal("0.01")
        scaled = (old_discount * item.qty / old_qty).quantize(cent, rounding=ROUND_FLOOR)
        gross = (item.qty * item.unit_price).quantize(cent, rounding=ROUND_FLOOR)
        item.discount = min(scaled, gross)
    if payload.unit_price is not None:
        if item.list_price is None:
            item.list_price = products_service.assert_sellable(
                session, ctx, item.product_id
            ).unit_price
        changed = payload.unit_price != item.list_price
        item.price_reason = (payload.price_reason or None) if changed else None
    _flush(
        session,
        item,
        details={"sale_id": str(sale.id), "item_id": str(item_id)},
    )
    return item


def _assert_in_stock(
    session: Session,
    ctx: TenantContext,
    sale: Sale,
    product_id: UUID,
    qty: Decimal,
    *,
    replacing: UUID | None = None,
) -> None:
    """Le panier ne dépasse pas le stock d'un article suivi (ADR 0109).

    Toutes les lignes du même article comptent ensemble ; `replacing` est la ligne dont
    la quantité change. La confirmation revérifie, verrou posé.
    """
    others = sum(
        (
            line.qty
            for line in get_items(session, ctx, sale.id)
            if line.product_id == product_id and line.id != replacing
        ),
        Decimal("0"),
    )
    inventory_service.assert_available(session, ctx, product_id=product_id, qty=others + qty)


def remove_item(session: Session, ctx: TenantContext, sale_id: UUID, item_id: UUID) -> None:
    """Retire une ligne d'un brouillon (ADR 0020)."""
    sale = _locked_draft(session, ctx, sale_id)
    item = _get_item(session, ctx, sale, item_id)

    repository = SaleItemRepository(session, ctx)
    repository.remove(item)
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        business_error = _translate(exc, details={"sale_id": str(sale_id)})
        if business_error is None:
            raise
        raise business_error from exc


def clear_items(session: Session, ctx: TenantContext, sale_id: UUID) -> list[SaleItem]:
    """« Vider le panier » (prompt 50, bloc P, ADR 0150) : toutes les lignes en une fois.

    Le client, « Avec TVA » et la date restent sur le brouillon. Les lignes retirées sont
    rendues telles qu'elles étaient : l'écran les garde pour « Annuler ».
    """
    sale = _locked_draft(session, ctx, sale_id)
    items = list(get_items(session, ctx, sale.id))
    repository = SaleItemRepository(session, ctx)
    for item in items:
        repository.remove(item)
    try:
        session.flush()
    except (IntegrityError, DBAPIError) as exc:
        business_error = _translate(exc, details={"sale_id": str(sale_id)})
        if business_error is None:
            raise
        raise business_error from exc
    return items


#: Marge sur l'heure d'une ligne remise : horloges du serveur et de la base.
_RESTORE_CLOCK_SLACK = timedelta(minutes=1)


def restore_items(
    session: Session, ctx: TenantContext, sale_id: UUID, payload: SaleItemsRestore
) -> tuple[list[SaleItem], list[RestoreRefusal]]:
    """« Annuler » : remet des lignes retirées d'un brouillon (prompt 50, bloc P, ADR 0150).

    Chaque ligne revient avec sa quantité, son prix (changé ou non) et son motif, sa
    remise et son rang (`created_at` d'origine, borné à la vie du brouillon). Le prix de
    la fiche et le taux sont relus comme à l'ajout. Les règles de l'ajout s'appliquent :
    article vendable, quantité permise par l'unité, stock de la boutique (ADR 0109). Une
    ligne que le stock ne permet plus est refusée avec le message habituel ; les autres
    reviennent. Une ligne déjà là (même article, même rang) ⇒ 409 : un second « Annuler »
    ne double rien.
    """
    sale = _locked_draft(session, ctx, sale_id)
    latest = datetime.now(UTC) + _RESTORE_CLOCK_SLACK
    for line in payload.items:
        if not sale.created_at <= line.created_at <= latest:
            raise ValidationFailedError(
                "Cette ligne ne vient pas de ce panier.",
                details={"created_at": line.created_at.isoformat()},
            )
    present = {(item.product_id, item.created_at) for item in get_items(session, ctx, sale.id)}
    if any((line.product_id, line.created_at) in present for line in payload.items):
        raise RestoreAlreadyDoneError(details={"sale_id": str(sale.id)})

    restored: list[SaleItem] = []
    refused: list[RestoreRefusal] = []
    repository = SaleItemRepository(session, ctx)
    for line in sorted(payload.items, key=lambda entry: entry.created_at):
        price = products_service.assert_sellable(session, ctx, line.product_id)
        products_service.assert_quantity_fits(session, ctx, line.product_id, line.qty)
        try:
            _assert_in_stock(session, ctx, sale, line.product_id, line.qty)
        except BusinessRuleError as refusal:
            refused.append(
                RestoreRefusal(
                    product_id=line.product_id, code=refusal.code, message=refusal.message
                )
            )
            continue
        tax_rate, whole_franc = _line_tax(session, ctx, sale, line.product_id)
        gross = line.qty * line.unit_price
        if line.discount > gross:
            raise DiscountExceedsLineError(details={"product_id": str(line.product_id)})
        changed = line.unit_price != price.unit_price
        item = repository.add(
            SaleItem(
                company_id=ctx.company_id,
                sale_id=sale.id,
                product_id=line.product_id,
                price_id=price.price_id,
                qty=line.qty,
                unit_price=line.unit_price,
                list_price=price.unit_price,
                price_reason=(line.price_reason or None) if changed else None,
                unit_cost=Decimal("0"),
                discount=line.discount,
                tax_rate=tax_rate,
                tax_whole_franc=whole_franc,
                created_at=line.created_at,
            )
        )
        _flush(session, item, details={"product_id": str(line.product_id)})
        restored.append(item)
    return restored, refused


# ----------------------------------------------------------------- confirmation


def confirm_sale(
    session: Session,
    ctx: TenantContext,
    sale_id: UUID,
    payload: SaleConfirm,
    *,
    ip_address: str | None = None,
) -> Sale:
    """Confirme une vente, dans l'ordre du § 5.1, en une seule transaction.

    Ce service n'ouvre ni ne valide aucune transaction : c'est la dépendance
    `get_tenant_session` qui l'a ouverte et qui la validera. Une exception levée
    ici — stock insuffisant, plafond de crédit, prix disparu — remonte jusqu'à
    elle et annule **tout** : la vente reste `draft`, aucun mouvement ne subsiste,
    aucun événement n'est écrit, le stock est intact (T39).
    """
    # 1. Vente verrouillée, brouillon, non vide.
    repository = SaleRepository(session, ctx)
    sale = repository.get_for_update(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")
    if sale.status != "draft":
        raise SaleNotDraftError(details={"sale_id": str(sale.id), "status": sale.status})

    # 2. Lignes ordonnées par `product_id` croissant : c'est cet ordre, et lui
    #    seul, qui élimine l'interblocage entre deux caisses vendant les deux
    #    mêmes articles (§ 5). Le verrou de stock est posé par `t20_inv_apply`.
    item_repository = SaleItemRepository(session, ctx)
    items = item_repository.for_sale_ordered_by_product(sale.id)
    if not items:
        raise SaleEmptyError(details={"sale_id": str(sale.id)})

    # Le client rapide d'un devis devient une fiche maintenant, et seulement maintenant :
    # une transformation abandonnée n'a créé personne (ADR 0136). Même transaction : un
    # refus plus loin annule aussi la fiche.
    if sale.customer_id is None and sale.pending_customer_name is not None:
        sale.customer_id = customers_service.find_or_create(
            session, ctx, name=sale.pending_customer_name, phone=sale.pending_customer_phone
        ).id
        sale.pending_customer_name = None
        sale.pending_customer_phone = None

    summaries = products_service.get_summaries(session, ctx, [item.product_id for item in items])
    # Mode de TVA relu maintenant (ADR 0147) : « Avec TVA » n'existe qu'en mode entreprises,
    # et une vente restée sans réponse suit la fiche de son client. Figé ensuite (CG069).
    mode, default_rate = _tax_context(session, ctx)
    if mode != "business":
        sale.with_vat = None
    elif sale.with_vat is None:
        sale.with_vat = _with_vat_of(session, ctx, sale.customer_id)
    whole_franc = vat.whole_franc(mode, sale.with_vat)

    lines: list[dict[str, str]] = []
    changed_prices: list[SaleItem] = []
    for item in items:
        # 3. Snapshots : prix et intervalle ouverts, taux figé. Un prix changé à la
        #    caisse est gardé ; sinon la ligne suit la fiche du moment (ADR 0107).
        price = products_service.assert_sellable(session, ctx, item.product_id)
        typed = item.list_price is not None and item.unit_price != item.list_price
        item.price_id = price.price_id
        item.list_price = price.unit_price
        if typed:
            changed_prices.append(item)
        else:
            item.unit_price = price.unit_price
            item.price_reason = None
        item.tax_rate = _rate_for(summaries.get(item.product_id), mode, sale.with_vat, default_rate)
        item.tax_whole_franc = whole_franc

        # 4-5. Sortie de stock au CMP, puis recopie du coût dans la ligne.
        item.unit_cost, item.cost_unknown = _release_stock(
            session, ctx, item, summaries.get(item.product_id)
        )
        _flush(
            session,
            item,
            details={
                "sale_id": str(sale.id),
                "product_id": str(item.product_id),
                "unit_price": str(price.unit_price),
            },
        )
        lines.append(
            confirmed_line_payload(
                sale_item_id=item.id,
                product_id=item.product_id,
                qty=item.qty,
                unit_price=item.unit_price,
                unit_cost=item.unit_cost,
                net_amount=item.net_amount,
                tax_amount=item.tax_amount,
            )
        )

    # 6. La vente passe confirmée. Les totaux, eux, sont déjà à jour : chaque
    #    écriture de ligne a déclenché `sale_recompute_totals`.
    session.refresh(sale)
    total = sale.total
    # Une ou plusieurs parts (paiement mixte, ADR 0141) : chaque moyen une seule fois.
    parts = payload.parts()
    paid = finance_service.check_payment_parts(parts)
    if paid > total:
        raise OverpaymentError(details={"paid_amount": str(paid), "total": str(total)})

    sale.status = "confirmed"
    sale.confirmed_at = datetime.now(UTC)
    # Une vente sans date saisie est vendue quand elle est confirmée (ADR 0088) : le
    # brouillon de la veille ne range pas son chiffre d'affaires sur la veille, ni sur
    # un mois clos. `sold_at = created_at` : personne n'a touché à la date.
    if sale.sold_at == sale.created_at:
        sale.sold_at = sale.confirmed_at
    _flush(session, sale, details={"sale_id": str(sale.id)})

    # 7. Volet financier : ce qui est encaissé, puis ce qui reste dû.
    for part in parts:
        finance_service.record_sale_payment(
            session,
            ctx,
            sale_id=sale.id,
            amount=part.amount,
            method=part.method,
            ip_address=ip_address,
        )
    outstanding = total - paid
    if outstanding > 0:
        finance_service.open_customer_debt(
            session,
            ctx,
            sale_id=sale.id,
            customer_id=sale.customer_id,
            principal=outstanding,
            due_date=None if payload.due_date is None else payload.due_date.date(),
            ip_address=ip_address,
        )

    # 8. Audit critique, puis outbox. Les deux dans la transaction.
    session.refresh(sale)
    audit_critical(
        session,
        ctx,
        action=AuditAction.CONFIRM,
        entity_table="sales",
        entity_id=sale.id,
        after=_audited(sale),
        ip_address=ip_address,
    )
    for item in changed_prices:
        audit_critical(
            session,
            ctx,
            action=AuditAction.UPDATE,
            entity_table="sale_items",
            entity_id=item.id,
            before={"unit_price": str(item.list_price)},
            after={
                "unit_price": str(item.unit_price),
                "list_price": str(item.list_price),
                "price_reason": item.price_reason,
                "product_id": str(item.product_id),
                "sale_id": str(sale.id),
                "sale_no": sale.sale_no,
            },
            ip_address=ip_address,
        )
    emit(
        session,
        ctx,
        event_type=EventType.SALE_CONFIRMED,
        aggregate_type=AGGREGATE_TYPE,
        aggregate_id=sale.id,
        payload=sale_confirmed_payload(
            sale_id=sale.id,
            sale_no=sale.sale_no,
            customer_id=sale.customer_id,
            sold_at=sale.sold_at,
            subtotal=sale.subtotal,
            discount_total=sale.discount_total,
            tax_total=sale.tax_total,
            total=sale.total,
            paid_total=sale.paid_total,
            lines=lines,
        ),
    )
    return sale


# ------------------------------------------------------------------- annulation


def cancel_sale(
    session: Session,
    ctx: TenantContext,
    sale_id: UUID,
    payload: SaleCancel,
    *,
    ip_address: str | None = None,
) -> Sale:
    """Annule une vente confirmée, dans l'ordre du § 5.2.

    L'annulation n'est **pas** un substitut au retour : une vente encaissée ou
    déjà retournée se corrige par un retour, pas en effaçant la trace. La règle
    est celle du § 5.2, telle quelle (ADR 0023).
    """
    # La dette avant la vente : c'est l'ordre d'un règlement, que le trigger
    # `pa_sale_rollup` prolonge jusqu'à la vente (ADR 0062). L'ordre inverse
    # s'interbloquerait avec un règlement simultané.
    finance_service.lock_sale_debt(session, ctx, sale_id)
    repository = SaleRepository(session, ctx)
    sale = repository.get_for_update(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")

    # 1. Refus : pas un brouillon, pas déjà annulée, pas de retour, pas d'encaissement.
    if sale.status == "cancelled":
        raise SaleAlreadyCancelledError(details={"sale_id": str(sale.id)})
    if sale.status != "confirmed":
        raise SaleNotConfirmedError(details={"sale_id": str(sale.id), "status": sale.status})
    if has_returns(session, ctx, sale.id):
        raise SaleHasReturnsError(details={"sale_id": str(sale.id)})
    if finance_service.has_settled_payment(session, ctx, sale.id):
        raise SaleHasPaymentError(
            details={"sale_id": str(sale.id), "paid_total": str(sale.paid_total)}
        )

    return _cancel_confirmed(
        session, ctx, sale, before=_audited(sale), reason=payload.reason, ip_address=ip_address
    )


def _cancel_confirmed(
    session: Session,
    ctx: TenantContext,
    sale: Sale,
    *,
    before: dict[str, Any],
    reason: str,
    ip_address: str | None,
    correction: dict[str, Any] | None = None,
) -> Sale:
    """Étapes 2 à 5 du § 5.2, communes à l'annulation et à la correction (ADR 0119).

    La vente est verrouillée et ses refus vérifiés par l'appelant. `correction` dit le
    brouillon qui la remplace : il entre dans l'audit, et l'événement nomme qui corrige.
    """
    # 2-3. Un mouvement inverse par sortie. `inv_reversal_uq` garantit l'unicité :
    #      une seconde annulation ne peut pas doubler le stock (T15).
    item_ids = [item.id for item in SaleItemRepository(session, ctx).for_sale(sale.id)]
    movements = inventory_service.sale_out_movements(session, ctx, item_ids)
    reversed_ids = [
        inventory_service.reverse_sale_out(session, ctx, movement).id for movement in movements
    ]

    # 4. Dette liée : abandonnée si rien n'a été réglé, refus sinon.
    finance_service.write_off_sale_debt(
        session, ctx, sale_id=sale.id, reason=reason, ip_address=ip_address
    )

    # 5. Statut, date et motif. `sales_cancel_coherent` exige les trois ensemble.
    sale.status = "cancelled"
    sale.cancelled_at = datetime.now(UTC)
    sale.cancel_reason = reason
    _flush(session, sale, details={"sale_id": str(sale.id)})

    after = _audited(sale)
    if correction is not None:
        after["correction"] = correction
    audit_critical(
        session,
        ctx,
        action=AuditAction.CANCEL,
        entity_table="sales",
        entity_id=sale.id,
        before=before,
        after=after,
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.SALE_CANCELLED,
        aggregate_type=AGGREGATE_TYPE,
        aggregate_id=sale.id,
        payload=sale_cancelled_payload(
            sale_id=sale.id,
            sale_no=sale.sale_no,
            sold_at=sale.sold_at,
            total=sale.total,
            reason=reason,
            reversed_movement_ids=reversed_ids,
            cancelled_by_user_id=ctx.user_id,
            corrected_by_user_id=ctx.user_id if correction is not None else None,
        ),
    )
    return sale


# ------------------------------------------------------------------- correction

#: Délai pour « Corriger cette vente », compté depuis la confirmation à l'heure du
#: serveur (ADR 0119). Décision du propriétaire du 11 novembre 2026.
CORRECTION_WINDOW = timedelta(minutes=10)

#: Motif d'annulation d'une vente corrigée, lu tel quel par l'écran et l'historique.
CORRECTION_REASON = "Corrigée"


def _correction_now() -> datetime:
    """L'heure réelle du serveur : jamais celle du téléphone.

    Pas `clock.now()` : `confirmed_at` est écrit à l'heure réelle, une heure figée
    (ADR 0065) fausserait le délai. Les tests figent cette fonction-ci.
    """
    return datetime.now(UTC)


def correction_seconds_left(
    sale: Sale, *, has_returns: bool, debt_status: str | None, corrected: bool
) -> int | None:
    """Secondes qui restent pour corriger la vente, ou `None` si elle ne se corrige pas.

    Le serveur seul compte : l'écran décompte à partir de ce nombre.
    """
    if (
        sale.status != "confirmed"
        or sale.confirmed_at is None
        or corrected
        or has_returns
        or debt_status not in (None, "open")
    ):
        return None
    left = int((sale.confirmed_at + CORRECTION_WINDOW - _correction_now()).total_seconds())
    return left if left > 0 else None


def correct_sale(
    session: Session,
    ctx: TenantContext,
    sale_id: UUID,
    *,
    ip_address: str | None = None,
) -> Sale:
    """« Corriger cette vente » : annuler et refaire, en une transaction (ADR 0119).

    Verrous dans l'ordre de l'annulation (dette, puis vente, ADR 0062 et 0088), puis
    les paiements de la confirmation et le stock. Les encaissements de la
    confirmation sont contre-passés (ADR 0038), la vente est annulée avec le motif
    « Corrigée », et un brouillon identique est ouvert, relié par `corrects_sale_id`.
    Rend ce brouillon. Aucun argent ne sort, aucun droit d'annuler n'est donné.
    """
    finance_service.lock_sale_debt(session, ctx, sale_id)
    repository = SaleRepository(session, ctx)
    sale = repository.get_for_update(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")

    details: dict[str, Any] = {"sale_id": str(sale.id)}
    # Vu après le verrou : la seconde de deux personnes lit le brouillon de la première.
    existing = repository.correction_of(sale.id)
    if existing is not None:
        raise SaleAlreadyCorrectedError(
            details={**details, "draft_id": str(existing.id), "draft_sale_no": existing.sale_no}
        )
    if sale.status == "cancelled":
        raise SaleAlreadyCancelledError(details=details)
    if sale.status != "confirmed" or sale.confirmed_at is None:
        raise SaleNotConfirmedError(details={**details, "status": sale.status})
    if _correction_now() - sale.confirmed_at > CORRECTION_WINDOW:
        raise CorrectionWindowClosedError(
            details={**details, "confirmed_at": sale.confirmed_at.isoformat()}
        )
    if has_returns(session, ctx, sale.id):
        raise CorrectionAfterReturnError(details=details)
    if finance_service.sale_debt_moved(session, ctx, sale.id):
        raise SalePaidAfterConfirmationError(details=details)

    before = _audited(sale)
    finance_service.cancel_sale_payments(
        session, ctx, sale_id=sale.id, reason=CORRECTION_REASON, ip_address=ip_address
    )
    session.refresh(sale)
    draft = _correction_draft(session, ctx, sale)
    _cancel_confirmed(
        session,
        ctx,
        sale,
        before=before,
        reason=CORRECTION_REASON,
        ip_address=ip_address,
        correction={"draft_id": str(draft.id), "draft_sale_no": draft.sale_no},
    )
    session.refresh(draft)
    return draft


def _correction_draft(session: Session, ctx: TenantContext, sale: Sale) -> Sale:
    """Le brouillon qui remplace `sale` : même client, mêmes lignes.

    Un prix changé à la caisse et son motif sont repris (ADR 0107) ; une ligne au prix
    de la fiche suit la fiche du moment, comme toute ligne ajoutée. Pas de contrôle de
    stock ici : le stock de la vente annulée lui revient dans la même transaction, et
    la confirmation contrôle de toute façon (ADR 0109).
    """
    draft = SaleRepository(session, ctx).add(
        Sale(
            company_id=ctx.company_id,
            customer_id=sale.customer_id,
            sale_no=next_document_number(session, ctx, DOCUMENT_TYPE),
            status="draft",
            subtotal=Decimal("0"),
            discount_total=Decimal("0"),
            tax_total=Decimal("0"),
            paid_total=Decimal("0"),
            created_by=ctx.user_id,
            corrects_sale_id=sale.id,
            # La correction garde le choix de la vente d'origine (ADR 0147).
            with_vat=sale.with_vat,
        )
    )
    _flush(session, draft, details={"sale_id": str(sale.id)})

    item_repository = SaleItemRepository(session, ctx)
    for item in item_repository.for_sale(sale.id):
        price = products_service.assert_sellable(session, ctx, item.product_id)
        typed = item.list_price is not None and item.unit_price != item.list_price
        tax_rate, whole_franc = _line_tax(session, ctx, draft, item.product_id)
        copy = item_repository.add(
            SaleItem(
                company_id=ctx.company_id,
                sale_id=draft.id,
                product_id=item.product_id,
                price_id=price.price_id,
                qty=item.qty,
                unit_price=item.unit_price if typed else price.unit_price,
                list_price=price.unit_price,
                price_reason=item.price_reason if typed else None,
                unit_cost=Decimal("0"),
                discount=item.discount,
                tax_rate=tax_rate,
                tax_whole_franc=whole_franc,
            )
        )
        _flush(
            session,
            copy,
            details={"sale_id": str(sale.id), "product_id": str(item.product_id)},
        )
    return draft


# -------------------------------------------------------------------- privés


def _get_item(session: Session, ctx: TenantContext, sale: Sale, item_id: UUID) -> SaleItem:
    """Ligne appartenant à cette vente. Celle d'une autre vente donne 404."""
    item = SaleItemRepository(session, ctx).get_in_sale(sale.id, item_id)
    if item is None:
        raise NotFoundError("Ligne de vente introuvable.")
    return item


def _tax_context(session: Session, ctx: TenantContext) -> tuple[vat.TaxMode, Decimal]:
    """Mode de TVA et taux par défaut de la boutique, lus ensemble."""
    return companies_service.tax_mode(session, ctx), companies_service.default_tax_rate(
        session, ctx
    )


def _with_vat_of(session: Session, ctx: TenantContext, customer_id: UUID | None) -> bool | None:
    """« Avec TVA » d'une vente à ce client : sa case, en mode entreprises ; `None` sinon."""
    if companies_service.tax_mode(session, ctx) != "business":
        return None
    return customer_id is not None and customers_service.is_vat_liable(session, ctx, customer_id)


def _rate_for(
    summary: ProductSummary | None,
    mode: vat.TaxMode,
    with_vat: bool | None,
    default_rate: Decimal,
) -> Decimal:
    """Taux à figer sur une ligne (ADR 0022, 0147, `app/core/vat.py`).

    « Pas de TVA » force 0, même sur un produit à 18 % ; « pour tous » prend le taux de
    l'article ; « clients entreprises » ne taxe que les ventes « Avec TVA ». Aucune vente
    passée ne sera recalculée.
    """
    if summary is None:
        return Decimal("0")
    return vat.line_rate(
        mode,
        with_vat=with_vat,
        product_rate=summary.default_tax_rate,
        tax_exempt=summary.tax_exempt,
        default_rate=default_rate,
    )


def _line_tax(
    session: Session, ctx: TenantContext, sale: Sale, product_id: UUID
) -> tuple[Decimal, bool]:
    """Taux provisoire d'une ligne de brouillon, et son arrondi au franc."""
    mode, default_rate = _tax_context(session, ctx)
    summary = products_service.get_summaries(session, ctx, [product_id]).get(product_id)
    return _rate_for(summary, mode, sale.with_vat, default_rate), vat.whole_franc(
        mode, sale.with_vat
    )


def _retax_draft(session: Session, ctx: TenantContext, sale: Sale) -> None:
    """Recalcule le taux de chaque ligne d'un brouillon : client changé, case changée."""
    mode, default_rate = _tax_context(session, ctx)
    items = list(get_items(session, ctx, sale.id))
    summaries = products_service.get_summaries(session, ctx, [item.product_id for item in items])
    franc = vat.whole_franc(mode, sale.with_vat)
    for item in items:
        item.tax_rate = _rate_for(summaries.get(item.product_id), mode, sale.with_vat, default_rate)
        item.tax_whole_franc = franc
    _flush(session, sale, details={"sale_id": str(sale.id)})


def quote_line_tax(
    session: Session,
    ctx: TenantContext,
    product_id: UUID,
    *,
    with_vat: bool | None,
) -> tuple[Decimal, bool]:
    """Taux et arrondi qu'une ligne de vente prendrait aujourd'hui : la même règle pour un
    devis (façade du module Quotes, ADR 0136, 0147)."""
    mode, default_rate = _tax_context(session, ctx)
    summary = products_service.get_summaries(session, ctx, [product_id]).get(product_id)
    return _rate_for(summary, mode, with_vat, default_rate), vat.whole_franc(mode, with_vat)


def with_vat_for_customer(
    session: Session, ctx: TenantContext, customer_id: UUID | None
) -> bool | None:
    """« Avec TVA » préremplie d'après le client (façade du module Quotes, ADR 0147)."""
    return _with_vat_of(session, ctx, customer_id)


@dataclass(frozen=True, slots=True)
class QuoteDraftLine:
    """Ligne d'un devis reprise telle quelle dans le brouillon qui le transforme."""

    product_id: UUID
    qty: Decimal
    unit_price: Decimal
    discount: Decimal


def live_sale_for_quote(session: Session, ctx: TenantContext, quote_id: UUID) -> Sale | None:
    """La vente non annulée née d'un devis (brouillon ou confirmée), s'il y en a une."""
    return SaleRepository(session, ctx).live_for_quote(quote_id)


def sales_of_quotes(
    session: Session, ctx: TenantContext, quote_ids: Sequence[UUID]
) -> dict[UUID, SaleLink]:
    """La vente de chaque devis : la vivante d'abord, sinon la dernière annulée."""
    if not quote_ids:
        return {}
    links: dict[UUID, SaleLink] = {}
    for sale in SaleRepository(session, ctx).for_quotes(quote_ids):
        assert sale.quote_id is not None
        current = links.get(sale.quote_id)
        if current is None or (current.status == "cancelled" and sale.status != "cancelled"):
            links[sale.quote_id] = SaleLink(id=sale.id, sale_no=sale.sale_no, status=sale.status)
    return links


def quotes_with_live_draft(
    session: Session, ctx: TenantContext, quote_ids: Sequence[UUID]
) -> set[UUID]:
    """Les devis dont la vente est un brouillon en cours (ADR 0136) : ils n'expirent pas,
    la vente se confirme encore le lendemain."""
    if not quote_ids:
        return set()
    return {
        sale.quote_id
        for sale in SaleRepository(session, ctx).for_quotes(quote_ids)
        if sale.status == "draft" and sale.quote_id is not None
    }


def open_draft_for_quote(
    session: Session,
    ctx: TenantContext,
    *,
    quote_id: UUID,
    customer_id: UUID | None,
    pending_customer: tuple[str, str | None] | None = None,
    lines: Sequence[QuoteDraftLine],
    with_vat: bool | None = None,
) -> Sale:
    """Ouvre le brouillon qui transforme un devis, prérempli (ADR 0136).

    Le module Quotes a déjà verrouillé son devis : deux transformations simultanées se
    suivent, et la seconde reprend ce brouillon (`live_sale_for_quote`) au lieu d'en
    ouvrir un autre ; `sales_quote_live_uq` le garantit en base.

    Les lignes reprennent quantités, prix et remises **sans** le contrôle de stock du
    panier (ADR 0109) : le commerçant voit à l'écran la ligne qui dépasse et choisit de
    baisser la quantité ou de recevoir de la marchandise. La confirmation reste
    l'autorité, et ne vend jamais au-delà du stock. Un prix différent de la fiche est
    gardé comme un prix changé à la caisse (ADR 0107).

    `pending_customer` : le client rapide du devis (nom, téléphone). Il reste en attente
    sur le brouillon ; sa fiche n'est créée qu'à la confirmation (`confirm_sale`).
    """
    if customer_id is not None:
        customers_service.assert_exists(session, ctx, customer_id)
    sale = SaleRepository(session, ctx).add(
        Sale(
            company_id=ctx.company_id,
            customer_id=customer_id,
            sale_no=next_document_number(session, ctx, DOCUMENT_TYPE),
            status="draft",
            subtotal=Decimal("0"),
            discount_total=Decimal("0"),
            tax_total=Decimal("0"),
            paid_total=Decimal("0"),
            created_by=ctx.user_id,
            quote_id=quote_id,
            # « Avec TVA » du devis, repris tel quel (ADR 0147).
            with_vat=with_vat if companies_service.tax_mode(session, ctx) == "business" else None,
            pending_customer_name=None if pending_customer is None else pending_customer[0],
            pending_customer_phone=None if pending_customer is None else pending_customer[1],
        )
    )
    _flush(session, sale, details={"quote_id": str(quote_id)})
    repository = SaleItemRepository(session, ctx)
    for line in lines:
        price = products_service.assert_sellable(session, ctx, line.product_id)
        tax_rate, whole_franc = _line_tax(session, ctx, sale, line.product_id)
        repository.add(
            SaleItem(
                company_id=ctx.company_id,
                sale_id=sale.id,
                product_id=line.product_id,
                price_id=price.price_id,
                qty=line.qty,
                unit_price=line.unit_price,
                list_price=price.unit_price,
                price_reason=None,
                unit_cost=Decimal("0"),
                discount=line.discount,
                tax_rate=tax_rate,
                tax_whole_franc=whole_franc,
            )
        )
    _flush(session, sale, details={"quote_id": str(quote_id)})
    return sale


def _release_stock(
    session: Session, ctx: TenantContext, item: SaleItem, summary: ProductSummary | None
) -> tuple[Decimal, bool]:
    """Sort la marchandise et rend le coût à figer sur la ligne (§ 5.1 étapes 4-5), et
    s'il est provisoire : l'article attendait son prix d'achat (ADR 0138).

    Un article non suivi en stock ne produit aucun mouvement, et son COGS vaut 0 :
    il n'a pas de coût moyen, puisqu'il n'a pas d'entrées.
    """
    if summary is None or not summary.is_stock_tracked:
        return Decimal("0"), False
    movement = inventory_service.record_sale_out(
        session, ctx, product_id=item.product_id, qty=item.qty, sale_item_id=item.id
    )
    return movement.unit_cost, movement.cost_unknown


def _audited(sale: Sale) -> dict[str, Any]:
    """Vue d'une vente pour l'audit : ce qui engage, rien de plus."""
    return {
        "id": str(sale.id),
        "sale_no": sale.sale_no,
        "status": sale.status,
        "customer_id": None if sale.customer_id is None else str(sale.customer_id),
        "total": str(sale.total),
        "paid_total": str(sale.paid_total),
        "cancel_reason": sale.cancel_reason,
        "quote_id": None if sale.quote_id is None else str(sale.quote_id),
    }


# ------------------------------------------------------------------ assemblages
# Les vues de lecture appartiennent au service : elles orchestrent plusieurs
# façades. Le router, lui, ne fait que les appeler (ADR 0010).


def build_read(
    sale: Sale,
    *,
    returned_total: Decimal | None,
    customer_name: str | None,
    debt_status: DebtStatus | None,
    item_count: int,
    returnable: bool,
    corrects: Sale | None = None,
    corrected_by: Sale | None = None,
    payment_methods: list[PaymentMethod] | None = None,
) -> SaleRead:
    """En-tête d'une vente, tel que la liste l'affiche.

    Tout ce qui touche aux retours est dérivé, jamais stocké : le solde est une
    soustraction, et « retournée » n'est pas un statut de `sale_status`. `None`
    signifie « aucun retour » — et se distingue d'un retour intégralement remisé,
    dont le remboursable est nul mais qui a bien eu lieu.
    """
    return SaleRead(
        payment_methods=payment_methods or [],
        id=sale.id,
        sale_no=sale.sale_no,
        customer_id=sale.customer_id,
        customer_name=customer_name,
        status=sale.status,
        sold_at=sale.sold_at,
        subtotal=sale.subtotal,
        discount_total=sale.discount_total,
        tax_total=sale.tax_total,
        total=sale.total,
        paid_total=sale.paid_total,
        balance=sale.total - sale.paid_total,
        debt_status=debt_status,
        has_returns=returned_total is not None,
        returned_total=Decimal("0") if returned_total is None else returned_total,
        cancel_reason=sale.cancel_reason,
        confirmed_at=sale.confirmed_at,
        cancelled_at=sale.cancelled_at,
        item_count=item_count,
        returnable=sale.status == "confirmed" and returnable,
        correction_seconds_left=correction_seconds_left(
            sale,
            has_returns=returned_total is not None,
            debt_status=debt_status,
            corrected=corrected_by is not None,
        ),
        corrects_sale=_link(corrects),
        corrected_by_sale=_link(corrected_by),
        quote_id=sale.quote_id,
        delivery_state=sale.delivery_state,
        pending_customer_name=sale.pending_customer_name,
        pending_customer_phone=sale.pending_customer_phone,
        with_vat=sale.with_vat,
    )


def _link(sale: Sale | None) -> SaleLink | None:
    return None if sale is None else SaleLink(id=sale.id, sale_no=sale.sale_no, status=sale.status)


def build_page(
    session: Session,
    ctx: TenantContext,
    sales: Sequence[Sale],
    returned_totals: dict[UUID, Decimal],
) -> list[SaleRead]:
    """En-têtes d'une page de ventes : noms des clients et statuts des dettes, un appel chacun."""
    names = customers_service.names_by_ids(
        session, ctx, [sale.customer_id for sale in sales if sale.customer_id is not None]
    )
    debt_statuses = finance_service.debt_statuses_for_sales(
        session, ctx, [sale.id for sale in sales]
    )
    methods = finance_service.payment_methods_for_sales(
        session, ctx, [sale.id for sale in sales if sale.status != "draft"]
    )
    items = SaleItemRepository(session, ctx)
    item_counts = items.counts_by_sale([sale.id for sale in sales])
    returnable = items.with_returnable_qty(
        [sale.id for sale in sales if sale.status == "confirmed"]
    )
    repository = SaleRepository(session, ctx)
    corrected_by = repository.corrections_of([sale.id for sale in sales if sale.status != "draft"])
    corrected_ids = [sale.corrects_sale_id for sale in sales if sale.corrects_sale_id]
    corrects = {sale.id: sale for sale in repository.by_ids(corrected_ids)} if corrected_ids else {}
    return [
        build_read(
            sale,
            returned_total=returned_totals.get(sale.id),
            customer_name=None if sale.customer_id is None else names.get(sale.customer_id),
            debt_status=debt_statuses.get(sale.id),
            item_count=item_counts.get(sale.id, 0),
            returnable=sale.id in returnable,
            corrects=None if sale.corrects_sale_id is None else corrects.get(sale.corrects_sale_id),
            corrected_by=corrected_by.get(sale.id),
            payment_methods=methods.get(sale.id),
        )
        for sale in sales
    ]


def build_item_reads(
    session: Session, ctx: TenantContext, items: Sequence[SaleItem]
) -> list[SaleItemRead]:
    """Lignes de vente, avec les libellés du produit et la quantité déjà retournée.

    Les libellés sont relus au référentiel comme sur le reçu : ce sont des noms, pas
    des montants (ADR 0050). Deux requêtes par lot, jamais une par ligne.
    """
    summaries = products_service.get_summaries(session, ctx, [item.product_id for item in items])
    returned = SaleReturnItemRepository(session, ctx).returned_qty_by_item(
        [item.id for item in items]
    )
    reads: list[SaleItemRead] = []
    for item in items:
        summary = summaries.get(item.product_id)
        reads.append(
            SaleItemRead(
                id=item.id,
                product_id=item.product_id,
                product_name=None if summary is None else summary.name,
                product_description=None if summary is None else summary.description,
                product_unit=None if summary is None else summary.unit,
                sku=None if summary is None else summary.sku,
                price_id=item.price_id,
                qty=item.qty,
                unit_price=item.unit_price,
                list_price=item.list_price,
                price_changed=item.list_price is not None and item.unit_price != item.list_price,
                price_reason=item.price_reason,
                unit_cost=item.unit_cost,
                cost_unknown=item.cost_unknown,
                discount=item.discount,
                tax_rate=item.tax_rate,
                net_amount=item.net_amount,
                tax_amount=item.tax_amount,
                line_total=item.line_total,
                returned_qty=returned.get(item.id, Decimal("0")),
                created_at=item.created_at,
            )
        )
    return reads


def build_detail(session: Session, ctx: TenantContext, sale: Sale) -> SaleDetail:
    """Vente complète : en-tête, lignes, règlements et dette éventuelle."""
    header = build_page(
        session, ctx, [sale], SaleRepository(session, ctx).returned_totals([sale.id])
    )[0]
    debt = finance_service.debt_for_sale(session, ctx, sale.id)
    items = get_items(session, ctx, sale.id)
    return SaleDetail(
        **header.model_dump(),
        seller_name=seller_name(session, ctx, sale),
        tax_breakdown=tax_breakdown(items),
        items=build_item_reads(session, ctx, items),
        payments=finance_service.payment_reads_for_sale(session, ctx, sale.id),
        debt=None if debt is None else DebtRead.model_validate(debt),
    )


def tax_breakdown(items: Sequence[SaleItem]) -> list[TaxLine]:
    """TVA par taux : la somme des TVA de ligne, jamais recalculée sur le total (ADR 0147).

    La somme des lignes de ce détail est donc exactement `sales.tax_total`.
    """
    groups: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for item in items:
        if item.tax_rate <= 0:
            continue
        base, tax = groups.get(item.tax_rate, (Decimal("0"), Decimal("0")))
        groups[item.tax_rate] = (base + item.net_amount, tax + item.tax_amount)
    return [TaxLine(rate=rate, base=base, tax=tax) for rate, (base, tax) in sorted(groups.items())]


def seller_name(session: Session, ctx: TenantContext, sale: Sale) -> str | None:
    """Nom de l'utilisateur qui a saisi la vente ; `None` s'il n'existe plus."""
    return users_service.names_by_id(session, ctx, [sale.created_by]).get(sale.created_by)


def receipt_company(session: Session, ctx: TenantContext) -> ReceiptCompany:
    """L'en-tête de toute pièce de la boutique : ticket, facture, reçu de règlement."""
    company = companies_service.get_current_company(session, ctx)
    qr = companies_service.receipt_qr_target(session, ctx)
    return ReceiptCompany(
        qr_url=qr[0] if qr else None,
        qr_caption=qr[1] if qr else None,
        name=company.name,
        currency=company.currency,
        address=company.address,
        phone=company.phone,
        wave_number=company.wave_number,
        ninea=company.ninea,
        rc=company.rc,
        receipt_footer=company.receipt_footer,
        email=company.email,
        logo_updated_at=companies_service.logo_updated_at(session, ctx),
    )


def build_receipt(session: Session, ctx: TenantContext, sale_id: UUID) -> ReceiptRead:
    """Reçu d'une vente, en JSON (ADR 0022).

    Refusé sur un brouillon : un reçu atteste d'une transaction qui a eu lieu.
    Une vente annulée en garde un, au contraire — c'est la pièce qui explique
    pourquoi le client est reparti sans rien.

    Tout y est figé. Le prix, le taux et la remise viennent de la ligne, pas du
    référentiel : le reçu d'une vente de l'an dernier reste exact même si les
    tarifs ont changé depuis. Seuls le nom du produit et son SKU sont relus —
    c'est un libellé, pas un montant.
    """
    sale = get_sale(session, ctx, sale_id)
    if sale.status == "draft":
        raise SaleNotConfirmedError(details={"sale_id": str(sale.id), "status": sale.status})

    items = get_items(session, ctx, sale.id)
    summaries = products_service.get_summaries(session, ctx, [item.product_id for item in items])

    customer = None
    if sale.customer_id is not None:
        record = customers_service.get_customer(session, ctx, sale.customer_id)
        customer = ReceiptCustomer(
            id=record.id,
            code=record.code,
            name=record.name,
            phone=record.phone,
            ninea=record.ninea,
            trade_register=record.trade_register,
        )

    lines: list[ReceiptLine] = []
    for item in items:
        summary = summaries.get(item.product_id)
        lines.append(
            ReceiptLine(
                product_id=item.product_id,
                sku="" if summary is None else summary.sku,
                name="Produit supprimé" if summary is None else summary.name,
                description=None if summary is None else summary.description,
                unit="piece" if summary is None else summary.unit,
                qty=item.qty,
                unit_price=item.unit_price,
                discount=item.discount,
                tax_rate=item.tax_rate,
                tax_amount=item.tax_amount,
                line_total=item.line_total,
            )
        )

    return ReceiptRead(
        sale_id=sale.id,
        sale_no=sale.sale_no,
        status=sale.status,
        sold_at=sale.sold_at,
        confirmed_at=sale.confirmed_at,
        company=receipt_company(session, ctx),
        customer=customer,
        seller_name=seller_name(session, ctx, sale),
        lines=lines,
        subtotal=sale.subtotal,
        discount_total=sale.discount_total,
        tax_total=sale.tax_total,
        total=sale.total,
        paid_total=sale.paid_total,
        balance=sale.total - sale.paid_total,
        payments=finance_service.payment_reads_for_sale(session, ctx, sale.id),
        corrected=sale.status == "cancelled"
        and SaleRepository(session, ctx).correction_of(sale.id) is not None,
        returns=[
            ReceiptReturn(
                return_no=row.return_no, returned_at=row.returned_at, total_refund=row.total_refund
            )
            for row in reversed(SaleReturnRepository(session, ctx).for_sale(sale.id))
        ],
        with_vat=sale.with_vat,
        tax_breakdown=tax_breakdown(items),
    )


@dataclass(frozen=True, slots=True)
class PdfDocument:
    """Un PDF prêt à rendre : son nom de fichier et ses octets (ADR 0113)."""

    filename: str
    content: bytes


def receipt_pdf(
    session: Session, ctx: TenantContext, sale_id: UUID, fmt: Literal["ticket", "a4"]
) -> PdfDocument:
    """Ticket ou facture en PDF, depuis la même lecture que l'écran (`build_receipt`)."""
    receipt = build_receipt(session, ctx, sale_id)
    logo = companies_service.logo_png(session, ctx)
    tz = companies_service.get_timezone(session, ctx)
    if fmt == "a4":
        content = documents.render_invoice(receipt, logo_png=logo, tz=tz)
        kind = "Facture"
    else:
        content = documents.render_ticket(receipt, logo_png=logo, tz=tz)
        kind = "Ticket"
    return PdfDocument(documents.filename(kind, receipt.sale_no, receipt.company.name), content)


def return_slip_pdf(session: Session, ctx: TenantContext, return_id: UUID) -> PdfDocument:
    """Bon de retour en PDF : le retour, la vente d'origine et ses libellés figés."""
    sale_return = get_return(session, ctx, return_id)
    detail = build_return_detail(session, ctx, sale_return)
    receipt = build_receipt(session, ctx, sale_return.sale_id)
    items = {item.id: item for item in get_items(session, ctx, sale_return.sale_id)}
    summaries = products_service.get_summaries(
        session, ctx, [item.product_id for item in items.values()]
    )
    lines = []
    for line in detail.items:
        item = items[line.sale_item_id]
        summary = summaries.get(item.product_id)
        lines.append(
            documents.SlipLine(
                name="Produit supprimé" if summary is None else summary.name,
                qty=line.qty,
                unit_price=item.unit_price,
                refund_amount=line.refund_amount,
            )
        )
    content = documents.render_return_slip(
        detail,
        receipt,
        lines,
        logo_png=companies_service.logo_png(session, ctx),
        tz=companies_service.get_timezone(session, ctx),
    )
    return PdfDocument(
        documents.filename("Retour", detail.return_no, receipt.company.name), content
    )


# ------------------------------------------------------------------- retours
# Un retour n'annule pas une vente : il enregistre que de la marchandise est
# revenue. La vente reste vraie, ses totaux ne bougent pas, et son statut ne
# change pas — « retournée » est une information dérivée (§ 4.6).


def get_return(session: Session, ctx: TenantContext, return_id: UUID) -> SaleReturn:
    """Retour du tenant courant. Celui d'une autre entreprise donne 404."""
    sale_return = SaleReturnRepository(session, ctx).get(return_id)
    if sale_return is None:
        raise NotFoundError("Retour introuvable.")
    return sale_return


def list_returns_for_sale(
    session: Session, ctx: TenantContext, sale_id: UUID
) -> Sequence[SaleReturn]:
    """Retours d'une vente, du plus récent au plus ancien."""
    get_sale(session, ctx, sale_id)
    return SaleReturnRepository(session, ctx).for_sale(sale_id)


def _refund_amounts(item: SaleItem, qty: Decimal) -> tuple[Decimal, Decimal]:
    """Remboursable TTC et part de taxe d'une quantité rendue (§ 4.7).

    Le § 4.7 donne `qty × (unit_price − discount/qty) × (1 + tax_rate)`. La remise de
    la ligne est donc **proratisée** : rendre 3 articles sur 10 rend trois dixièmes de
    la remise, pas la remise entière ni rien.

    L'arrondi, lui, reproduit exactement les colonnes générées de `sale_items` : on
    arrondit le net et la taxe **séparément**, puis on les additionne. Un seul arrondi
    sur le TTC ferait mieux au centime près sur un retour partiel, mais rendrait
    parfois un centime de moins que `line_total` sur un retour **total** — et un
    client qui rend tout ce qu'il a acheté doit récupérer ce qu'il a payé, à l'unité
    de centime. Contrepartie assumée : la somme de plusieurs retours partiels peut
    s'écarter d'un centime du total de la ligne.
    """
    gross = qty * item.unit_price
    prorated_discount = item.discount * qty / item.qty
    net_before_tax = gross - prorated_discount
    # Ligne « Avec TVA » d'un client entreprise : TVA au franc, comme sa colonne (ADR 0147).
    tax_refund = vat.tax_of(net_before_tax, item.tax_rate, franc=item.tax_whole_franc)
    return money.amount(net_before_tax) + tax_refund, tax_refund


def create_return(
    session: Session,
    ctx: TenantContext,
    sale_id: UUID,
    payload: SaleReturnCreate,
    *,
    ip_address: str | None = None,
) -> SaleReturn:
    """Enregistre un retour sur une vente confirmée, dans l'ordre du § 5.3.

    Comme la confirmation, ce service n'ouvre ni ne valide aucune transaction. Si la
    troisième ligne dépasse la quantité vendue, rien ne subsiste : ni l'en-tête, ni
    les deux premières lignes, ni leurs rentrées de stock, ni le numéro de retour.
    """
    # 1. Vente verrouillée et confirmée. Un brouillon n'a rien vendu ; une vente
    #    annulée a déjà tout repris — dans les deux cas il n'y a rien à rendre. Si la
    #    dette doit être déduite, elle se verrouille **avant** la vente : c'est l'ordre
    #    de tout règlement (`pa_sale_rollup`, ADR 0062 et 0088).
    if payload.offset_debt:
        finance_service.lock_sale_debt(session, ctx, sale_id)
    sale = SaleRepository(session, ctx).get_for_update(sale_id)
    if sale is None:
        raise NotFoundError("Vente introuvable.")
    if sale.status != "confirmed":
        raise SaleNotConfirmedError(details={"sale_id": str(sale.id), "status": sale.status})

    # 2. Date métier bornée des deux côtés. Aucun délai maximal de retour en V1 : rien
    #    dans le modèle n'en impose un, et l'inventer ferait refuser des retours
    #    légitimes (ADR 0025).
    now = datetime.now(UTC)
    returned_at = now if payload.returned_at is None else payload.returned_at
    if returned_at < sale.sold_at:
        raise ReturnBeforeSaleError(
            details={"returned_at": returned_at.isoformat(), "sold_at": sale.sold_at.isoformat()}
        )
    if returned_at > now:
        raise ReturnInFutureError(details={"returned_at": returned_at.isoformat()})

    # 3. Lignes demandées, rapportées aux lignes de la vente. L'ordre de parcours est
    #    celui des `product_id` croissants, comme à la confirmation : c'est lui qui
    #    élimine l'interblocage entre deux caisses touchant les deux mêmes articles.
    #    `sri_check` verrouille en plus la ligne de vente, `t20_inv_apply` le stock.
    requested = {line.sale_item_id: line.qty for line in payload.lines}
    items = {
        item.id: item
        for item in SaleItemRepository(session, ctx).for_sale_ordered_by_product(sale.id)
    }
    unknown = set(requested) - set(items)
    if unknown:
        raise ReturnLineNotInSaleError(
            details={"sale_item_ids": sorted(str(item_id) for item_id in unknown)}
        )
    returned_items = [items[item_id] for item_id in items if item_id in requested]
    summaries = products_service.get_summaries(
        session, ctx, [item.product_id for item in returned_items], include_deleted=True
    )
    # Entiers pour ce qui se compte (ADR 0150) ; rendre tout le reste d'une ancienne
    # ligne décimale reste permis. `sri_check` garde l'autorité sur le plafond.
    already = SaleReturnItemRepository(session, ctx).returned_qty_by_item(list(requested))
    for item in returned_items:
        summary = summaries.get(item.product_id)
        if summary is not None:
            units.assert_fits(
                summary.unit,
                requested[item.id],
                product_id=item.product_id,
                settles=requested[item.id] == item.qty - already.get(item.id, Decimal("0")),
            )

    # 4. En-tête. `total_refund`, `refunded_total` et `refund_status` ne sont pas
    #    fournis : les triggers `sri_totals` et `sr_status` les écrivent, et le
    #    numéro vient du compteur de l'entreprise (ADR 0021).
    sale_return = SaleReturnRepository(session, ctx).add(
        SaleReturn(
            company_id=ctx.company_id,
            sale_id=sale.id,
            return_no=next_document_number(session, ctx, RETURN_DOCUMENT_TYPE),
            reason=payload.reason,
            returned_at=returned_at,
            created_by=ctx.user_id,
        )
    )
    _flush(session, sale_return, details={"sale_id": str(sale.id)})

    lines: list[dict[str, str]] = []
    for item in returned_items:
        qty = requested[item.id]
        refund_amount, tax_refund = _refund_amounts(item, qty)

        # 5. Montants figés aux prix et taux historiques, coût recopié de la ligne.
        return_item = SaleReturnItemRepository(session, ctx).add(
            SaleReturnItem(
                company_id=ctx.company_id,
                return_id=sale_return.id,
                sale_item_id=item.id,
                qty=qty,
                refund_amount=refund_amount,
                tax_refund=tax_refund,
                unit_cost=item.unit_cost,
                cost_unknown=item.cost_unknown,
            )
        )
        # Détails capturés avant le flush risqué : après un rejet, la transaction est
        # morte et relire un attribut expiré échouerait à son tour (ADR 0010).
        _flush(
            session,
            return_item,
            details={
                "sale_item_id": str(item.id),
                "requested": str(qty),
                "sold": str(item.qty),
            },
        )

        # 6. Rentrée en stock, au coût de sortie. Un article non suivi n'en produit
        #    aucune, exactement comme il n'avait produit aucune sortie.
        summary = summaries.get(item.product_id)
        if summary is not None and summary.is_stock_tracked:
            inventory_service.record_customer_return_in(
                session,
                ctx,
                product_id=item.product_id,
                qty=qty,
                unit_cost=item.unit_cost,
                return_item_id=return_item.id,
                cost_unknown=item.cost_unknown,
            )

        lines.append(
            returned_line_payload(
                return_item_id=return_item.id,
                sale_item_id=item.id,
                product_id=item.product_id,
                qty=qty,
                refund_amount=refund_amount,
                tax_refund=tax_refund,
                unit_cost=item.unit_cost,
            )
        )

    # 7. Audit critique, puis outbox — les deux dans la transaction.
    session.refresh(sale_return)
    audit_critical(
        session,
        ctx,
        action=AuditAction.INSERT,
        entity_table="sale_returns",
        entity_id=sale_return.id,
        after=_audited_return(sale_return),
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.SALE_RETURNED,
        aggregate_type=AGGREGATE_TYPE,
        aggregate_id=sale.id,
        payload=sale_returned_payload(
            return_id=sale_return.id,
            return_no=sale_return.return_no,
            sale_id=sale.id,
            sale_no=sale.sale_no,
            sold_at=sale.sold_at,
            returned_at=sale_return.returned_at,
            total_refund=sale_return.total_refund,
            lines=lines,
        ),
    )

    # 8. Déduction de la dette restante, d'abord (ADR 0097) : ce que le client doit
    #    encore sur cette vente baisse de la valeur rendue, sans sortie d'argent.
    if payload.offset_debt:
        debt = finance_service.open_debt_for_sale(session, ctx, sale.id)
        amount = Decimal("0") if debt is None else min(sale_return.total_refund, debt.balance)
        if debt is not None and amount > 0:
            sale_return = _settle_return(
                session,
                ctx,
                sale_return,
                amount=amount,
                method=OFFSET_METHOD,
                debt_id=debt.id,
                ip_address=ip_address,
            )
        sale_return = _waive_written_off_part(session, ctx, sale_return, ip_address=ip_address)
    return sale_return


def _refund_due(sale_return: SaleReturn) -> Decimal:
    """Ce qui reste à rendre : ni déjà rendu, ni soldé sans argent."""
    return sale_return.total_refund - sale_return.refunded_total - sale_return.waived_total


def _waive_written_off_part(
    session: Session,
    ctx: TenantContext,
    sale_return: SaleReturn,
    *,
    ip_address: str | None,
) -> SaleReturn:
    """Solde sans argent ce qu'un retour doit au-delà de l'argent versé (prompt 32, C1).

    Seulement quand la dette de la vente a été abandonnée (ADR 0029) : le client rend des
    articles qu'il n'a payés qu'en partie, et la part jamais versée ne se rend pas — ni en
    argent (plafonné à ce qui est entré en caisse, ADR 0097), ni en compensation (plus de
    dette ouverte). Sans cela, le retour restait « à régler » pour toujours. Jamais plus que
    ce qui a été abandonné, moins ce que les retours précédents de la vente en ont déjà
    soldé. Audit critique ; aucun événement (aucun argent ne bouge, ADR 0103).
    """
    debt = finance_service.debt_for_sale(session, ctx, sale_return.sale_id)
    if debt is None or debt.status != "written_off":
        return sale_return
    returns = SaleReturnRepository(session, ctx).for_sale(sale_return.sale_id)
    cash_left = finance_service.cash_left_to_refund(
        session, ctx, sale_return.sale_id, [item.id for item in returns]
    )
    already = sum(
        (item.waived_total for item in returns if item.id != sale_return.id), Decimal("0")
    )
    waived = min(_refund_due(sale_return) - max(cash_left, Decimal("0")), debt.balance - already)
    if waived <= 0:
        return sale_return
    before = _audited_return(sale_return)
    sale_return.waived_total += waived
    session.flush()
    session.refresh(sale_return)
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="sale_returns",
        entity_id=sale_return.id,
        before=before,
        after={**_audited_return(sale_return), "waived_because": "debt_written_off"},
        ip_address=ip_address,
    )
    return sale_return


def refund_return(
    session: Session,
    ctx: TenantContext,
    return_id: UUID,
    payload: RefundCreate,
    *,
    ip_address: str | None = None,
) -> SaleReturn:
    """Règle tout ou partie d'un retour, dans l'ordre du § 5.4.

    Deux règlements sont possibles, et le gérant choisit : la trésorerie, ou la
    compensation d'une dette du client par ce qui lui est dû (`offset`, ADR 0024).
    Le troisième cas du § 5.3 — ne rien régler — ne s'appelle pas : c'est l'état dans
    lequel le retour est né.

    Rembourser en plusieurs fois est prévu : le reste dû se recalcule à chaque appel,
    et `refund_status` passe par `partial` avant `settled` (T20).
    """
    # 1. Retour verrouillé, reste dû calculé sous ce verrou. Sans lui, deux
    #    remboursements concurrents liraient le même `refunded_total` et
    #    concluraient tous deux qu'il reste de quoi payer. La dette de la vente se
    #    verrouille **avant** : c'est l'ordre de l'annulation d'un paiement, dont le
    #    trigger `refund_rollup` atteint le retour après la dette (ADR 0088).
    repository = SaleReturnRepository(session, ctx)
    unlocked = repository.get(return_id)
    if unlocked is not None:
        finance_service.lock_sale_debt(session, ctx, unlocked.sale_id)
    sale_return = repository.get_for_update(return_id)
    if sale_return is None:
        raise NotFoundError("Retour introuvable.")

    before = _audited_return(sale_return)
    due = _refund_due(sale_return)
    details: dict[str, Any] = {
        "return_id": str(sale_return.id),
        "amount": str(payload.amount),
        "refund_due": str(due),
    }
    # Contrôle doublé, dans l'esprit de l'ADR 0014 : `refund_check` (`CG041`) reste
    # l'autorité, celui-ci ne sert qu'à nommer le reste dû dans le cas courant.
    if payload.amount > due:
        raise finance_service.RefundExceedsDueError(details=details)

    if payload.method == OFFSET_METHOD:
        # 2a. Compensation : l'argent ne sort pas, il éteint ce que le client doit.
        debt = finance_service.open_debt_for_sale(session, ctx, sale_return.sale_id)
        if debt is None:
            raise NoDebtToOffsetError(details=details)
        if payload.amount > debt.balance:
            raise OffsetExceedsDebtError(
                details={**details, "debt_id": str(debt.id), "balance": str(debt.balance)}
            )
        debt_id: UUID | None = debt.id
    else:
        # 2b. Trésorerie : jamais plus que l'argent versé sur la vente, moins ce qui a
        #     déjà été rendu (ADR 0097). Après une dette abandonnée, la valeur des
        #     articles dépasse ce qui est entré en caisse.
        returns = SaleReturnRepository(session, ctx).for_sale(sale_return.sale_id)
        left = finance_service.cash_left_to_refund(
            session, ctx, sale_return.sale_id, [item.id for item in returns]
        )
        if payload.amount > left:
            raise finance_service.RefundExceedsPaidError(
                details={**details, "cash_left": str(max(left, Decimal("0")))}
            )
        debt_id = None
    return _settle_return(
        session,
        ctx,
        sale_return,
        amount=payload.amount,
        method=payload.method,
        reference=payload.reference,
        debt_id=debt_id,
        before=before,
        ip_address=ip_address,
    )


def _settle_return(
    session: Session,
    ctx: TenantContext,
    sale_return: SaleReturn,
    *,
    amount: Decimal,
    method: RefundMethod,
    debt_id: UUID | None,
    reference: str | None = None,
    before: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> SaleReturn:
    """Écrit un règlement de retour, puis son audit critique et `sale_return.refunded`.

    Compensation si `debt_id` est donné (ADR 0024), trésorerie sinon. Les contrôles
    (reste dû, dette ouverte, argent versé) sont faits par l'appelant ; les triggers
    restent l'autorité.
    """
    if before is None:
        before = _audited_return(sale_return)
    if debt_id is not None:
        payment, _inflow = finance_service.record_return_offset(
            session,
            ctx,
            sale_return_id=sale_return.id,
            debt_id=debt_id,
            amount=amount,
            ip_address=ip_address,
        )
    else:
        # 2b. Trésorerie : un `outflow` rattaché au retour, puis son lettrage.
        payment, _refund = finance_service.record_return_refund(
            session,
            ctx,
            sale_return_id=sale_return.id,
            amount=amount,
            method=method,
            reference=reference,
            ip_address=ip_address,
        )

    # 3. `refunded_total` et `refund_status` viennent des triggers, jamais d'ici.
    session.refresh(sale_return)
    audit_critical(
        session,
        ctx,
        action=AuditAction.UPDATE,
        entity_table="sale_returns",
        entity_id=sale_return.id,
        before=before,
        after=_audited_return(sale_return),
        ip_address=ip_address,
    )
    emit(
        session,
        ctx,
        event_type=EventType.SALE_RETURN_REFUNDED,
        aggregate_type=RETURN_AGGREGATE_TYPE,
        aggregate_id=sale_return.id,
        payload=sale_return_refunded_payload(
            return_id=sale_return.id,
            return_no=sale_return.return_no,
            sale_id=sale_return.sale_id,
            payment_id=payment.id,
            amount=amount,
            method=payment.method,
            refunded_total=sale_return.refunded_total,
            total_refund=sale_return.total_refund,
            refund_status=sale_return.refund_status,
        ),
    )
    return sale_return


def _audited_return(sale_return: SaleReturn) -> dict[str, Any]:
    """Vue d'un retour pour l'audit : ce qui engage, rien de plus."""
    return {
        "id": str(sale_return.id),
        "return_no": sale_return.return_no,
        "sale_id": str(sale_return.sale_id),
        "total_refund": str(sale_return.total_refund),
        "refunded_total": str(sale_return.refunded_total),
        "waived_total": str(sale_return.waived_total),
        "refund_status": sale_return.refund_status,
        "reason": sale_return.reason,
    }


def build_return_read(sale_return: SaleReturn) -> SaleReturnRead:
    """En-tête d'un retour. `refund_due` est dérivé, jamais stocké."""
    return SaleReturnRead(
        id=sale_return.id,
        sale_id=sale_return.sale_id,
        return_no=sale_return.return_no,
        reason=sale_return.reason,
        returned_at=sale_return.returned_at,
        total_refund=sale_return.total_refund,
        refunded_total=sale_return.refunded_total,
        waived_total=sale_return.waived_total,
        refund_status=sale_return.refund_status,
        refund_due=_refund_due(sale_return),
        created_at=sale_return.created_at,
    )


def build_return_detail(
    session: Session, ctx: TenantContext, sale_return: SaleReturn
) -> SaleReturnDetail:
    """Retour complet : lignes rendues, lettrages et décaissements.

    Les deux questions du § 5.4 se lisent ici dans le même sens : `refunds` donne les
    lettrages, `payments` les sorties correspondantes. L'autre sens — d'un paiement
    vers ses retours — est rendu par Finance, qui possède les paiements.
    """
    header = build_return_read(sale_return)
    return SaleReturnDetail(
        **header.model_dump(),
        items=[
            SaleReturnItemRead.model_validate(item)
            for item in SaleReturnItemRepository(session, ctx).for_return(sale_return.id)
        ],
        refunds=[
            RefundLinkRead.model_validate(refund)
            for refund in finance_service.refunds_for_return(session, ctx, sale_return.id)
        ],
        payments=finance_service.payment_reads_for_return(session, ctx, sale_return.id),
    )


def build_return_list(session: Session, ctx: TenantContext, sale_id: UUID) -> SaleReturnList:
    """Retours d'une vente. Une vente en porte une poignée : pas de pagination."""
    returns = list_returns_for_sale(session, ctx, sale_id)
    return SaleReturnList(
        items=[build_return_read(sale_return) for sale_return in returns], total=len(returns)
    )


# ------------------------------------- façade de restitution (bande E)


def revenue_totals(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: datetime,
    period_to: datetime,
) -> dict[str, Decimal]:
    """Mesures de revenu et de coût de la période, telles que le § 4.10 les définit.

    Façade **lecture seule** pour la bande E : Analytics compose, Sales calcule sur
    ses propres tables. Aucun module ne lit `sale_items` à sa place.

        net_revenue = gross_revenue − discount_total − refund_net_amount
        cogs_net    = cogs_gross − cogs_returned

    Les retours sont rattachés au jour de la **vente d'origine**, et les ventes
    annulées comme les brouillons sont exclus. `tax_total` reste isolé : une taxe
    n'est pas un revenu (§ 4.10).
    """
    repository = SaleRevenueRepository(session, ctx)
    totals = repository.gross_totals(period_from=period_from, period_to=period_to)
    totals |= repository.return_totals(period_from=period_from, period_to=period_to)
    totals["net_revenue"] = (
        totals["gross_revenue"] - totals["discount_total"] - totals["refund_net_amount"]
    )
    totals["cogs_net"] = totals["cogs_gross"] - totals["cogs_returned"]
    # CA net des lignes à coût inconnu : sorti du bénéfice par l'appelant (ADR 0138).
    totals["unknown_cost_revenue"] = totals.pop("unknown_cost_gross") - totals.pop(
        "unknown_cost_refund"
    )
    totals["sale_count"] = Decimal(
        repository.confirmed_sale_count(period_from=period_from, period_to=period_to)
    )
    return totals


def confirmed_sale_count(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: datetime,
    period_to: datetime,
) -> int:
    """Nombre de ventes confirmées sur la période — des tickets, pas des lignes.

    Exposé à part pour la bande E : ce compte ne peut **pas** se lire sur
    `daily_sales_facts`, dont le grain est jour × produit. Sommer `sale_count` sur les
    produits compterait deux fois une vente à deux articles (ADR 0034).
    """
    return SaleRevenueRepository(session, ctx).confirmed_sale_count(
        period_from=period_from, period_to=period_to
    )


# ------------------------------------------------------- historique au point D


class DailyProductSales(NamedTuple):
    """Une journée de vente d'un produit, telle qu'elle était connue au soir de D."""

    day: date
    product_id: UUID
    qty: Decimal
    revenue: Decimal
    cogs: Decimal
    sale_count: int
    #: CA des lignes à coût connu : la base du gain (ADR 0138).
    margin_revenue: Decimal


def daily_product_sales_as_of(
    session: Session,
    ctx: TenantContext,
    *,
    day_from: date,
    as_of: date,
    timezone: str,
) -> list[DailyProductSales]:
    """Ventes nettes jour × produit **connues au soir de `as_of`** (§ 6.2).

    Façade lecture seule pour CoGes Intelligence. Point-in-time strict (ADR 0035) :
    une vente annulée après D compte à D, un retour enregistré après D n'est pas
    encore déduit. Les horodatages sont ceux du métier (`sold_at`, `cancelled_at`,
    `returned_at`). Seuls les jours où le produit s'est vendu figurent : la série
    dense est l'affaire de l'appelant.
    """
    rows = SaleHistoryRepository(session, ctx).daily_product_sales(
        day_from=day_from, as_of=as_of, timezone=timezone
    )
    return [DailyProductSales(*row) for row in rows]


def first_sale_days_as_of(
    session: Session, ctx: TenantContext, *, as_of: date, timezone: str
) -> dict[UUID, date]:
    """Premier jour de vente connu à `as_of`, par produit."""
    return SaleHistoryRepository(session, ctx).first_sale_days(as_of=as_of, timezone=timezone)


# ------------------------------------------------- clients (écrans 13 et 14, ADR 0072)


def last_sale_at_by_customer(session: Session, ctx: TenantContext) -> dict[UUID, datetime]:
    """Dernière visite de chaque client : sa dernière vente confirmée."""
    return SaleRepository(session, ctx).last_sale_at_by_customer()


def customer_totals_since(
    session: Session, ctx: TenantContext, customer_id: UUID, since: datetime
) -> tuple[Decimal, int, datetime | None]:
    """Acheté par un client depuis `since` (montant, nombre de visites) ; sa dernière visite."""
    return SaleRepository(session, ctx).customer_totals_since(customer_id, since)


def sale_ids_of_customer(session: Session, ctx: TenantContext, customer_id: UUID) -> list[UUID]:
    """Ventes d'un client, pour retrouver ce qu'il a payé dessus."""
    return SaleRepository(session, ctx).ids_of_customer(customer_id)


def product_ids_by_sale(
    session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]
) -> dict[UUID, list[UUID]]:
    """Articles de chaque vente, dans l'ordre de saisie."""
    return SaleItemRepository(session, ctx).product_ids_by_sale(sale_ids)


def sale_numbers(session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]) -> dict[UUID, str]:
    """Numéro de chaque vente du lot (« V-001044 »)."""
    if not sale_ids:
        return {}
    return {sale.id: sale.sale_no for sale in SaleRepository(session, ctx).by_ids(sale_ids)}


class InvoiceHead(NamedTuple):
    """Ce qu'une facture non soldée montre de sa vente : son numéro et sa date."""

    sale_no: str
    sold_at: datetime
    #: La vente est annulée : sa dette s'est éteinte avec elle (relevé, ADR 0143).
    cancelled: bool = False


def invoice_heads(
    session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]
) -> dict[UUID, InvoiceHead]:
    """Numéro et date de chaque vente du lot, pour la liste des factures (ADR 0140)."""
    if not sale_ids:
        return {}
    return {
        sale.id: InvoiceHead(sale.sale_no, sale.sold_at, sale.status == "cancelled")
        for sale in SaleRepository(session, ctx).by_ids(sale_ids)
    }


class SaleHead(NamedTuple):
    """Ce qu'une ligne de caisse dit d'une vente : son numéro et son client.

    `corrected` : la vente a été annulée par une correction ; `correcting` : elle en
    remplace une (ADR 0119).
    """

    sale_no: str
    customer_id: UUID | None
    corrected: bool = False
    correcting: bool = False


def sale_heads(
    session: Session, ctx: TenantContext, sale_ids: Sequence[UUID]
) -> dict[UUID, SaleHead]:
    """Numéro et client de chaque vente du lot (écran 21)."""
    if not sale_ids:
        return {}
    repository = SaleRepository(session, ctx)
    sales = repository.by_ids(list(set(sale_ids)))
    corrected = repository.corrections_of([sale.id for sale in sales if sale.status == "cancelled"])
    return {
        sale.id: SaleHead(
            sale.sale_no,
            sale.customer_id,
            corrected=sale.id in corrected,
            correcting=sale.corrects_sale_id is not None,
        )
        for sale in sales
    }


def return_heads(
    session: Session, ctx: TenantContext, return_ids: Sequence[UUID]
) -> dict[UUID, tuple[str, UUID]]:
    """Numéro et vente d'origine de chaque retour du lot (écran 21)."""
    if not return_ids:
        return {}
    return {
        sale_return.id: (sale_return.return_no, sale_return.sale_id)
        for sale_return in SaleReturnRepository(session, ctx).by_ids(list(set(return_ids)))
    }


def last_sale_at_by_product(session: Session, ctx: TenantContext) -> dict[UUID, datetime]:
    """Dernière vente confirmée de chaque article, pour « Vente rare » (ADR 0074)."""
    return SaleItemRepository(session, ctx).last_sale_at_by_product()


def unknown_cost_products(
    session: Session, ctx: TenantContext, *, period_from: datetime, period_to: datetime
) -> int:
    """Nombre d'articles vendus à coût inconnu sur la période (ADR 0138)."""
    return SaleRevenueRepository(session, ctx).unknown_cost_products(
        period_from=period_from, period_to=period_to
    )
