"""Façade de services du module Analytics.

Compose, et possède **une** projection. Les charges viennent d'Expenses, la trésorerie
et les encours de Finance, le fuseau de Companies, le nombre de tickets et le calcul
de référence de Sales, le stock historique d'Inventory. Le revenu et le coût des
ventes, eux, se lisent sur `daily_sales_facts` : c'est la table de ce module, et la
promesse tenue de l'ADR 0030 — même réponse, autre source.

Une seule écriture, et elle ne vient jamais d'une requête HTTP : `rebuild_days`, que
le worker analytique appelle après COMMIT (ADR 0032). Aucun audit, aucun événement.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import clock, costs
from app.core.display import figure
from app.core.errors import ValidationFailedError
from app.core.money import amount as to_amount
from app.core.money import quantity as to_quantity
from app.core.money import serialize
from app.core.tenancy import TenantContext
from app.modules.analytics import history as history_sentences
from app.modules.analytics.repository import DailySalesFactRepository
from app.modules.analytics.schemas import (
    DAILY_SERIES_DAYS,
    MAX_PERIOD_DAYS,
    MAX_RANKING_LIMIT,
    METRIC_LABELS,
    NAMED_ITEMS,
    PEOPLE_PAGE_SIZE,
    SERIES_LABELS,
    SUPPLIER_NAMED_PRODUCTS,
    BiggestExpense,
    CashDayTotal,
    CashJournal,
    CashJournalLine,
    CashLineKind,
    CashMethodTotal,
    CustomerSalePage,
    CustomerSaleRow,
    CustomerSheet,
    DailyCashPoint,
    DeliveryLineRow,
    ExpenseCategoryTotal,
    ExpensesSummary,
    FinanceOverview,
    HistoryLine,
    HistoryPage,
    MoneyBucket,
    MoneyOverview,
    MoneyPeriod,
    NextWeekForecast,
    NextWeekRow,
    OpenDeliveryPage,
    OpenDeliveryRow,
    OpenInvoicePage,
    OpenInvoiceRow,
    OwedRow,
    OwedSummary,
    PeoplePage,
    PersonPaymentPage,
    PersonPaymentRow,
    PersonRow,
    ProductHistory,
    ProductHistoryItem,
    ProductMetric,
    ProductRanking,
    ProductRankRow,
    RecentExpense,
    SupplierDeliveryPage,
    SupplierDeliveryRow,
    SupplierSheet,
    Timeseries,
    TimeseriesMeasure,
    TimeseriesPoint,
)
from app.modules.audit import service as audit_service
from app.modules.companies import service as companies_service
from app.modules.customers import service as customers_service
from app.modules.expenses import service as expenses_service
from app.modules.finance import service as finance_service
from app.modules.intelligence import serving as intelligence_serving
from app.modules.inventory import service as inventory_service
from app.modules.products import service as products_service
from app.modules.sales import service as sales_service
from app.modules.suppliers import service as suppliers_service


class PeriodInvertedError(ValidationFailedError):
    code = "period_inverted"
    default_message = "La date de début doit précéder la date de fin."


class PeriodTooLongError(ValidationFailedError):
    code = "period_too_long"
    default_message = f"La période ne peut pas dépasser {MAX_PERIOD_DAYS} jours."


def _check_period(period_from: date, period_to: date) -> None:
    """Refuse une plage inversée ou plus longue que la borne du module."""
    if period_from > period_to:
        raise PeriodInvertedError(
            details={"from": period_from.isoformat(), "to": period_to.isoformat()}
        )
    if (period_to - period_from).days + 1 > MAX_PERIOD_DAYS:
        raise PeriodTooLongError(details={"max_days": MAX_PERIOD_DAYS})


def _bounds(period_from: date, period_to: date, timezone: str) -> tuple[datetime, datetime]:
    """Bornes instantanées d'une plage de jours, inclusives des deux côtés.

    Dans le fuseau de **l'entreprise**, pas en UTC. `daily_sales_facts.day` est le jour
    local de la vente (§ 4.10) : des bornes UTC décriraient une autre période dès
    qu'une entreprise n'est pas à l'heure de Greenwich, et T32 comparerait alors deux
    plages différentes. Un gérant qui demande « du 1er au 30 » désigne ses journées,
    pas celles de Londres.

    Le dernier jour va jusqu'à sa dernière microseconde, sans quoi les encaissements
    de l'après-midi disparaîtraient du total.
    """
    _check_period(period_from, period_to)
    zone = ZoneInfo(timezone)
    start = datetime.combine(period_from, time.min, tzinfo=zone)
    end = datetime.combine(period_to, time.max, tzinfo=zone)
    return start, end


def _daily_series(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date,
    period_to: date,
    timezone: str,
) -> list[DailyCashPoint]:
    """Trente derniers jours de la période, jours sans mouvement compris.

    Les jours vides sont rendus à zéro plutôt qu'omis : une courbe trouée se lit
    comme une absence de données, pas comme une caisse immobile.
    """
    first_day = max(period_from, period_to - timedelta(days=DAILY_SERIES_DAYS - 1))
    start, end = _bounds(first_day, period_to, timezone)

    totals: dict[date, dict[str, Decimal]] = {}
    for day, direction, total in finance_service.daily_cash(
        session, ctx, period_from=start, period_to=end, timezone=timezone
    ):
        totals.setdefault(day, {})[direction] = total

    series: list[DailyCashPoint] = []
    day = first_day
    while day <= period_to:
        cash_in = totals.get(day, {}).get("inflow", Decimal("0"))
        cash_out = totals.get(day, {}).get("outflow", Decimal("0"))
        series.append(
            DailyCashPoint(
                day=day,
                cash_in=to_amount(cash_in),
                cash_out=to_amount(cash_out),
                net_cash=to_amount(cash_in - cash_out),
            )
        )
        day += timedelta(days=1)
    return series


def finance_overview(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date,
    period_to: date,
) -> FinanceOverview:
    """Trésorerie, résultat estimé et encours d'une période.

    Marge brute = CA net HT − coût des ventes net, aux définitions exactes du
    § 4.10 ; résultat estimé = marge brute − charges de la période. Ce n'est pas un
    résultat comptable : ni amortissement, ni provision, ni charge à payer. C'est
    la question du gérant, pas celle de son expert-comptable (décision 09).
    """
    timezone = companies_service.get_timezone(session, ctx)
    start, end = _bounds(period_from, period_to, timezone)

    cash = finance_service.cash_summary(session, ctx, period_from=start, period_to=end)
    # Le revenu et le coût des ventes viennent des agrégats déjà calculés : aucune
    # requête HTTP ne balaye `sale_items` (décision 14). Seul le nombre de tickets
    # reste compté sur `sales` — le grain des faits ne permet pas de le déduire.
    revenue = DailySalesFactRepository(session, ctx).period_totals(
        period_from=period_from, period_to=period_to
    )
    sale_count = sales_service.confirmed_sale_count(session, ctx, period_from=start, period_to=end)
    expenses = expenses_service.totals_by_kind(
        session, ctx, period_from=period_from, period_to=period_to
    )
    debts = finance_service.open_debt_totals(session, ctx)

    expenses_total = expenses["fixed"] + expenses["variable"]
    # Les lignes à coût inconnu sortent du bénéfice, jamais comptées à 0 F (ADR 0138).
    gross_margin = revenue["net_revenue"] - revenue["unknown_cost_revenue"] - revenue["cogs_net"]

    return FinanceOverview(
        period_from=period_from,
        period_to=period_to,
        cash_in=to_amount(cash["inflow"]),
        cash_out=to_amount(cash["outflow"]),
        net_cash=to_amount(cash["inflow"] - cash["outflow"]),
        net_revenue=to_amount(revenue["net_revenue"]),
        cogs_net=to_amount(revenue["cogs_net"]),
        gross_margin=to_amount(gross_margin),
        expenses_total=to_amount(expenses_total),
        fixed_expenses=to_amount(expenses["fixed"]),
        variable_expenses=to_amount(expenses["variable"]),
        estimated_result=to_amount(gross_margin - expenses_total),
        gross_revenue=to_amount(revenue["gross_revenue"]),
        discount_total=to_amount(revenue["discount_total"]),
        refund_net_amount=to_amount(revenue["refund_net_amount"]),
        tax_total=to_amount(revenue["tax_total"]),
        cogs_gross=to_amount(revenue["cogs_gross"]),
        cogs_returned=to_amount(revenue["cogs_returned"]),
        unknown_cost_revenue=to_amount(revenue["unknown_cost_revenue"]),
        unknown_cost_products=sales_service.unknown_cost_products(
            session, ctx, period_from=start, period_to=end
        ),
        sale_count=sale_count,
        receivables_open=to_amount(debts["customer"]),
        payables_open=to_amount(debts["supplier"]),
        daily=_daily_series(
            session, ctx, period_from=period_from, period_to=period_to, timezone=timezone
        ),
    )


# --------------------------------------------- reconstruction de la projection


def rebuild_days(session: Session, ctx: TenantContext, *, days: Sequence[date]) -> None:
    """Réécrit `daily_sales_facts` pour ces jours de vente (§ 6.1).

    Appelée **après COMMIT**, par le worker analytique, jamais depuis une requête
    HTTP. L'opération est idempotente : rejouer la même plage donne le même résultat,
    c'est le test T30. Elle purge aussi les faits devenus vides — une vente annulée ne
    laisse pas de fait fantôme, c'est le test T31.
    """
    DailySalesFactRepository(session, ctx).rebuild_days(list(days))


def day_of(session: Session, ctx: TenantContext, *, sold_at: datetime) -> date:
    """Jour de vente d'un instant, dans le fuseau de l'entreprise.

    Les retours sont rattachés au jour de la vente d'origine (§ 4.10) : c'est toujours
    `sold_at` qui décide du jour à réécrire, jamais la date du retour ni celle de
    l'annulation.
    """
    timezone = companies_service.get_timezone(session, ctx)
    return sold_at.astimezone(ZoneInfo(timezone)).date()


def today_in_company(session: Session, ctx: TenantContext) -> date:
    """Date du jour dans le fuseau de l'entreprise."""
    timezone = companies_service.get_timezone(session, ctx)
    return clock.today_in(timezone)


