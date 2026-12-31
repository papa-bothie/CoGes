"""Routes HTTP du module Analytics. Aucune requête SQL ici.

Des routes en lecture seule et toutes servies par des agrégats **déjà
calculés** : l'état de l'argent sur une période, un classement de produits pour une
métrique nommée, une série journalière. Aucun calcul long dans une requête HTTP.

La permission est `analytics:read`, que le gérant et le comptable possèdent — pas le
vendeur : une caisse encaisse, elle n'a pas à lire la marge de l'entreprise.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from app.core import costs, pdf, queue
from app.core.deps import TenantSession, client_ip, require_permission, require_permissions
from app.core.errors import PermissionDeniedError
from app.core.repository import MAX_PAGE_SIZE
from app.modules.analytics import (
    documents,
    purchases,
    receipts,
    reports,
    service,
    spreadsheets,
    statements,
)
from app.modules.analytics.schemas import (
    MAX_RANKING_LIMIT,
    PEOPLE_PAGE_SIZE,
    CashJournal,
    CustomerSalePage,
    CustomerSheet,
    CustomerStatement,
    ExpensesSummary,
    FinanceOverview,
    HistoryPage,
    MoneyOverview,
    MoneyPeriod,
    NextWeekForecast,
    OpenDeliveryPage,
    OpenInvoicePage,
    PeoplePage,
    PersonPaymentPage,
    ProductHistory,
    ProductMetric,
    ProductRanking,
    ReceiptPage,
    SettlementReceipt,
    SupplierDeliveryPage,
    SupplierPaymentSlip,
    SupplierSheet,
    SupplierStatement,
    Timeseries,
    TimeseriesMeasure,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])
#: Reçus de règlement (ADR 0142) : servis par Restitution, qui compose Finance et Sales.
receipts_router = APIRouter(prefix="/settlements", tags=["settlements"])


@router.get("/overview", response_model=FinanceOverview)
def finance_overview(
    tenant: Annotated[TenantSession, Depends(require_permission("analytics:read"))],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> FinanceOverview:
    """Trésorerie, marge estimée et encours de la période.

    Les deux bornes sont **obligatoires** : un agrégat sans période est une
    requête sur tout l'historique, et personne ne pilote une entreprise sur « tout
    l'historique ».
    """
    return service.finance_overview(
        tenant.session, tenant.ctx, period_from=period_from, period_to=period_to
    )


# ------------------------------------------------------------- l'argent (écrans 17 à 21)


@router.get("/money", response_model=MoneyOverview)
def money_overview(
    tenant: Annotated[TenantSession, Depends(require_permission("analytics:read"))],
    period: Annotated[MoneyPeriod | None, Query()] = None,
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
) -> MoneyOverview:
    """Écran 17 « L'argent » : gagné ou perdu, la caisse et son graphique, ce qui est dû.

    `period` (aujourd'hui, les 7 derniers jours, le mois en cours) ou bien `from` et
    `to` (« Choisir des dates »). Les cartes de ce qui est dû sont `null` sans
    `debts:read` (ADR 0073).
    """
    return service.money_overview(
        tenant.session, tenant.ctx, period=period, period_from=period_from, period_to=period_to
    )


@router.get("/cash", response_model=CashJournal)
def cash_journal(
    tenant: Annotated[TenantSession, Depends(require_permission("analytics:read"))],
    day: Annotated[date | None, Query()] = None,
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = service.CASH_JOURNAL_PAGE,
) -> CashJournal:
    """Écran 21 « Entrées et sorties » d'un jour, d'une semaine ou d'un mois (ADR 0151).

    `from`/`to` (31 jours au plus) ou l'ancien `day` ; aujourd'hui par défaut. Totaux et
    totaux par jour sur toute la période, lignes par pages.

    `analytics:read` comme l'écran 17 : la caisse nomme les dépenses, que le vendeur
    ne lit pas.

    Les paiements annulés et leurs annulations sont listés, jamais comptés : rien ne
    s'efface (ADR 0038). Les compensations, qui ne touchent pas la caisse, sont écartées.
    """
    return service.cash_journal(
        tenant.session,
        tenant.ctx,
        day=day,
        period_from=period_from,
        period_to=period_to,
        page=page,
        page_size=page_size,
    )


@router.get("/expenses-summary", response_model=ExpensesSummary)
def expenses_summary(
    tenant: Annotated[TenantSession, Depends(require_permission("expenses:read"))],
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
) -> ExpensesSummary:
    """Écran 20, à droite : les dépenses par type (le mois en cours par défaut) et les
    cinq dernières, avec leur moyen de paiement."""
    return service.expenses_summary(
        tenant.session, tenant.ctx, period_from=period_from, period_to=period_to
    )


@router.get("/next-week", response_model=NextWeekForecast)
def next_week(
    tenant: Annotated[TenantSession, Depends(require_permission("insights:read"))],
) -> NextWeekForecast:
    """Écran 22c « Prévisions » : la semaine prochaine, article par article, avec sa
    fourchette, le modèle et la date du calcul, et le stock qui reste (ADR 0074)."""
    return service.next_week(tenant.session, tenant.ctx)


@router.get("/products", response_model=ProductRanking)
def product_ranking(
    tenant: Annotated[TenantSession, Depends(require_permission("analytics:read"))],
    metric: Annotated[ProductMetric, Query()],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
    limit: Annotated[int, Query(ge=1, le=MAX_RANKING_LIMIT)] = 10,
) -> ProductRanking:
    """Classement des produits pour **une** métrique, nommée dans la réponse.

    `metric` est obligatoire et scalaire : il n'existe pas de « meilleur produit »,
    seulement un produit qui génère le plus de marge, ou qui tourne le plus vite
    (décision 12). La métrique `future_potential` répond qu'elle arrive en phase 09
    plutôt que d'inventer une valeur.
    """
    return service.product_ranking(
        tenant.session,
        tenant.ctx,
        metric=metric,
        period_from=period_from,
        period_to=period_to,
        limit=limit,
    )


@router.get("/timeseries", response_model=Timeseries)
def timeseries(
    tenant: Annotated[TenantSession, Depends(require_permission("analytics:read"))],
    measure: Annotated[TimeseriesMeasure, Query()],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> Timeseries:
    """Série journalière du chiffre d'affaires net ou de la marge brute."""
    return service.timeseries(
        tenant.session,
        tenant.ctx,
        measure=measure,
        period_from=period_from,
        period_to=period_to,
    )


@router.get("/products/{product_id}/history", response_model=ProductHistory)
def product_history(
    product_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
) -> ProductHistory:
    """« Ce qui s'est passé » sur la fiche d'un article : ventes, livraisons, retours et
    corrections, avec le client, le fournisseur ou la raison (ADR 0071)."""
    return costs.mask(service.product_history(tenant.session, tenant.ctx, product_id), tenant.ctx)


# ------------------------------------------- clients et fournisseurs (écrans 13 à 16)
#
# Lisibles par qui lit les personnes (le vendeur aussi) ; les montants dus ne sortent
# qu'avec `debts:read` (ADR 0072). Ce qui ne parle que d'argent dû l'exige d'entrée.

Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Search = Annotated[str | None, Query(max_length=120)]


def _require_money(tenant: TenantSession) -> None:
    if not tenant.ctx.has_permission(service.MONEY_PERMISSION):
        raise PermissionDeniedError(details={"permission": service.MONEY_PERMISSION})


@router.get("/customers", response_model=PeoplePage)
def customers(
    tenant: Annotated[TenantSession, Depends(require_permission("customers:read"))],
    owing: Annotated[bool, Query()] = False,
    search: Search = None,
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> PeoplePage:
    """Liste des clients : qui vous doit d'abord, puis la dernière visite (écran 13)."""
    if owing:
        _require_money(tenant)
    return service.list_people(
        tenant.session,
        tenant.ctx,
        kind="customer",
        owing=owing,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/customers/{customer_id}", response_model=CustomerSheet)
def customer_sheet(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("customers:read"))],
) -> CustomerSheet:
    """Tuiles de la fiche client : sa dette, ses achats du mois, sa dernière visite."""
    return service.customer_sheet(tenant.session, tenant.ctx, customer_id)


@router.get("/customers/{customer_id}/open-invoices", response_model=OpenInvoicePage)
def customer_open_invoices(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
) -> OpenInvoicePage:
    """Factures non soldées du client, à cocher dans « Encaisser » (ADR 0140)."""
    return service.customer_open_invoices(tenant.session, tenant.ctx, customer_id)


@router.get("/customers/{customer_id}/receipts", response_model=ReceiptPage)
def customer_receipts(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> ReceiptPage:
    """« Ses reçus » : les reçus de règlement du client, du plus récent au plus ancien."""
    return receipts.customer_receipts(
        tenant.session, tenant.ctx, customer_id, page=page, page_size=page_size
    )


@receipts_router.get("/{settlement_id}/receipt", response_model=SettlementReceipt)
def settlement_receipt(
    settlement_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
) -> SettlementReceipt:
    """Reçu de règlement `RG-000001` d'un encaissement client, montants figés (ADR 0142).

    404 pour un paiement fournisseur, qui n'a pas de reçu de règlement, et pour un autre
    tenant.
    """
    return receipts.build_receipt(tenant.session, tenant.ctx, settlement_id)


@receipts_router.get(
    "/{settlement_id}/receipt/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Le reçu, en PDF"}},
)
def settlement_receipt_pdf(
    settlement_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
    format: Annotated[Literal["ticket", "a4"], Query()] = "a4",
) -> Response:
    """Ticket 80 mm (noir et blanc) ou A4 (vert), à télécharger ou partager (ADR 0113)."""
    document = receipts.receipt_pdf(tenant.session, tenant.ctx, settlement_id, format)
    return Response(
        content=document.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": pdf.attachment(document.filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@receipts_router.get("/{settlement_id}/payment-slip", response_model=SupplierPaymentSlip)
def supplier_payment_slip(
    settlement_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
) -> SupplierPaymentSlip:
    """Pièce de paiement fournisseur `PF-000001`, document interne (ADR 0144).

    404 pour un encaissement client (il a son reçu) et pour un autre tenant.
    """
    return receipts.build_payment_slip(tenant.session, tenant.ctx, settlement_id)


@receipts_router.get(
    "/{settlement_id}/payment-slip/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "La pièce, en PDF"}},
)
def supplier_payment_slip_pdf(
    settlement_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
    format: Annotated[Literal["ticket", "a4"], Query()] = "a4",
) -> Response:
    """Ticket 80 mm ou A4 vert, comme le reçu d'un client (ADR 0144)."""
    document = receipts.payment_slip_pdf(tenant.session, tenant.ctx, settlement_id, format)
    return _pdf_response(document.filename, document.content)


def _pdf_response(filename: str, content: bytes) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": pdf.attachment(filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/customers/{customer_id}/statement", response_model=CustomerStatement)
def customer_statement(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
) -> CustomerStatement:
    """Relevé de compte (ADR 0143) : solde au début, chaque mouvement daté, solde à la fin.

    Par défaut, depuis la plus ancienne facture non soldée jusqu'à aujourd'hui, dans le
    fuseau de la boutique.
    """
    return statements.build_statement(
        tenant.session, tenant.ctx, customer_id, period_from=period_from, period_to=period_to
    )