def period_bounds(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> tuple[datetime, datetime]:
    """Bornes instantanées d'une plage de jours, dans le fuseau de l'entreprise.

    Exposé pour la réconciliation T32, qui doit interroger deux sources — les faits,
    indexés par jour local, et le transactionnel, filtré sur des `timestamptz` — en
    parlant de la **même** période. Sans cela, le contrôle accuserait la
    reconstruction d'un écart qui ne serait qu'un décalage de fuseau.
    """
    return _bounds(period_from, period_to, companies_service.get_timezone(session, ctx))


def daily_revenue_and_margin(
    session: Session, ctx: TenantContext, *, period_from: date, period_to: date
) -> list[tuple[date, Decimal, Decimal]]:
    """`(jour, revenu net, marge brute)` pour chaque jour **ayant vendu**.

    Façade destinée au tableau de bord, qui compose plusieurs mesures et densifie
    lui-même la série : lui rendre deux `Timeseries` l'obligerait à les recoudre.
    Les jours sans vente sont absents — c'est à l'appelant de les rendre à zéro.
    """
    _check_period(period_from, period_to)
    return DailySalesFactRepository(session, ctx).daily_series(
        period_from=period_from, period_to=period_to
    )


# ------------------------------------------------- classements par métrique nommée


def product_ranking(
    session: Session,
    ctx: TenantContext,
    *,
    metric: ProductMetric,
    period_from: date,
    period_to: date,
    limit: int = 10,
) -> ProductRanking:
    """Classement des produits pour **une seule** métrique, qui se nomme en réponse.

    Aucune fusion, aucun score composite : la décision 12 l'interdit, et un « meilleur
    produit » n'existe pas. Les sept premières métriques se calculent sur les agrégats
    déjà construits ; la huitième attend les `forecasts` de la phase 09 et le dit.
    """
    _check_period(period_from, period_to)
    limit = max(1, min(limit, MAX_RANKING_LIMIT))
    label, unit = METRIC_LABELS[metric]

    if metric is ProductMetric.MARGIN and not costs.can_see_costs(ctx):
        # Le gain par article est au gérant seul (ADR 0137) : le classement est vide et le
        # dit, comme une métrique pas encore calculable.
        return ProductRanking(
            metric=metric,
            metric_label=label,
            unit=unit,
            period_from=period_from,
            period_to=period_to,
            unavailable_reason=costs.RESERVED_REASON,
            items=[],
        )
    if metric is ProductMetric.FUTURE_POTENTIAL:
        return _future_potential_ranking(
            session, ctx, period_from=period_from, period_to=period_to, limit=limit
        )
    if metric is ProductMetric.DAYS_SINCE_LAST_SALE:
        return _days_since_last_sale_ranking(
            session, ctx, period_from=period_from, period_to=period_to, limit=limit
        )

    repository = DailySalesFactRepository(session, ctx)
    totals = repository.product_totals(period_from=period_from, period_to=period_to)
    if not totals:
        return ProductRanking(
            metric=metric,
            metric_label=label,
            unit=unit,
            period_from=period_from,
            period_to=period_to,
            items=[],
        )

    values = _metric_values(
        session, ctx, metric=metric, totals=totals, period_from=period_from, period_to=period_to
    )
    ranked = sorted(values, key=lambda row: row[1], reverse=True)[:limit]
    return ProductRanking(
        metric=metric,
        metric_label=label,
        unit=unit,
        period_from=period_from,
        period_to=period_to,
        items=[
            ProductRankRow(product_id=product_id, product_name=name, value=rendered)
            for product_id, _, name, rendered in ranked
        ],
    )


#: Articles en stock lus au plus pour « Vente rare » : une boutique en compte quelques
#: centaines (même borne que la liste du stock, ADR 0071).
RARE_SALE_SCAN = 5000


def _days_since_last_sale_ranking(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date,
    period_to: date,
    limit: int,
) -> ProductRanking:
    """« Vente rare » (écran 22b) : jours depuis la dernière vente des articles **en
    stock**, le plus long d'abord. Un article jamais vendu compte depuis sa dernière
    entrée en stock. La période ne s'applique pas : c'est un état à aujourd'hui.
    """
    label, unit = METRIC_LABELS[ProductMetric.DAYS_SINCE_LAST_SALE]
    timezone = companies_service.get_timezone(session, ctx)
    today = clock.today_in(timezone)
    zone = ZoneInfo(timezone)
    lines, _ = inventory_service.get_stock(session, ctx, page=1, page_size=RARE_SALE_SCAN)
    last_sale = sales_service.last_sale_at_by_product(session, ctx)
    rows: list[tuple[UUID, int, str]] = []
    for line in lines:
        if not line.is_stock_tracked or line.qty_on_hand <= 0:
            continue
        since = last_sale.get(line.product_id) or line.last_movement_at
        if since is None:
            continue
        rows.append((line.product_id, (today - since.astimezone(zone).date()).days, line.name))
    rows.sort(key=lambda row: (-row[1], row[2].casefold()))
    return ProductRanking(
        metric=ProductMetric.DAYS_SINCE_LAST_SALE,
        metric_label=label,
        unit=unit,
        period_from=period_from,
        period_to=period_to,
        items=[
            ProductRankRow(product_id=product_id, product_name=name, value=str(days))
            for product_id, days, name in rows[:limit]
        ],
    )


def _future_potential_ranking(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date,
    period_to: date,
    limit: int,
) -> ProductRanking:
    """Métrique 8, lue sur les `forecasts` déjà produits par CoGes Intelligence.

    La période demandée ne s'applique pas : un potentiel futur porte sur les jours qui
    viennent, à partir de la dernière prévision produite, et la réponse le dit
    (`forecast_as_of`, `horizon_days`, `computed_at`). Aucune prévision ⇒ « données
    insuffisantes » plutôt qu'une valeur inventée (décision 13).
    """
    label, unit = METRIC_LABELS[ProductMetric.FUTURE_POTENTIAL]
    potential = intelligence_serving.future_potential(session, ctx)
    if potential is None:
        reason = (
            "CoGes Intelligence est désactivée pour cette entreprise."
            if not intelligence_serving.is_enabled(session, ctx)
            else "Données insuffisantes : aucune prévision n'a encore été produite."
        )
        return ProductRanking(
            metric=ProductMetric.FUTURE_POTENTIAL,
            metric_label=label,
            unit=unit,
            period_from=period_from,
            period_to=period_to,
            unavailable_reason=reason,
            items=[],
        )
    ranked = sorted(potential.rows, key=lambda row: Decimal(row.value), reverse=True)[:limit]
    return ProductRanking(
        metric=ProductMetric.FUTURE_POTENTIAL,
        metric_label=label,
        unit=unit,
        period_from=period_from,
        period_to=period_to,
        computed_at=potential.computed_at,
        forecast_as_of=potential.as_of,
        horizon_days=potential.horizon_days,
        items=[
            ProductRankRow(
                product_id=row.product_id,
                product_name=row.product_name,
                value=row.value,
                lower=row.lower,
                upper=row.upper,
                model_name=row.model_name,
                model_version=row.model_version,
            )
            for row in ranked
        ],
    )


def _metric_values(
    session: Session,
    ctx: TenantContext,
    *,
    metric: ProductMetric,
    totals: list[dict[str, Any]],
    period_from: date,
    period_to: date,
) -> list[tuple[UUID, Decimal, str, str]]:
    """`(product_id, valeur de tri, nom, valeur affichée)` pour chaque produit."""
    days = (period_to - period_from).days + 1

    if metric is ProductMetric.REVENUE:
        return [_money(row, row["net_revenue"]) for row in totals]
    if metric is ProductMetric.MARGIN:
        # Un article vendu seulement à coût inconnu n'a pas de gain à classer (ADR 0138).
        return [
            _money(row, row["margin"])
            for row in totals
            if row["unknown_cost_revenue"] == 0 or row["net_revenue"] != row["unknown_cost_revenue"]
        ]
    if metric is ProductMetric.QUANTITY:
        return [_units(row, row["net_qty_sold"]) for row in totals]
    if metric is ProductMetric.FREQUENCY:
        # Nombre de ventes distinctes contenant le produit : « vendu souvent », qui
        # n'est pas « beaucoup vendu » (§ 7 de l'Architecture).
        return [
            (
                row["product_id"],
                Decimal(row["sale_count"]),
                row["product_name"],
                str(row["sale_count"]),
            )
            for row in totals
        ]
    if metric is ProductMetric.VELOCITY:
        return [_units(row, row["net_qty_sold"] / days) for row in totals]
    if metric is ProductMetric.ROTATION:
        return _rotation(session, ctx, totals=totals, period_from=period_from, period_to=period_to)
    return _demand_trend(session, ctx, period_from=period_from, period_to=period_to, days=days)


def _money(row: dict[str, Any], value: Decimal) -> tuple[UUID, Decimal, str, str]:
    rounded = to_amount(value)
    return row["product_id"], rounded, row["product_name"], serialize(rounded)


def _units(row: dict[str, Any], value: Decimal) -> tuple[UUID, Decimal, str, str]:
    rounded = to_quantity(value)
    return row["product_id"], rounded, row["product_name"], serialize(rounded)


def _rotation(
    session: Session,
    ctx: TenantContext,
    *,
    totals: list[dict[str, Any]],
    period_from: date,
    period_to: date,
) -> list[tuple[UUID, Decimal, str, str]]:
    """Quantité écoulée rapportée au **stock moyen détenu** sur la période.

    Le stock moyen est reconstitué depuis le journal, fin de journée par fin de
    journée (ADR 0033) : le stock courant seul donnerait une rotation absurde pour un
    article écoulé puis réapprovisionné.

    Un produit dont le stock moyen est nul est **écarté** plutôt que rendu à zéro : sa
    rotation n'est pas faible, elle est indéfinie, et une division par zéro ne se
    présente pas comme un classement.
    """
    timezone = companies_service.get_timezone(session, ctx)
    averages = inventory_service.average_on_hand(
        session,
        ctx,
        product_ids=[row["product_id"] for row in totals],
        period_from=period_from,
        period_to=period_to,
        timezone=timezone,
    )
    rows: list[tuple[UUID, Decimal, str, str]] = []
    for row in totals:
        average = averages.get(row["product_id"], Decimal("0"))
        if average <= 0:
            continue
        turns = to_quantity(row["net_qty_sold"] / average)
        rows.append((row["product_id"], turns, row["product_name"], serialize(turns)))
    return rows


def _demand_trend(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date,
    period_to: date,
    days: int,
) -> list[tuple[UUID, Decimal, str, str]]:
    """Variation de la vélocité entre les deux moitiés de la période, en pourcentage.

    « La demande du produit G progresse de 18 % par rapport au mois précédent » — les
    deux fenêtres doivent être comparables, donc de même longueur. Une période d'un
    seul jour n'a pas deux moitiés : le classement est alors vide.

    Un produit absent de la première moitié n'a pas de progression **mesurable** : une
    variation par rapport à zéro est infinie, pas forte. Il est écarté, et le dire en
    l'écartant vaut mieux que d'afficher un pourcentage inventé.
    """
    half = days // 2
    if half == 0:
        return []
    repository = DailySalesFactRepository(session, ctx)
    early_to = period_from + timedelta(days=half - 1)
    late_from = period_to - timedelta(days=half - 1)

    early = {
        row["product_id"]: row["net_qty_sold"]
        for row in repository.product_totals(period_from=period_from, period_to=early_to)
    }
    rows: list[tuple[UUID, Decimal, str, str]] = []
    for row in repository.product_totals(period_from=late_from, period_to=period_to):
        before = early.get(row["product_id"], Decimal("0"))
        if before <= 0:
            continue
        change = to_amount((row["net_qty_sold"] - before) / before * 100)
        rows.append((row["product_id"], change, row["product_name"], serialize(change)))
    return rows


# ------------------------------------------------------------- séries temporelles


def timeseries(
    session: Session,
    ctx: TenantContext,
    *,
    measure: TimeseriesMeasure,
    period_from: date,
    period_to: date,
) -> Timeseries:
    """Série journalière d'une mesure nommée, jours creux rendus à zéro."""
    _check_period(period_from, period_to)
    rows = DailySalesFactRepository(session, ctx).daily_series(
        period_from=period_from, period_to=period_to
    )
    index = {
        day: (revenue if measure is TimeseriesMeasure.REVENUE else margin)
        for day, revenue, margin in rows
    }
    label = SERIES_LABELS[measure]

    points: list[TimeseriesPoint] = []
    day = period_from
    while day <= period_to:
        points.append(TimeseriesPoint(day=day, value=to_amount(index.get(day, Decimal("0")))))
        day += timedelta(days=1)
    return Timeseries(
        measure=measure,
        measure_label=label,
        period_from=period_from,
        period_to=period_to,
        points=points,
    )


#: Lignes de « Ce qui s'est passé » sur la fiche d'un article.
HISTORY_SIZE = 30


def product_history(
    session: Session, ctx: TenantContext, product_id: UUID, *, limit: int = HISTORY_SIZE
) -> ProductHistory:
    """Historique d'un article en phrases (écran 08, ADR 0071).

    Composé ici parce que Restitution peut lire toutes les façades : Inventory donne les
    mouvements, Sales le client derrière une vente ou un retour, Suppliers le nom du
    fournisseur d'une livraison. Un article d'une autre entreprise donne 404.
    """
    products_service.get_product(session, ctx, product_id)
    movements, _ = inventory_service.list_movements(
        session, ctx, page=1, page_size=limit, product_id=product_id
    )
    customers = sales_service.customer_names_of_lines(
        session,
        ctx,
        sale_item_ids=[m.ref_id for m in movements if m.ref_type == "sale_item" and m.ref_id],
        return_item_ids=[
            m.ref_id for m in movements if m.ref_type == "sale_return_item" and m.ref_id
        ],
    )
    suppliers = suppliers_service.names_by_ids(
        session, ctx, [m.supplier_id for m in movements if m.supplier_id is not None]
    )

    def counterparty(movement: Any) -> str | None:
        if movement.supplier_id is not None:
            return suppliers.get(movement.supplier_id)
        if movement.ref_id is not None:
            return customers.get(movement.ref_id)
        return None

    zone = ZoneInfo(companies_service.get_timezone(session, ctx))
    now = clock.now_in(zone.key)
    month_start = datetime.combine(now.date().replace(day=1), time.min, tzinfo=zone)
    return ProductHistory(
        product_id=product_id,
        month_sold_qty=to_quantity(
            inventory_service.net_sold(session, ctx, product_id, since=month_start, until=now)
        ),
        month_days=now.day,
        items=[
            ProductHistoryItem(
                movement_id=movement.id,
                occurred_at=movement.occurred_at,
                type=movement.type,
                reason_code=movement.reason_code,
                qty_delta=movement.qty_delta,
                counterparty=counterparty(movement),
                is_reversal=movement.reversal_of_movement_id is not None,
                previous_unit_cost=movement.previous_unit_cost,
                new_unit_cost=(movement.unit_cost if movement.type == "cost_revaluation" else None),
            )
            for movement in movements
        ],
    )


# ------------------------------------------- clients et fournisseurs (écrans 13 à 16)
#
# Composés ici parce que Restitution peut lire toutes les façades (ADR 0030) : Customers
# et Suppliers donnent les personnes, Finance ce qu'elles doivent et ce qu'elles ont
# payé, Sales les visites et les achats, Inventory et Products les articles livrés. La
# liste se classe en mémoire : une boutique compte quelques centaines de personnes
# (ADR 0072). Sans le droit `debts:read`, aucun montant dû ne sort.

MONEY_PERMISSION = "debts:read"
_EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))


def _month_start(session: Session, ctx: TenantContext) -> datetime:
    zone = ZoneInfo(companies_service.get_timezone(session, ctx))
    now = clock.now_in(zone.key)
    return datetime.combine(now.date().replace(day=1), time.min, tzinfo=zone)


def _today(session: Session, ctx: TenantContext) -> date:
    return clock.today_in(companies_service.get_timezone(session, ctx))


def overdue_days(due: date | None, today: date) -> int | None:
    """Jours de retard sur une date promise (ADR 0140) : `None` le jour même ou avant."""
    if due is None or due >= today:
        return None
    return (today - due).days


def _page(rows: Sequence[Any], page: int, page_size: int) -> list[Any]:
    return list(rows[(page - 1) * page_size : page * page_size])


def list_people(
    session: Session,
    ctx: TenantContext,
    *,
    kind: str,
    owing: bool = False,
    search: str | None = None,
    page: int = 1,
    page_size: int = PEOPLE_PAGE_SIZE,
) -> PeoplePage:
    """Liste de l'écran 13 : qui doit d'abord (le plus gros montant), puis la dernière
    visite ou livraison la plus récente, puis le nom ; jamais venu à la fin."""
    money = ctx.has_permission(MONEY_PERMISSION)
    customers, customer_count = customers_service.directory(
        session, ctx, search=search if kind == "customer" else None
    )
    suppliers, supplier_count = suppliers_service.directory(
        session, ctx, search=search if kind == "supplier" else None
    )
    people: Sequence[Any] = customers if kind == "customer" else suppliers
    debts = finance_service.debt_summaries(session, ctx, kind)
    last_seen: dict[UUID, datetime] = (
        sales_service.last_sale_at_by_customer(session, ctx)
        if kind == "customer"
        else {party_id: summary.last_at for party_id, summary in debts.items()}
    )
    zero = Decimal("0")
    today = _today(session, ctx)

    def owed(person_id: UUID) -> Decimal:
        summary = debts.get(person_id)
        return summary.owed if summary else zero

    def late(person_id: UUID) -> int | None:
        summary = debts.get(person_id)
        if not money or summary is None or summary.owed <= 0:
            return None
        return overdue_days(summary.nearest_due, today)

    rows = [person for person in people if not owing or owed(person.id) > 0]
    # Une recherche garde l'ordre de pertinence du Référentiel (ADR 0050) : le nom tapé en
    # entier vient en tête, avant un homonyme plus en retard (ADR 0151). Sans recherche :
    # le plus en retard d'abord (ADR 0140), puis qui doit le plus ; jamais sans le droit.
    relevance = {person.id: index for index, person in enumerate(people)} if search else {}
    rows.sort(
        key=lambda person: (
            relevance.get(person.id, 0),
            -(late(person.id) or 0),
            -(owed(person.id) if money else zero),
            last_seen.get(person.id) is None,
            -(last_seen.get(person.id, _EPOCH) - _EPOCH).total_seconds(),
            person.name.casefold(),
        )
    )
    owing_people = [person for person in people if owed(person.id) > 0]

    def row(person: Any) -> PersonRow:
        summary = debts.get(person.id)
        return PersonRow(
            id=person.id,
            name=person.name,
            phone=person.phone,
            owed=to_amount(owed(person.id)) if money else None,
            owed_since=summary.oldest_open_at if money and summary else None,
            due_date=summary.nearest_due if money and summary else None,
            last_seen_at=last_seen.get(person.id),
            overdue_days=late(person.id),
            last_reminded_at=getattr(person, "last_reminded_at", None) if money else None,
            vat_liable=bool(getattr(person, "vat_liable", False)),
        )

    return PeoplePage(
        items=[row(person) for person in _page(rows, page, page_size)],
        page=page,
        page_size=page_size,
        total=len(rows),
        owing_count=len(owing_people) if money else None,
        owed_total=to_amount(sum((owed(p.id) for p in owing_people), zero)) if money else None,
        customer_count=customer_count,
        supplier_count=supplier_count,
    )