@router.get(
    "/customers/{customer_id}/statement/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Le relevé, en PDF"}},
)
def customer_statement_pdf(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
) -> Response:
    """Le relevé en A4 vert, mêmes chiffres que l'écran (ADR 0143)."""
    document = statements.statement_pdf(
        tenant.session, tenant.ctx, customer_id, period_from=period_from, period_to=period_to
    )
    return Response(
        content=document.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": pdf.attachment(document.filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/customers/{customer_id}/sales", response_model=CustomerSalePage)
def customer_sales(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("sales:read"))],
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> CustomerSalePage:
    """« Ses achats » : ses ventes avec leurs premiers articles."""
    return service.customer_sales(
        tenant.session, tenant.ctx, customer_id, page=page, page_size=page_size
    )


@router.get("/customers/{customer_id}/payments", response_model=PersonPaymentPage)
def customer_payments(
    customer_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> PersonPaymentPage:
    """« Ses paiements » : à la vente ou sur une dette."""
    return service.customer_payments(
        tenant.session, tenant.ctx, customer_id, page=page, page_size=page_size
    )


@router.get("/suppliers", response_model=PeoplePage)
def suppliers(
    tenant: Annotated[TenantSession, Depends(require_permission("suppliers:read"))],
    owing: Annotated[bool, Query()] = False,
    search: Search = None,
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> PeoplePage:
    """Liste des fournisseurs : à qui vous devez d'abord, puis la dernière livraison."""
    if owing:
        _require_money(tenant)
    return service.list_people(
        tenant.session,
        tenant.ctx,
        kind="supplier",
        owing=owing,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/suppliers/{supplier_id}", response_model=SupplierSheet)
def supplier_sheet(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("suppliers:read"))],
) -> SupplierSheet:
    """Tuiles de la fiche fournisseur : ce que vous lui devez, ses livraisons, ses articles."""
    return service.supplier_sheet(tenant.session, tenant.ctx, supplier_id)


@router.get("/suppliers/{supplier_id}/deliveries", response_model=SupplierDeliveryPage)
def supplier_deliveries(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> SupplierDeliveryPage:
    """« Ses livraisons » : chaque dette fournisseur et ses principaux articles."""
    return service.supplier_deliveries(
        tenant.session, tenant.ctx, supplier_id, page=page, page_size=page_size
    )


@router.get("/suppliers/{supplier_id}/open-deliveries", response_model=OpenDeliveryPage)
def supplier_open_deliveries(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
) -> OpenDeliveryPage:
    """Livraisons non soldées du fournisseur, à cocher dans « Payer » (ADR 0144)."""
    return service.supplier_open_deliveries(tenant.session, tenant.ctx, supplier_id)


@router.get("/suppliers/{supplier_id}/payment-slips", response_model=ReceiptPage)
def supplier_payment_slips(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> ReceiptPage:
    """« Ses paiements » à pièce `PF-…`, du plus récent au plus ancien (ADR 0144)."""
    return receipts.supplier_payment_slips(
        tenant.session, tenant.ctx, supplier_id, page=page, page_size=page_size
    )


@router.get("/suppliers/{supplier_id}/statement", response_model=SupplierStatement)
def supplier_statement(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
) -> SupplierStatement:
    """Relevé du fournisseur : ce que la boutique lui doit (ADR 0144)."""
    return statements.build_supplier_statement(
        tenant.session, tenant.ctx, supplier_id, period_from=period_from, period_to=period_to
    )


@router.get(
    "/suppliers/{supplier_id}/statement/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Le relevé, en PDF"}},
)
def supplier_statement_pdf(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("debts:read"))],
    period_from: Annotated[date | None, Query(alias="from")] = None,
    period_to: Annotated[date | None, Query(alias="to")] = None,
) -> Response:
    """Le relevé fournisseur en A4 vert, mêmes chiffres que l'écran (ADR 0144)."""
    document = statements.supplier_statement_pdf(
        tenant.session, tenant.ctx, supplier_id, period_from=period_from, period_to=period_to
    )
    return _pdf_response(document.filename, document.content)


@router.get("/suppliers/{supplier_id}/payments", response_model=PersonPaymentPage)
def supplier_payments(
    supplier_id: UUID,
    tenant: Annotated[TenantSession, Depends(require_permission("payments:read"))],
    page: Page = 1,
    page_size: PageSize = PEOPLE_PAGE_SIZE,
) -> PersonPaymentPage:
    """« Vos paiements » : ce que vous lui avez versé."""
    return service.supplier_payments(
        tenant.session, tenant.ctx, supplier_id, page=page, page_size=page_size
    )


@router.get("/history", response_model=HistoryPage)
def history(
    tenant: Annotated[TenantSession, Depends(require_permission("audit:read"))],
    page: Page = 1,
    page_size: PageSize = 20,
    actor_user_id: Annotated[UUID | None, Query()] = None,
    period_from: Annotated[datetime | None, Query(alias="from")] = None,
    period_to: Annotated[datetime | None, Query(alias="to")] = None,
) -> HistoryPage:
    """Historique de ce qui a été fait (écran 24d) : une phrase par geste qui compte.

    `audit:read`, comme le journal qu'il raconte (gérant et comptable).
    """
    return service.history(
        tenant.session,
        tenant.ctx,
        page=page,
        page_size=page_size,
        actor_user_id=actor_user_id,
        period_from=period_from,
        period_to=period_to,
    )