def customer_sheet(session: Session, ctx: TenantContext, customer_id: UUID) -> CustomerSheet:
    """Tuiles de la fiche client. Un client d'une autre entreprise donne 404."""
    customer = customers_service.get_customer(session, ctx, customer_id)
    money = ctx.has_permission(MONEY_PERMISSION)
    summary = finance_service.debt_summaries(session, ctx, "customer").get(customer_id)
    month_total, visits, last_visit = sales_service.customer_totals_since(
        session, ctx, customer_id, _month_start(session, ctx)
    )
    return CustomerSheet(
        id=customer.id,
        name=customer.name,
        phone=customer.phone,
        created_at=customer.created_at,
        owed=to_amount(summary.owed if summary else Decimal("0")) if money else None,
        owed_since=summary.oldest_open_at if money and summary else None,
        overdue_days=(
            overdue_days(summary.nearest_due, _today(session, ctx))
            if money and summary and summary.owed > 0
            else None
        ),
        month_total=to_amount(month_total),
        month_visits=visits,
        last_visit_at=last_visit,
        last_reminded_at=customer.last_reminded_at if money else None,
    )


def customer_open_invoices(
    session: Session, ctx: TenantContext, customer_id: UUID
) -> OpenInvoicePage:
    """Factures non soldées d'un client pour « Encaisser » (prompt 47, bloc S ; ADR 0140).

    Finance donne les dettes ouvertes, Sales le numéro et la date de leur vente. Ordre :
    les plus en retard d'abord, puis de la plus ancienne à la plus récente. Un client
    d'une autre entreprise donne 404.
    """
    customers_service.get_customer(session, ctx, customer_id)
    debts = finance_service.open_debts_of_party(session, ctx, customer_id=customer_id)
    heads = sales_service.invoice_heads(
        session, ctx, [debt.sale_id for debt in debts if debt.sale_id is not None]
    )
    today = _today(session, ctx)
    rows: list[OpenInvoiceRow] = []
    for debt in debts:
        head = heads.get(debt.sale_id) if debt.sale_id is not None else None
        rows.append(
            OpenInvoiceRow(
                debt_id=debt.id,
                sale_id=debt.sale_id,
                sale_no=head.sale_no if head else None,
                invoice_date=head.sold_at if head else debt.created_at,
                principal=to_amount(debt.principal),
                amount_paid=to_amount(debt.amount_paid),
                balance=to_amount(debt.balance),
                due_date=debt.due_date,
                overdue_days=overdue_days(debt.due_date, today),
            )
        )
    rows.sort(
        key=lambda row: (
            -(row.overdue_days or 0),
            row.invoice_date,
            str(row.debt_id),
        )
    )
    return OpenInvoicePage(
        items=rows,
        balance_total=to_amount(sum((debt.balance for debt in debts), Decimal("0"))),
    )