# ------------------------------------------------- exports PDF immédiats (ADR 0114)


def _pdf(
    tenant: TenantSession,
    request: Request,
    kind: str,
    *,
    place: reports.StockPlace | None = None,
    filters: reports.StockFilters = reports.NO_FILTERS,
    **period: date | None,
) -> Response:
    """Le PDF dans le corps, `no-store`, et l'export tracé (audit secondaire, ADR 0041)."""
    report = reports.pdf_report(
        tenant.session,
        tenant.ctx,
        reports.report_kind(kind),
        immediate=True,
        period_from=period.get("period_from"),
        period_to=period.get("period_to"),
        place=place,
        filters=filters,
    )
    _audit(tenant, request, kind, "pdf", place, filters)
    return _download(report.filename, report.content, "application/pdf")


def _audit(
    tenant: TenantSession,
    request: Request,
    kind: str,
    fmt: str,
    place: str | None = None,
    filters: reports.StockFilters | purchases.PurchaseFilters = reports.NO_FILTERS,
) -> None:
    """L'export tracé après coup par le worker (audit secondaire, ADR 0041)."""
    queue.enqueue(
        AUDIT_TASK,
        countdown=0,
        company_id=str(tenant.ctx.company_id),
        actor_user_id=str(tenant.ctx.user_id),
        action="export",
        entity_table="export_files",
        entity_id=None,
        diff={
            "kind": kind,
            "format": fmt,
            **({"location": place} if place else {}),
            **filters.params(),
        },
        ip_address=client_ip(request),
    )