def delivery_names(
    session: Session, ctx: TenantContext, debt_ids: list[UUID]
) -> dict[UUID, tuple[list[str], int]]:
    """Pour chaque livraison : ses premiers articles nommés (le plus gros d'abord) et leur
    nombre. Une dette saisie à la main n'a aucun article."""
    lines = inventory_service.delivery_lines(session, ctx, debt_ids)
    summaries = _names(
        session, ctx, list({line.product_id for rows in lines.values() for line in rows})
    )
    return {
        debt_id: (
            [summaries[line.product_id].name for line in rows if line.product_id in summaries][
                :NAMED_ITEMS
            ],
            len(rows),
        )
        for debt_id, rows in lines.items()
    }


def supplier_open_deliveries(
    session: Session, ctx: TenantContext, supplier_id: UUID
) -> OpenDeliveryPage:
    """Livraisons non soldées d'un fournisseur pour « Payer » (prompt 47, bloc E ;
    ADR 0144) : mêmes règles que les factures d'un client (ADR 0140). Les plus en retard
    d'abord, puis de la plus ancienne à la plus récente ; 404 pour un autre tenant."""
    suppliers_service.get_supplier(session, ctx, supplier_id)
    debts = finance_service.open_debts_of_party(session, ctx, supplier_id=supplier_id)
    names = delivery_names(session, ctx, [debt.id for debt in debts])
    today = _today(session, ctx)
    rows = [
        OpenDeliveryRow(
            debt_id=debt.id,
            delivered_at=debt.created_at,
            product_names=names.get(debt.id, ([], 0))[0],
            line_count=names.get(debt.id, ([], 0))[1],
            principal=to_amount(debt.principal),
            amount_paid=to_amount(debt.amount_paid),
            balance=to_amount(debt.balance),
            due_date=debt.due_date,
            overdue_days=overdue_days(debt.due_date, today),
        )
        for debt in debts
    ]
    rows.sort(key=lambda row: (-(row.overdue_days or 0), row.delivered_at, str(row.debt_id)))
    return OpenDeliveryPage(
        items=rows,
        balance_total=to_amount(sum((debt.balance for debt in debts), Decimal("0"))),
    )


def _names(session: Session, ctx: TenantContext, product_ids: Sequence[UUID]) -> dict[UUID, Any]:
    return products_service.get_summaries(session, ctx, list(set(product_ids)))