def _download(filename: str, content: bytes, media_type: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": pdf.attachment(filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


#: Audit secondaire (canal 2) : l'export est tracé après coup, par le worker.
AUDIT_TASK = "audit.record"
_PDF: dict[int | str, dict[str, object]] = {
    200: {"content": {"application/pdf": {}}, "description": "Le document, en PDF"}
}


_XLSX: dict[int | str, dict[str, object]] = {
    200: {"content": {spreadsheets.MEDIA_TYPE: {}}, "description": "Le classeur Excel"}
}


def _stock_filters(
    category_id: Annotated[list[UUID] | None, Query(max_length=reports.MAX_CATEGORIES)] = None,
    in_stock: Annotated[bool, Query()] = False,
    watch: Annotated[bool, Query()] = False,
    values: Annotated[bool | None, Query()] = None,
) -> reports.StockFilters:
    """Les choix de la situation du stock (ADR 0160), communs au PDF et à l'Excel."""
    return reports.StockFilters(
        category_ids=tuple(category_id or ()), in_stock=in_stock, watch=watch, values=values
    )


@router.get("/stock/pdf", response_class=Response, responses=_PDF)
def stock_pdf(
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permissions(*reports.PDF_RIGHTS["stock"]))],
    filters: Annotated[reports.StockFilters, Depends(_stock_filters)],
    location: Annotated[reports.StockPlace | None, Query()] = None,
) -> Response:
    """État du stock à l'instant, en PDF (ADR 0114), un total par catégorie.

    `location` (ADR 0149) : `store` (en boutique), `reserve` (au dépôt) ou `all` (colonnes
    En boutique, Au dépôt, Total). Sans dépôt : `store` rend l'état d'avant, les deux
    autres 409 `depot_not_active`.

    Les choix de la situation à imprimer (ADR 0160) : `category_id` (se répète, avec les
    sous-catégories), `in_stock`, `watch` (épuisés et bientôt épuisés), `values=false`
    (sans les valeurs). `values=true` demande `costs:read`, sinon 403. Qui ne voit que la
    valeur totale ne l'a pas sur une liste filtrée.
    """
    return _pdf(tenant, request, "stock", place=location, filters=filters)


@router.get("/stock/xlsx", response_class=Response, responses=_XLSX)
def stock_xlsx(
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permissions(*reports.PDF_RIGHTS["stock"]))],
    filters: Annotated[reports.StockFilters, Depends(_stock_filters)],
    location: Annotated[reports.StockPlace | None, Query()] = None,
) -> Response:
    """État du stock à l'instant, en Excel : mêmes choix, mêmes chiffres et mêmes droits que
    le PDF (ADR 0149, 0160) ; les totaux par catégorie sur une seconde feuille."""
    place = reports.check_stock_place(tenant.session, tenant.ctx, location)
    cost_view = reports.stock_cost_view(tenant.ctx, filters)
    rows = reports.immediate_rows(tenant.session, tenant.ctx, "stock", place=place, filters=filters)
    if rows > spreadsheets.MAX_ROWS:
        raise spreadsheets.SpreadsheetTooLargeError(
            details={"rows": rows, "limit": spreadsheets.MAX_ROWS}
        )
    report = reports.stock_report(
        tenant.session, tenant.ctx, cost_view=cost_view, place=place, filters=filters
    )
    content = spreadsheets.stock_xlsx(report)
    _audit(tenant, request, "stock", "xlsx", report.place, filters)
    return _download(
        documents.filename("stock", report.masthead, place=report.place, ext="xlsx"),
        content,
        spreadsheets.MEDIA_TYPE,
    )


def _transfers(
    tenant: TenantSession, period_from: date, period_to: date
) -> reports.TransfersReport:
    reports.check_period(period_from, period_to)
    return reports.transfers_report(
        tenant.session, tenant.ctx, period_from=period_from, period_to=period_to
    )


@router.get("/transfers/pdf", response_class=Response, responses=_PDF)
def transfers_pdf(
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permissions(*reports.TRANSFERS_RIGHTS))],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> Response:
    """Transferts entre la boutique et le dépôt sur une période, en PDF (ADR 0149).

    Quantités seulement, aucun coût ; 366 jours au plus.
    """
    report = _transfers(tenant, period_from, period_to)
    content = documents.render_transfers(report)
    _audit(tenant, request, "transfers", "pdf")
    return _download(documents.filename("transfers", report.masthead), content, "application/pdf")


@router.get("/transfers/xlsx", response_class=Response, responses=_XLSX)
def transfers_xlsx(
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permissions(*reports.TRANSFERS_RIGHTS))],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> Response:
    """Transferts sur une période, en Excel (ADR 0149) : une ligne par article transféré."""
    report = _transfers(tenant, period_from, period_to)
    content = spreadsheets.transfers_xlsx(report)
    _audit(tenant, request, "transfers", "xlsx")
    return _download(
        documents.filename("transfers", report.masthead, ext="xlsx"),
        content,
        spreadsheets.MEDIA_TYPE,
    )