def customer_sales(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    page: int = 1,
    page_size: int = PEOPLE_PAGE_SIZE,
) -> CustomerSalePage:
    """« Ses achats » : les ventes du client, la plus récente d'abord, sans brouillon."""
    customers_service.get_customer(session, ctx, customer_id)
    sales, total, returned = sales_service.list_sales(
        session,
        ctx,
        page=page,
        page_size=page_size,
        customer_id=customer_id,
        include_drafts=False,
    )
    sale_ids = [sale.id for sale in sales]
    products = sales_service.product_ids_by_sale(session, ctx, sale_ids)
    summaries = _names(session, ctx, [pid for ids in products.values() for pid in ids])
    statuses = finance_service.debt_statuses_for_sales(session, ctx, sale_ids)

    def names(sale_id: UUID) -> list[str]:
        ids = products.get(sale_id, [])
        return [summaries[pid].name for pid in ids if pid in summaries][:NAMED_ITEMS]

    return CustomerSalePage(
        items=[
            CustomerSaleRow(
                sale_id=sale.id,
                sale_no=sale.sale_no,
                sold_at=sale.sold_at,
                status=sale.status,
                total=to_amount(sale.total),
                balance=to_amount(sale.total - sale.paid_total),
                debt_status=statuses.get(sale.id),
                has_returns=sale.id in returned,
                returned_total=to_amount(returned.get(sale.id, Decimal("0"))),
                item_names=names(sale.id),
                item_count=len(products.get(sale.id, [])),
            )
            for sale in sales
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


def _payment_rows(
    rows: Sequence[finance_service.PersonPayment], sale_numbers: dict[UUID, str]
) -> list[PersonPaymentRow]:
    result = []
    for row in rows:
        sale_id = row.payment.sale_id or row.debt_sale_id
        result.append(
            PersonPaymentRow(
                payment_id=row.payment.id,
                paid_at=row.payment.paid_at,
                amount=to_amount(row.payment.amount),
                method=row.payment.method,
                on_debt=row.debt_id is not None,
                sale_id=sale_id,
                sale_no=sale_numbers.get(sale_id) if sale_id else None,
                debt_id=row.debt_id,
                debt_created_at=row.debt_created_at,
            )
        )
    return result


def customer_payments(
    session: Session,
    ctx: TenantContext,
    customer_id: UUID,
    *,
    page: int = 1,
    page_size: int = PEOPLE_PAGE_SIZE,
) -> PersonPaymentPage:
    """« Ses paiements » : payé à la vente ou sur une dette, le plus récent d'abord."""
    customers_service.get_customer(session, ctx, customer_id)
    rows, total = finance_service.person_payments_page(
        session,
        ctx,
        customer_id=customer_id,
        sale_ids=sales_service.sale_ids_of_customer(session, ctx, customer_id),
        page=page,
        page_size=page_size,
    )
    sale_ids = {sale_id for row in rows if (sale_id := row.payment.sale_id or row.debt_sale_id)}
    numbers = sales_service.sale_numbers(session, ctx, list(sale_ids))
    return PersonPaymentPage(
        items=_payment_rows(rows, numbers), page=page, page_size=page_size, total=total
    )


def supplier_sheet(session: Session, ctx: TenantContext, supplier_id: UUID) -> SupplierSheet:
    """Tuiles de la fiche fournisseur. Un fournisseur d'une autre entreprise donne 404."""
    supplier = suppliers_service.get_supplier(session, ctx, supplier_id)
    money = ctx.has_permission(MONEY_PERMISSION)
    summary = finance_service.debt_summaries(session, ctx, "supplier").get(supplier_id)
    month_total, deliveries = finance_service.supplier_totals_since(
        session, ctx, supplier_id, _month_start(session, ctx)
    )
    lines = inventory_service.delivery_lines(
        session, ctx, finance_service.supplier_debt_ids(session, ctx, supplier_id)
    )
    # Ce qu'il livre : les articles des livraisons, les plus livrés (en valeur) d'abord ; en
    # quantité pour qui ne voit pas les coûts, sans quoi l'ordre trahirait le coût (ADR 0137).
    by_value = costs.can_see_costs(ctx)
    value: dict[UUID, Decimal] = {}
    for delivery in lines.values():
        for line in delivery:
            value[line.product_id] = value.get(line.product_id, Decimal("0")) + (
                line.qty * line.unit_cost if by_value else line.qty
            )
    ranked = sorted(value, key=lambda pid: (-value[pid], str(pid)))
    summaries = _names(session, ctx, ranked)
    named = [summaries[pid].name for pid in ranked if pid in summaries]
    return SupplierSheet(
        id=supplier.id,
        name=supplier.name,
        phone=supplier.phone,
        address=supplier.address,
        created_at=supplier.created_at,
        owed=to_amount(summary.owed if summary else Decimal("0")) if money else None,
        due_date=summary.nearest_due if money and summary else None,
        overdue_days=(
            overdue_days(summary.nearest_due, _today(session, ctx))
            if money and summary and summary.owed > 0
            else None
        ),
        month_total=to_amount(month_total) if money else None,
        month_deliveries=deliveries,
        product_names=named[:SUPPLIER_NAMED_PRODUCTS],
        product_count=len(named),
    )


def supplier_deliveries(
    session: Session,
    ctx: TenantContext,
    supplier_id: UUID,
    *,
    page: int = 1,
    page_size: int = PEOPLE_PAGE_SIZE,
) -> SupplierDeliveryPage:
    """« Ses livraisons » : chaque dette du fournisseur, la plus récente d'abord."""
    suppliers_service.get_supplier(session, ctx, supplier_id)
    debts, total = finance_service.supplier_debts_page(
        session, ctx, supplier_id, page=page, page_size=page_size
    )
    lines = inventory_service.delivery_lines(session, ctx, [debt.id for debt in debts])
    summaries = _names(session, ctx, [line.product_id for rows in lines.values() for line in rows])

    def line_rows(debt_id: UUID) -> list[DeliveryLineRow]:
        return [
            DeliveryLineRow(
                product_id=line.product_id,
                name=summaries[line.product_id].name,
                qty=to_quantity(line.qty),
                unit=summaries[line.product_id].unit,
            )
            for line in lines.get(debt_id, [])
            if line.product_id in summaries
        ][:NAMED_ITEMS]

    return SupplierDeliveryPage(
        items=[
            SupplierDeliveryRow(
                debt_id=debt.id,
                delivery_no=debt.delivery_no,
                created_at=debt.created_at,
                total=to_amount(debt.principal),
                balance=to_amount(debt.balance),
                status=debt.status,
                due_date=debt.due_date,
                lines=line_rows(debt.id),
                line_count=len(lines.get(debt.id, [])),
            )
            for debt in debts
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


def supplier_payments(
    session: Session,
    ctx: TenantContext,
    supplier_id: UUID,
    *,
    page: int = 1,
    page_size: int = PEOPLE_PAGE_SIZE,
) -> PersonPaymentPage:
    """« Vos paiements » : ce que vous lui avez versé, le plus récent d'abord."""
    suppliers_service.get_supplier(session, ctx, supplier_id)
    rows, total = finance_service.person_payments_page(
        session, ctx, supplier_id=supplier_id, page=page, page_size=page_size
    )
    return PersonPaymentPage(
        items=_payment_rows(rows, {}), page=page, page_size=page_size, total=total
    )


# ------------------------------------------------------------- l'argent (écrans 17 à 21)
#
# Lectures composées, en lecture seule : Finance donne la caisse et ce qui est dû, Expenses
# les dépenses, Sales les numéros et les clients des ventes (ADR 0073). Encaisser, payer,
# dépenser et annuler passent par les routes d'écriture existantes.

#: Lignes servies au plus pour un jour de caisse : une boutique en fait quelques dizaines.
#: Lignes d'« Entrées et sorties » par page (ADR 0151).
CASH_JOURNAL_PAGE = 50
#: Clients montrés dans « Les clients vous doivent ».
TOP_DEBTORS = 3
#: Dernières dépenses de l'écran 20.
RECENT_EXPENSES = 5
#: Au-delà de cette plage choisie, le graphique se découpe par semaine plutôt que par jour.
DAILY_GRAIN_MAX_DAYS = 31

#: Moments de la journée, à l'heure de la boutique : [début, fin[ en heures.
_MOMENTS = (("morning", 0, 12), ("noon", 12, 14), ("afternoon", 14, 18), ("evening", 18, 24))


#: Ordre des moyens de paiement à l'écran : ceux de la caisse d'abord (lot 1).
_METHODS = ("cash", "wave", "orange_money", "mobile_money", "bank_transfer", "card", "cheque")


def _method_rank(method: str) -> int:
    return _METHODS.index(method) if method in _METHODS else len(_METHODS)


def _money_period(
    today: date, period: MoneyPeriod | None, period_from: date | None, period_to: date | None
) -> tuple[date, date]:
    if period is None:
        if period_from is None or period_to is None:
            raise ValidationFailedError(
                "Choisissez une période, ou une date de début et une date de fin.",
                details={"period": None},
            )
        _check_period(period_from, period_to)
        return period_from, period_to
    if period is MoneyPeriod.TODAY:
        return today, today
    if period is MoneyPeriod.WEEK:
        return today - timedelta(days=6), today
    return today.replace(day=1), today


def _month_end(day: date) -> date:
    following = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return following - timedelta(days=1)


def _bucket_frames(
    period: MoneyPeriod | None, period_from: date, period_to: date
) -> tuple[str, list[tuple[str, date, date]]]:
    """Les cases du graphique (ADR 0073) : moments, jours ou semaines.

    « Ce mois » garde ses quatre semaines jusqu'à la fin du mois, même vides : le
    graphique ne change pas de forme d'un jour à l'autre.
    """
    if period is MoneyPeriod.TODAY or (period is None and period_from == period_to):
        return "moment", [(key, period_from, period_from) for key, _, _ in _MOMENTS]
    if period is MoneyPeriod.MONTH:
        first, last = period_from, _month_end(period_from)
        weeks = [(1, 7), (8, 14), (15, 21), (22, last.day)]
        return "week", [
            (f"week-{n}", first.replace(day=a), first.replace(day=b))
            for n, (a, b) in enumerate(weeks, start=1)
        ]
    days = (period_to - period_from).days + 1
    if period is MoneyPeriod.WEEK or days <= DAILY_GRAIN_MAX_DAYS:
        return "day", [
            ((d := period_from + timedelta(days=i)).isoformat(), d, d) for i in range(days)
        ]
    frames = []
    start, n = period_from, 1
    while start <= period_to:
        end = min(start + timedelta(days=6), period_to)
        frames.append((f"week-{n}", start, end))
        start, n = end + timedelta(days=1), n + 1
    return "week", frames


def _owed_summary(session: Session, ctx: TenantContext, kind: str) -> OwedSummary:
    debts = finance_service.debt_summaries(session, ctx, kind)
    owing = {pid: s for pid, s in debts.items() if s.owed > 0}
    names = (
        customers_service.names_by_ids(session, ctx, list(owing))
        if kind == "customer"
        else suppliers_service.names_by_ids(session, ctx, list(owing))
    )
    if kind == "customer":
        order = sorted(owing, key=lambda pid: (-owing[pid].owed, names.get(pid, "")))
        chosen = order[:TOP_DEBTORS]
    else:
        chosen = sorted(
            owing,
            key=lambda pid: (
                owing[pid].nearest_due is None,
                owing[pid].nearest_due or date.max,
                -owing[pid].owed,
            ),
        )
    return OwedSummary(
        total=to_amount(sum((s.owed for s in owing.values()), Decimal("0"))),
        count=len(owing),
        rows=[
            OwedRow(
                id=pid,
                name=names.get(pid, ""),
                owed=to_amount(owing[pid].owed),
                owed_since=owing[pid].oldest_open_at,
                due_date=owing[pid].nearest_due,
            )
            for pid in chosen
        ],
    )


def money_overview(
    session: Session,
    ctx: TenantContext,
    *,
    period: MoneyPeriod | None,
    period_from: date | None = None,
    period_to: date | None = None,
) -> MoneyOverview:
    """Écran 17 : gagné ou perdu, la caisse et son graphique, ce qui est dû.

    Vendu et prix d'achat : les jours passés viennent des faits, le jour en cours est
    lu en direct sur les ventes, comme l'accueil (ADR 0061) ; sans cela, la vente de
    l'instant n'apparaîtrait qu'au passage du worker.
    """
    timezone = companies_service.get_timezone(session, ctx)
    today = clock.today_in(timezone)
    first, last = _money_period(today, period, period_from, period_to)
    grain, frames = _bucket_frames(period, first, last)
    start, end = _bounds(first, last, timezone)

    zero = Decimal("0")
    sold, cogs, unknown = zero, zero, zero
    past_end = min(last, today - timedelta(days=1))
    if first <= past_end:
        facts = DailySalesFactRepository(session, ctx).period_totals(
            period_from=first, period_to=past_end
        )
        sold, cogs = facts["net_revenue"], facts["cogs_net"]
        unknown = facts["unknown_cost_revenue"]
    if first <= today <= last:
        day_start, day_end = _bounds(today, today, timezone)
        live = sales_service.revenue_totals(session, ctx, period_from=day_start, period_to=day_end)
        sold, cogs = sold + live["net_revenue"], cogs + live["cogs_net"]
        unknown += live["unknown_cost_revenue"]
    by_kind = expenses_service.totals_by_kind(session, ctx, period_from=first, period_to=last)
    expenses = by_kind["fixed"] + by_kind["variable"]
    cash = finance_service.cash_summary(session, ctx, period_from=start, period_to=end)

    totals: dict[str, dict[str, Decimal]] = {key: {} for key, _, _ in frames}
    for hour, direction, total in finance_service.hourly_cash(
        session, ctx, period_from=start, period_to=end, timezone=timezone
    ):
        if grain == "moment":
            key = next(k for k, a, b in _MOMENTS if a <= hour.hour < b)
        else:
            key = next(k for k, a, b in frames if a <= hour.date() <= b)
        bucket = totals[key]
        bucket[direction] = bucket.get(direction, Decimal("0")) + total

    biggest = expenses_service.largest(session, ctx, period_from=first, period_to=last)
    money = ctx.has_permission(MONEY_PERMISSION)
    return MoneyOverview(
        period=period,
        period_from=first,
        period_to=last,
        sold=to_amount(sold),
        cogs=to_amount(cogs),
        expenses=to_amount(expenses),
        # Gagné : les lignes à coût inconnu en sont sorties (ADR 0138).
        result=to_amount(sold - unknown - cogs - expenses),
        unknown_cost_sold=to_amount(unknown),
        unknown_cost_products=sales_service.unknown_cost_products(
            session, ctx, period_from=start, period_to=end
        ),
        cash_in=to_amount(cash["inflow"]),
        cash_out=to_amount(cash["outflow"]),
        net_cash=to_amount(cash["inflow"] - cash["outflow"]),
        grain=grain,
        buckets=[
            MoneyBucket(
                key=key,
                start=a,
                end=b,
                cash_in=to_amount(totals[key].get("inflow", Decimal("0"))),
                cash_out=to_amount(totals[key].get("outflow", Decimal("0"))),
            )
            for key, a, b in frames
        ],
        biggest_expense=(
            BiggestExpense(
                expense_id=biggest.expense_id,
                expense_no=biggest.expense_no,
                category_name=biggest.category_name,
                label=biggest.label,
                amount=to_amount(biggest.amount),
                spent_at=biggest.spent_at,
            )
            if biggest
            else None
        ),
        receivables=_owed_summary(session, ctx, "customer") if money else None,
        payables=_owed_summary(session, ctx, "supplier") if money else None,
    )


def _line_kind(line: finance_service.CashLine) -> CashLineKind:
    source = line.source
    inflow = source.direction == "inflow"
    if source.sale_return_id is not None:
        return CashLineKind.REFUND
    if source.expense_id is not None:
        return CashLineKind.EXPENSE
    if source.sale_id is not None:
        return CashLineKind.SALE
    if line.debt_party == "customer" and inflow:
        return CashLineKind.DEBT_IN
    if line.debt_party == "supplier" and not inflow:
        return CashLineKind.DEBT_OUT
    return CashLineKind.OTHER_IN if inflow else CashLineKind.OTHER_OUT


#: Une période d'« Entrées et sorties » : un mois de 31 jours au plus (ADR 0151).
CASH_PERIOD_MAX_DAYS = 31


class CashPeriodTooLongError(ValidationFailedError):
    code = "period_too_long"
    default_message = f"La période ne peut pas dépasser {CASH_PERIOD_MAX_DAYS} jours."


def cash_journal(
    session: Session,
    ctx: TenantContext,
    *,
    day: date | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    page: int = 1,
    page_size: int = CASH_JOURNAL_PAGE,
) -> CashJournal:
    """Écran 21 : les entrées et sorties d'un jour ou d'une période (ADR 0151).

    Un seul calcul : un jour est une période d'un jour (l'ancien `day`). Totaux, net par
    moyen et totaux par jour suivent la règle de la caisse (`cash_summary` : ni
    compensation, ni paiement annulé, ni annulation) ; les lignes, annulées et
    annulations comprises, viennent par pages, la plus récente d'abord.
    """
    timezone = companies_service.get_timezone(session, ctx)
    single = day or clock.today_in(timezone)
    first: date = period_from or period_to or single
    last: date = period_to or period_from or single
    if first > last:
        raise PeriodInvertedError(details={"from": first.isoformat(), "to": last.isoformat()})
    if (last - first).days + 1 > CASH_PERIOD_MAX_DAYS:
        raise CashPeriodTooLongError(details={"max_days": CASH_PERIOD_MAX_DAYS})
    start, end = _bounds(first, last, timezone)
    total_lines = finance_service.cash_journal_count(session, ctx, period_from=start, period_to=end)
    lines = finance_service.cash_journal(
        session,
        ctx,
        period_from=start,
        period_to=end,
        limit=page_size,
        offset=(page - 1) * page_size,
    )

    cash = finance_service.cash_summary(session, ctx, period_from=start, period_to=end)
    by_method = finance_service.cash_by_method(session, ctx, period_from=start, period_to=end)
    per_day: dict[date, list[Decimal]] = {}
    for moved, direction, amount in finance_service.daily_cash(
        session, ctx, period_from=start, period_to=end, timezone=timezone
    ):
        pair = per_day.setdefault(moved, [Decimal("0"), Decimal("0")])
        pair[0 if direction == "inflow" else 1] += amount
    return CashJournal(
        day=first,
        period_from=first,
        period_to=last,
        cash_in=to_amount(cash["inflow"]),
        cash_out=to_amount(cash["outflow"]),
        net_cash=to_amount(cash["inflow"] - cash["outflow"]),
        by_method=[
            CashMethodTotal(method=method, net=to_amount(net))
            for method, net in sorted(by_method.items(), key=lambda item: _method_rank(item[0]))
        ],
        days=[
            CashDayTotal(
                day=moved,
                cash_in=to_amount(pair[0]),
                cash_out=to_amount(pair[1]),
                net_cash=to_amount(pair[0] - pair[1]),
            )
            for moved, pair in sorted(per_day.items(), reverse=True)
        ],
        lines=journal_lines(session, ctx, lines),
        page=page,
        page_size=page_size,
        total_lines=total_lines,
        truncated=page * page_size < total_lines,
    )


def journal_lines(
    session: Session, ctx: TenantContext, lines: Sequence[finance_service.CashLine]
) -> list[CashJournalLine]:
    """Les lignes de caisse décrites comme à l'écran 21 : l'écran et le PDF (ADR 0114)."""
    returns = sales_service.return_heads(
        session, ctx, [r for line in lines if (r := line.source.sale_return_id)]
    )
    sale_ids = [s for line in lines if (s := line.source.sale_id or line.debt_sale_id)] + [
        sale_id for _, sale_id in returns.values()
    ]
    sales = sales_service.sale_heads(session, ctx, sale_ids)
    expenses = expenses_service.heads(
        session, ctx, [e for line in lines if (e := line.source.expense_id)]
    )
    customer_ids = {head.customer_id for head in sales.values() if head.customer_id}
    customer_ids |= {
        line.party_id for line in lines if line.debt_party == "customer" and line.party_id
    }
    customers = customers_service.names_by_ids(session, ctx, list(customer_ids))
    suppliers = suppliers_service.names_by_ids(
        session,
        ctx,
        [line.party_id for line in lines if line.debt_party == "supplier" and line.party_id],
    )

    def describe(line: finance_service.CashLine) -> dict[str, Any]:
        source = line.source
        kind = _line_kind(line)
        fields: dict[str, Any] = {
            "kind": kind,
            "document_no": None,
            "sale_id": None,
            "party_name": None,
            "expense_label": None,
            "correction": False,
        }
        if kind is CashLineKind.REFUND and source.sale_return_id in returns:
            return_no, sale_id = returns[source.sale_return_id]
            head = sales.get(sale_id)
            fields.update(
                document_no=return_no,
                sale_id=sale_id,
                party_name=customers.get(head.customer_id) if head and head.customer_id else None,
            )
        elif kind is CashLineKind.EXPENSE and source.expense_id in expenses:
            expense = expenses[source.expense_id]
            fields.update(
                document_no=expense.expense_no,
                party_name=expense.category_name,
                expense_label=expense.label,
            )
        else:
            debt_sale = source.sale_id or line.debt_sale_id
            head = sales.get(debt_sale) if debt_sale else None
            if head:
                fields.update(document_no=head.sale_no, sale_id=debt_sale)
                # La contre-écriture d'une vente corrigée, et l'encaissement direct de la
                # vente qui la remplace (ADR 0119). L'encaissement d'origine, lui, était
                # ordinaire : il reste barré, sans marque.
                is_reversal = line.payment.reversal_of_payment_id is not None
                fields["correction"] = source.sale_id is not None and (
                    (is_reversal and head.corrected) or (not is_reversal and head.correcting)
                )
            if line.debt_party == "supplier" and line.party_id:
                fields["party_name"] = suppliers.get(line.party_id)
            elif line.debt_party == "customer" and line.party_id:
                fields["party_name"] = customers.get(line.party_id)
            elif head and head.customer_id:
                fields["party_name"] = customers.get(head.customer_id)
        return fields

    return [
        CashJournalLine(
            payment_id=line.payment.id,
            paid_at=line.payment.paid_at,
            method=line.payment.method,
            signed_amount=to_amount(
                line.payment.amount if line.payment.direction == "inflow" else -line.payment.amount
            ),
            cancelled=line.cancelled,
            is_reversal=line.payment.reversal_of_payment_id is not None,
            reversal_of=line.payment.reversal_of_payment_id,
            cancel_reason=line.payment.cancel_reason,
            **describe(line),
        )
        for line in lines
    ]


def expenses_summary(
    session: Session,
    ctx: TenantContext,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
) -> ExpensesSummary:
    """Écran 20, à droite : ce mois-ci par type (par défaut), et les dernières dépenses."""
    today = clock.today_in(companies_service.get_timezone(session, ctx))
    first = period_from or today.replace(day=1)
    last = period_to or today
    _check_period(first, last)
    by_category = expenses_service.totals_by_category(
        session, ctx, period_from=first, period_to=last
    )
    recent = expenses_service.recent(session, ctx, limit=RECENT_EXPENSES)
    methods = finance_service.methods_of_expenses(session, ctx, [e.expense_id for e in recent])
    return ExpensesSummary(
        period_from=first,
        period_to=last,
        total=to_amount(sum((total for _, _, total in by_category), Decimal("0"))),
        by_category=[
            ExpenseCategoryTotal(category_id=cid, name=name, total=to_amount(total))
            for cid, name, total in by_category
        ],
        recent=[
            RecentExpense(
                expense_id=e.expense_id,
                expense_no=e.expense_no,
                category_name=e.category_name,
                label=e.label,
                note=e.note,
                amount=to_amount(e.amount),
                spent_at=e.spent_at,
                method=methods.get(e.expense_id),
            )
            for e in recent
        ],
    )


# ------------------------------------------------------------ conseils (écran 22c)

#: « La semaine prochaine » : les 7 jours qui suivent le dernier calcul.
NEXT_WEEK_DAYS = 7
#: Tuiles montrées au plus : les articles qui devraient le plus se vendre.
NEXT_WEEK_LIMIT = 24


def next_week(session: Session, ctx: TenantContext) -> NextWeekForecast:
    """Écran 22c : ce que chaque article devrait vendre la semaine prochaine, et si le
    stock suffit. Lu sur les prévisions déjà calculées (aucun calcul ici)."""
    summary = intelligence_serving.summary(session, ctx)
    potential = intelligence_serving.future_potential(session, ctx, horizon_days=NEXT_WEEK_DAYS)
    if potential is None:
        return NextWeekForecast(
            enabled=summary.enabled,
            as_of=None,
            computed_at=None,
            model_name=None,
            model_version=None,
            items=[],
            insufficient_count=summary.insufficient_data_products,
        )
    ranked = sorted(potential.rows, key=lambda row: -Decimal(row.value))[:NEXT_WEEK_LIMIT]
    lines, _ = inventory_service.get_stock(
        session,
        ctx,
        page=1,
        page_size=NEXT_WEEK_LIMIT,
        product_ids=[row.product_id for row in ranked],
    )
    stock = {line.product_id: line for line in lines}

    def rounded(value: str | None) -> Decimal | None:
        return None if value is None else Decimal(value).quantize(Decimal("1"))

    items = []
    for row in ranked:
        line = stock.get(row.product_id)
        if line is None:
            continue
        expected = rounded(row.value) or Decimal("0")
        if expected <= 0:
            # « Vous devriez vendre environ 0 sac » ne dit rien : la tuile n'apparaît pas.
            continue
        items.append(
            NextWeekRow(
                product_id=row.product_id,
                product_name=line.name,
                unit=line.unit,
                expected=to_quantity(expected),
                lower=to_quantity(low) if (low := rounded(row.lower)) is not None else None,
                upper=to_quantity(up) if (up := rounded(row.upper)) is not None else None,
                on_hand=to_quantity(line.qty_on_hand),
                low=line.qty_on_hand < expected,
            )
        )
    first = potential.rows[0]
    return NextWeekForecast(
        enabled=True,
        as_of=potential.as_of,
        computed_at=potential.computed_at,
        model_name=first.model_name,
        model_version=first.model_version,
        items=items,
        insufficient_count=summary.insufficient_data_products,
    )


def history(
    session: Session,
    ctx: TenantContext,
    *,
    page: int,
    page_size: int,
    actor_user_id: UUID | None = None,
    period_from: datetime | None = None,
    period_to: datetime | None = None,
) -> HistoryPage:
    """Historique des réglages (écran 24d, ADR 0075) : le journal en phrases.

    Le geste courant (ventes confirmées, connexions…) est écarté par la façade Audit ;
    les noms sont lus par lots aux façades qui les possèdent.
    """
    logs, total = audit_service.list_logs(
        session,
        ctx,
        page=page,
        page_size=page_size,
        actor_user_id=actor_user_id,
        period_from=period_from,
        period_to=period_to,
        notable_only=True,
    )
    phrases = history_sentences.sentences(session, ctx, logs)
    return HistoryPage(
        items=[
            HistoryLine(
                id=log.id,
                occurred_at=log.occurred_at,
                actor_user_id=log.actor_user_id,
                actor_name=log.actor_name,
                initials=history_sentences.initials(log.actor_name),
                sentence=phrase,
            )
            for log, phrase in zip(logs, phrases, strict=True)
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


# ------------------------------------------------------------ exports PDF (ADR 0114)


class DocumentTooLongError(Exception):
    """Plus de lignes qu'un document de la file ne peut en porter : refus clair, rangé
    dans l'export en échec (ADR 0114). `what` nomme les lignes (« ventes »)."""

    def __init__(self, what: str, limit: int) -> None:
        self.message = (
            f"Plus de {figure(Decimal(limit))} {what} sur la période : "
            "choisissez une période plus courte."
        )
        super().__init__(self.message)


def pdf_report(
    session: Session,
    ctx: TenantContext,
    kind: str,
    *,
    period_from: date | None = None,
    period_to: date | None = None,
    cost_view: str | None = None,
    place: str | None = None,
    stock_filters: dict[str, Any] | None = None,
    purchase_filters: dict[str, Any] | None = None,
) -> tuple[str, bytes]:
    """Façade des exports PDF pour Import/Export (file d'exports) : (nom, octets).

    Lève `DocumentTooLongError` au-delà du plafond d'un document."""
    from app.modules.analytics import purchases, reports

    report = reports.pdf_report(
        session,
        ctx,
        reports.report_kind(kind),
        period_from=period_from,
        period_to=period_to,
        cost_view=cost_view,
        place=reports.stock_place(place),
        filters=reports.StockFilters.from_params(stock_filters or {}),
        purchase_filters=purchases.PurchaseFilters.from_params(purchase_filters or {}),
    )
    return report.filename, report.content


def check_stock_place(session: Session, ctx: TenantContext, place: str | None) -> str | None:
    """Le lieu d'un état du stock, vérifié (ADR 0149) : sans dépôt, l'état d'avant."""
    from app.modules.analytics import reports

    return reports.check_stock_place(session, ctx, reports.stock_place(place))


def check_stock_filters(
    session: Session, ctx: TenantContext, chosen: dict[str, Any]
) -> tuple[dict[str, object], str]:
    """Les choix d'un état du stock pour la file (ADR 0160) : vérifiés, et ce que le
    document montrera des coûts. 403 pour des valeurs réservées, 404 pour une catégorie
    inconnue ou d'une autre boutique."""
    from app.modules.analytics import reports

    filters = reports.StockFilters.from_params(chosen)
    shown = reports.stock_cost_view(ctx, filters)
    reports.check_categories(session, ctx, filters)
    return filters.params(), shown


def check_purchase_filters(
    session: Session, ctx: TenantContext, chosen: dict[str, Any]
) -> tuple[dict[str, object], str]:
    """Les choix d'un export des achats pour la file (ADR 0161) : vérifiés (404 pour un
    fournisseur inconnu, 409 sans dépôt), et ce que le document montrera des prix."""
    from app.modules.analytics import purchases

    filters = purchases.PurchaseFilters.from_params(chosen)
    purchases.check_filters(session, ctx, filters)
    return filters.params(), purchases.cost_view(ctx)


def can_export_pdf(ctx: TenantContext, kind: str) -> bool:
    """Droit de lecture de l'écran et droit d'export du document (ADR 0114)."""
    from app.modules.analytics import reports

    return reports.can_export(ctx, reports.report_kind(kind))