@router.get("/expenses/pdf", response_class=Response, responses=_PDF)
def expenses_pdf(
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permissions(*reports.PDF_RIGHTS["expenses"]))],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> Response:
    """Dépenses par type sur une période (366 jours au plus), en PDF (ADR 0114)."""
    return _pdf(tenant, request, "expenses", period_from=period_from, period_to=period_to)


def _purchase_filters(
    supplier_id: Annotated[list[UUID] | None, Query(max_length=purchases.MAX_SUPPLIERS)] = None,
    location: Annotated[purchases.PurchasePlace | None, Query()] = None,
    status: Annotated[purchases.PurchaseStatus | None, Query()] = None,
) -> purchases.PurchaseFilters:
    """Les choix de l'export des achats (ADR 0161), communs au PDF et à l'Excel."""
    return purchases.PurchaseFilters(
        supplier_ids=tuple(supplier_id or ()), location=location, status=status
    )


_PURCHASES = Depends(require_permissions(*reports.PDF_RIGHTS["purchases"]))


@router.get("/purchases/pdf", response_class=Response, responses=_PDF)
def purchases_pdf(
    request: Request,
    tenant: Annotated[TenantSession, _PURCHASES],
    filters: Annotated[purchases.PurchaseFilters, Depends(_purchase_filters)],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> Response:
    """Achats reçus sur une période (366 jours au plus), en PDF (ADR 0161).

    `supplier_id` (se répète), `location` (`store`, `reserve`), `status` (`paid`, `partial`,
    `due`). Prix d'achat et totaux de ligne avec `costs:read` seulement.
    """
    report = reports.pdf_report(
        tenant.session,
        tenant.ctx,
        "purchases",
        immediate=True,
        period_from=period_from,
        period_to=period_to,
        purchase_filters=filters,
    )
    _audit(tenant, request, "purchases", "pdf", filters=filters)
    return _download(report.filename, report.content, "application/pdf")


@router.get("/purchases/xlsx", response_class=Response, responses=_XLSX)
def purchases_xlsx(
    request: Request,
    tenant: Annotated[TenantSession, _PURCHASES],
    filters: Annotated[purchases.PurchaseFilters, Depends(_purchase_filters)],
    period_from: Annotated[date, Query(alias="from")],
    period_to: Annotated[date, Query(alias="to")],
) -> Response:
    """Achats reçus sur une période, en Excel : mêmes choix, mêmes chiffres et mêmes droits
    que le PDF ; les totaux par fournisseur sur une seconde feuille (ADR 0161)."""
    reports.check_period(period_from, period_to)
    rows = purchases.count(tenant.session, tenant.ctx, period_from=period_from, period_to=period_to)
    if rows > spreadsheets.MAX_ROWS:
        raise spreadsheets.SpreadsheetTooLargeError(
            details={"rows": rows, "limit": spreadsheets.MAX_ROWS}
        )
    report = purchases.purchases_report(
        tenant.session,
        tenant.ctx,
        period_from=period_from,
        period_to=period_to,
        filters=filters,
    )
    content = spreadsheets.purchases_xlsx(report)
    _audit(tenant, request, "purchases", "xlsx", filters=filters)
    return _download(
        documents.filename("purchases", report.masthead, ext="xlsx"),
        content,
        spreadsheets.MEDIA_TYPE,
    )


@router.get("/debts/pdf", response_class=Response, responses=_PDF)
def debts_pdf(
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permissions(*reports.PDF_RIGHTS["debts"]))],
) -> Response:
    """Dettes clients et fournisseurs à ce jour, par ancienneté, en PDF (ADR 0114)."""
    return _pdf(tenant, request, "debts")
