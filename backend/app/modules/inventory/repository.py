"""Requêtes du module Inventory — filtrées par tenant, sans règle métier.

Rien ici n'écrit `product_stock` : la projection est en lecture seule pour le code
applicatif, c'est le trigger `t20_inv_apply` qui la maintient (§ 5.6).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, not_, select, text
from sqlalchemy.orm import Session, aliased

from app.core.repository import MAX_PAGE_SIZE, TenantRepository
from app.core.tenancy import TenantContext
from app.modules.inventory.models import (
    InventoryMovement,
    ProductLocationStock,
    ProductStock,
    StockLocation,
    StockTransfer,
    StockTransferLine,
)

#: Les deux moitiés d'un transfert : leur somme est nulle, le total n'en dépend pas.
TRANSFER_TYPES: tuple[str, ...] = ("transfer_out", "transfer_in")


def _check_page(page: int, page_size: int) -> None:
    """Pagination obligatoire sur toutes les listes (`CLAUDE.md` § 5)."""
    if page < 1:
        raise ValueError("page doit être >= 1")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError(f"page_size doit être entre 1 et {MAX_PAGE_SIZE}")


class InventoryMovementRepository(TenantRepository[InventoryMovement]):
    """Le journal, en lecture. Aucune méthode de modification : il est append-only."""

    model = InventoryMovement

    def recently_corrected(self, *, limit: int) -> list[UUID]:
        """Articles corrigés à la main (« Corriger le stock » : `adjustment`, `loss`), le
        plus récent d'abord, chacun une fois (prompt 51, bloc C)."""
        latest = func.max(InventoryMovement.occurred_at)
        stmt = (
            select(InventoryMovement.product_id)
            .where(
                InventoryMovement.company_id == self.ctx.company_id,
                InventoryMovement.type.in_(("adjustment", "loss")),
            )
            .group_by(InventoryMovement.product_id)
            .order_by(latest.desc(), InventoryMovement.product_id)
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def _filters(
        self,
        *,
        product_id: UUID | None = None,
        movement_type: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if product_id is not None:
            filters.append(InventoryMovement.product_id == product_id)
        if movement_type is not None:
            filters.append(InventoryMovement.type == movement_type)
        if date_from is not None:
            filters.append(InventoryMovement.occurred_at >= date_from)
        if date_to is not None:
            filters.append(InventoryMovement.occurred_at <= date_to)
        return filters

    def page_filtered(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        product_id: UUID | None = None,
        movement_type: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> Sequence[InventoryMovement]:
        """Journal du plus récent au plus ancien, `id` pour départager."""
        _check_page(page, page_size)
        stmt = (
            self._select()
            .where(
                *self._filters(
                    product_id=product_id,
                    movement_type=movement_type,
                    date_from=date_from,
                    date_to=date_to,
                )
            )
            .order_by(InventoryMovement.occurred_at.desc(), InventoryMovement.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        return self.session.execute(stmt).scalars().all()

    def count_filtered(
        self,
        *,
        product_id: UUID | None = None,
        movement_type: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(InventoryMovement)
            .where(
                InventoryMovement.company_id == self.ctx.company_id,
                *self._filters(
                    product_id=product_id,
                    movement_type=movement_type,
                    date_from=date_from,
                    date_to=date_to,
                ),
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def net_sold(self, product_id: UUID, *, since: datetime, until: datetime) -> Decimal:
        """Quantité vendue nette sur la période : sorties de vente, retours clients et
        annulations (leurs inverses) compensés."""
        stmt = select(func.coalesce(func.sum(InventoryMovement.qty_delta), 0)).where(
            InventoryMovement.company_id == self.ctx.company_id,
            InventoryMovement.product_id == product_id,
            InventoryMovement.type.in_(("sale_out", "customer_return_in")),
            InventoryMovement.occurred_at >= since,
            InventoryMovement.occurred_at <= until,
        )
        return -Decimal(self.session.execute(stmt).scalar_one())

    def reversal_of(self, movement_id: UUID) -> InventoryMovement | None:
        """Le mouvement qui annule celui-ci, s'il existe déjà.

        `inv_reversal_uq` reste l'autorité sous concurrence ; cette lecture sert à
        rendre `already_reversed` plutôt qu'un message de stock trompeur : le
        trigger `t20_inv_apply` se déclenche **avant** la contrainte d'unicité et
        refuserait d'abord la sortie si le stock ne suffit plus.
        """
        stmt = self._select().where(InventoryMovement.reversal_of_movement_id == movement_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def last_entry_cost(self, product_id: UUID) -> Decimal | None:
        """Coût de la dernière entrée d'achat ou d'ouverture encore valable (ADR 0106), ou
        le prix d'achat donné depuis par le gérant (ADR 0156).

        Une entrée annulée depuis (son inverse existe) ne compte pas : son prix n'a
        jamais été payé.
        """
        reversed_ids = select(InventoryMovement.reversal_of_movement_id).where(
            InventoryMovement.company_id == self.ctx.company_id,
            InventoryMovement.product_id == product_id,
            InventoryMovement.reversal_of_movement_id.is_not(None),
        )
        stmt = (
            select(InventoryMovement.unit_cost)
            .where(
                InventoryMovement.company_id == self.ctx.company_id,
                InventoryMovement.product_id == product_id,
                InventoryMovement.type.in_(("purchase_in", "initial", "cost_revaluation")),
                InventoryMovement.reversal_of_movement_id.is_(None),
                # Une entrée sans prix n'en propose aucun (ADR 0138).
                InventoryMovement.cost_unknown.is_(False),
                InventoryMovement.id.not_in(reversed_ids),
            )
            .order_by(InventoryMovement.occurred_at.desc(), InventoryMovement.created_at.desc())
            .limit(1)
        )
        cost = self.session.execute(stmt).scalar_one_or_none()
        return None if cost is None else Decimal(cost)

    def goods_moved_since(
        self, product_ids: Sequence[UUID], since: datetime
    ) -> Sequence[tuple[UUID, UUID, datetime, Decimal]]:
        """Marchandise entrée ou sortie d'un lieu après `since`, hors erreurs de comptage
        (et leurs annulations) : elles corrigent le registre, rien n'a bougé (ADR 0157)."""
        origin = aliased(InventoryMovement)
        recount = InventoryMovement.reason_code.is_not_distinct_from("count_error")
        undone = (
            select(origin.id)
            .where(
                origin.company_id == InventoryMovement.company_id,
                origin.id == InventoryMovement.reversal_of_movement_id,
                origin.reason_code == "count_error",
            )
            .exists()
        )
        stmt = select(
            InventoryMovement.product_id,
            InventoryMovement.location_id,
            InventoryMovement.occurred_at,
            InventoryMovement.qty_delta,
        ).where(
            InventoryMovement.company_id == self.ctx.company_id,
            InventoryMovement.product_id.in_(list(product_ids)),
            InventoryMovement.occurred_at > since,
            InventoryMovement.qty_delta != 0,
            not_(recount),
            not_(undone),
        )
        return [
            (row.product_id, row.location_id, row.occurred_at, row.qty_delta)
            for row in self.session.execute(stmt)
        ]

    def for_references(self, ref_type: str, ref_ids: Sequence[UUID]) -> Sequence[InventoryMovement]:
        """Mouvements **directs** rattachés à ces objets métier, les plus anciens d'abord.

        Les inverses sont écartés : `t10_inv_check_reversal` leur recopie le
        `ref_type` et le `ref_id` de leur origine, si bien qu'une sortie de vente et
        son annulation portent la même référence. Sans ce filtre, annuler une vente
        déjà annulée chercherait à inverser l'inverse. Sert l'index `inv_ref_lookup`.
        """
        if not ref_ids:
            return []
        stmt = (
            self._select()
            .where(
                InventoryMovement.ref_type == ref_type,
                InventoryMovement.ref_id.in_(ref_ids),
                InventoryMovement.reversal_of_movement_id.is_(None),
            )
            .order_by(InventoryMovement.occurred_at.asc(), InventoryMovement.id.asc())
        )
        return self.session.execute(stmt).scalars().all()

    def _purchases(self, since: datetime, until: datetime) -> list[ColumnElement[bool]]:
        return [
            InventoryMovement.company_id == self.ctx.company_id,
            InventoryMovement.type == "purchase_in",
            InventoryMovement.reversal_of_movement_id.is_(None),
            InventoryMovement.occurred_at >= since,
            InventoryMovement.occurred_at <= until,
        ]

    def count_purchases(self, since: datetime, until: datetime) -> int:
        stmt = select(func.count(InventoryMovement.id)).where(*self._purchases(since, until))
        return int(self.session.execute(stmt).scalar_one())

    def purchases(
        self, since: datetime, until: datetime
    ) -> Sequence[tuple[InventoryMovement, bool]]:
        """Entrées d'achat de la période, et si un mouvement inverse les a annulées."""
        reversal = aliased(InventoryMovement)
        cancelled = (
            select(reversal.id)
            .where(
                reversal.company_id == InventoryMovement.company_id,
                reversal.reversal_of_movement_id == InventoryMovement.id,
            )
            .exists()
        )
        stmt = (
            select(InventoryMovement, cancelled)
            .where(*self._purchases(since, until))
            .order_by(InventoryMovement.occurred_at.asc(), InventoryMovement.id.asc())
        )
        return [(movement, bool(gone)) for movement, gone in self.session.execute(stmt)]


class ProductStockRepository:
    """Projection de stock. `TenantRepository` ne convient pas : la clé est le produit.

    Le filtre `company_id` est donc répété explicitement dans chaque requête.
    """

    def __init__(self, session: Session, ctx: TenantContext) -> None:
        self.session = session
        self.ctx = ctx

    def _select(self) -> Select[tuple[ProductStock]]:
        return select(ProductStock).where(ProductStock.company_id == self.ctx.company_id)

    def get(self, product_id: UUID) -> ProductStock | None:
        stmt = self._select().where(ProductStock.product_id == product_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_for_update(self, product_id: UUID) -> ProductStock | None:
        """La ligne verrouillée, relue en base : le verrou que `t20_inv_apply` aurait pris
        un instant plus tard, posé plus tôt pour dire combien il en reste (ADR 0109)."""
        stmt = (
            self._select()
            .where(ProductStock.product_id == product_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def many(self, product_ids: Sequence[UUID]) -> dict[UUID, ProductStock]:
        """Une requête pour une page entière, plutôt qu'une par ligne."""
        if not product_ids:
            return {}
        stmt = self._select().where(ProductStock.product_id.in_(product_ids))
        return {row.product_id: row for row in self.session.execute(stmt).scalars().all()}

    def page(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        product_ids: Sequence[UUID] | None = None,
    ) -> Sequence[ProductStock]:
        _check_page(page, page_size)
        stmt = self._select()
        if product_ids:
            stmt = stmt.where(ProductStock.product_id.in_(product_ids))
        stmt = (
            stmt.order_by(ProductStock.qty_on_hand.asc(), ProductStock.product_id.asc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        return self.session.execute(stmt).scalars().all()

    def all(self) -> Sequence[ProductStock]:
        """Toutes les lignes de stock de l'entreprise : une boutique en compte quelques
        centaines, la liste filtrée et triée se calcule d'un coup (ADR 0071)."""
        return self.session.execute(self._select()).scalars().all()

    def highest_on_hand_since(
        self, product_ids: Sequence[UUID], since: datetime
    ) -> dict[UUID, Decimal]:
        """Plus haut stock atteint par chaque article depuis `since`, rejoué du journal.

        La somme cumulée court sur tout l'historique (le stock à une date est la somme
        de tous les mouvements antérieurs) ; seuls les points postérieurs à `since`
        comptent. Un article sans mouvement depuis est absent : son stock n'a pas bougé.
        """
        if not product_ids:
            return {}
        running = (
            select(
                InventoryMovement.product_id.label("product_id"),
                InventoryMovement.occurred_at.label("occurred_at"),
                func.sum(InventoryMovement.qty_delta)
                .over(
                    partition_by=InventoryMovement.product_id,
                    order_by=(InventoryMovement.occurred_at, InventoryMovement.id),
                )
                .label("on_hand"),
            )
            .where(
                InventoryMovement.company_id == self.ctx.company_id,
                InventoryMovement.product_id.in_(list(product_ids)),
                # Les deux moitiés d'un transfert ont la même date : rangées par `id`,
                # l'entrée pourrait passer avant la sortie et gonfler le plus haut.
                InventoryMovement.type.not_in(TRANSFER_TYPES),
            )
            .subquery()
        )
        stmt = (
            select(running.c.product_id, func.max(running.c.on_hand))
            .where(running.c.occurred_at >= since)
            .group_by(running.c.product_id)
        )
        return {row[0]: Decimal(row[1]) for row in self.session.execute(stmt).all()}

    def count(self, *, product_ids: Sequence[UUID] | None = None) -> int:
        stmt = (
            select(func.count())
            .select_from(ProductStock)
            .where(ProductStock.company_id == self.ctx.company_id)
        )
        if product_ids:
            stmt = stmt.where(ProductStock.product_id.in_(product_ids))
        return int(self.session.execute(stmt).scalar_one())


#: Stock moyen détenu sur une période, reconstitué depuis le journal (ADR 0033).
#:
#: Le stock est une projection des mouvements (décision 10) : la quantité détenue au
#: soir d'un jour passé n'est stockée nulle part, elle se rejoue. `base` donne l'état
#: à la veille du début, `mouvements` les variations de chaque jour, et la somme
#: cumulée fenêtrée reconstitue chaque fin de journée.
#:
#: Les jours sans mouvement doivent exister dans la série, sinon la moyenne est
#: biaisée : un article immobile pendant vingt jours puis écoulé en un jour aurait
#: sinon le même stock moyen qu'un article en rotation constante. D'où le
#: `generate_series` et le `CROSS JOIN`.
_EVENINGS_CTE = """
    WITH jours AS (
         SELECT generate_series(CAST(:period_from AS date),
                                CAST(:period_to   AS date),
                                interval '1 day')::date AS day
    ),
    produits AS (
         SELECT unnest(CAST(:product_ids AS uuid[])) AS product_id
    ),
    base AS (
         SELECT m.product_id, SUM(m.qty_delta) AS qty
           FROM inventory_movements m
          WHERE m.company_id = :company_id
            AND m.product_id = ANY(CAST(:product_ids AS uuid[]))
            AND (m.occurred_at AT TIME ZONE :timezone)::date < CAST(:period_from AS date)
          GROUP BY m.product_id
    ),
    mouvements AS (
         SELECT m.product_id,
                (m.occurred_at AT TIME ZONE :timezone)::date AS day,
                SUM(m.qty_delta) AS delta
           FROM inventory_movements m
          WHERE m.company_id = :company_id
            AND m.product_id = ANY(CAST(:product_ids AS uuid[]))
            AND (m.occurred_at AT TIME ZONE :timezone)::date
                BETWEEN CAST(:period_from AS date) AND CAST(:period_to AS date)
          GROUP BY m.product_id, 2
    ),
    soirs AS (
         SELECT pr.product_id, j.day,
                COALESCE(b.qty, 0)
                  + COALESCE(SUM(mv.delta) OVER (PARTITION BY pr.product_id ORDER BY j.day), 0)
                  AS on_hand
           FROM jours j
           CROSS JOIN produits pr
           LEFT JOIN base b       ON b.product_id = pr.product_id
           LEFT JOIN mouvements mv ON mv.product_id = pr.product_id AND mv.day = j.day
    )
"""

_AVERAGE_ON_HAND = text(
    _EVENINGS_CTE
    + """
    SELECT product_id, AVG(on_hand) AS avg_on_hand
      FROM soirs
     GROUP BY product_id
    """
)

#: Stock de fin de journée, jour par jour, pour CoGes Intelligence (phase 09).
#:
#: Même reconstitution que la moyenne, rendue jour par jour, plus le premier jour
#: où le journal connaît le produit : avant lui, un stock nul n'est pas une rupture,
#: c'est une absence de suivi (historique importé, produit pas encore réceptionné).
_DAILY_ON_HAND = text(
    _EVENINGS_CTE
    + """
    , premiers AS (
         SELECT m.product_id, MIN((m.occurred_at AT TIME ZONE :timezone)::date) AS first_day
           FROM inventory_movements m
          WHERE m.company_id = :company_id
            AND m.product_id = ANY(CAST(:product_ids AS uuid[]))
          GROUP BY m.product_id
    )
    SELECT s.product_id, s.day, s.on_hand, p.first_day
      FROM soirs s
      LEFT JOIN premiers p ON p.product_id = s.product_id
     ORDER BY s.product_id, s.day
    """
)


class StockHistoryRepository:
    """Lectures historiques du journal, pour la bande E."""

    def __init__(self, session: Session, ctx: TenantContext) -> None:
        self.session = session
        self.ctx = ctx

    def average_on_hand(
        self,
        *,
        product_ids: Sequence[UUID],
        period_from: date,
        period_to: date,
        timezone: str,
    ) -> dict[UUID, Decimal]:
        """Stock moyen de fin de journée, par produit, sur la période."""
        if not product_ids:
            return {}
        rows = self.session.execute(
            _AVERAGE_ON_HAND,
            {
                "company_id": self.ctx.company_id,
                "product_ids": list(dict.fromkeys(product_ids)),
                "period_from": period_from,
                "period_to": period_to,
                "timezone": timezone,
            },
        ).all()
        return {row.product_id: Decimal(row.avg_on_hand) for row in rows}

    def daily_on_hand(
        self,
        *,
        product_ids: Sequence[UUID],
        period_from: date,
        period_to: date,
        timezone: str,
    ) -> list[tuple[UUID, date, Decimal, date | None]]:
        """`(produit, jour, stock du soir, premier jour connu du journal)`, jours creux compris."""
        if not product_ids:
            return []
        rows = self.session.execute(
            _DAILY_ON_HAND,
            {
                "company_id": self.ctx.company_id,
                "product_ids": list(dict.fromkeys(product_ids)),
                "period_from": period_from,
                "period_to": period_to,
                "timezone": timezone,
            },
        ).all()
        return [(row.product_id, row.day, Decimal(row.on_hand), row.first_day) for row in rows]


_COST_PENDING = """
    SELECT m.product_id,
           MIN(m.occurred_at)                                         AS since,
           COUNT(*) FILTER (WHERE m.ref_type = 'sale_item'
                              AND m.reversal_of_movement_id IS NULL)  AS unknown_sale_lines,
           COALESCE(MAX(s.qty_on_hand), 0)                            AS qty_on_hand,
           COALESCE(bool_or(s.cost_pending), false)                   AS cost_pending,
           COUNT(*) OVER ()                                           AS total
      FROM inventory_movements m
      LEFT JOIN product_stock s
        ON s.company_id = m.company_id AND s.product_id = m.product_id
     WHERE m.company_id = :company_id AND m.cost_unknown
     GROUP BY m.product_id
     ORDER BY MIN(m.occurred_at), m.product_id
     LIMIT :limit OFFSET :offset
"""


class CostValuationRepository:
    """Coûts inconnus d'une entreprise : la liste « À compléter » et leur valorisation
    (ADR 0138). Le rejeu est fait en base par `value_unknown_cost`, sous le verrou de
    l'article : c'est la seule voie qui passe un coût d'« inconnu » à « connu »."""

    def __init__(self, session: Session, ctx: TenantContext) -> None:
        self.session = session
        self.ctx = ctx

    def pending(self, *, page: int, page_size: int) -> tuple[list[Any], int]:
        _check_page(page, page_size)
        rows = self.session.execute(
            text(_COST_PENDING),
            {
                "company_id": self.ctx.company_id,
                "limit": page_size,
                "offset": (page - 1) * page_size,
            },
        ).all()
        total = int(rows[0].total) if rows else self._count()
        return list(rows), total

    def _count(self) -> int:
        return int(
            self.session.execute(
                text(
                    "SELECT count(DISTINCT product_id) FROM inventory_movements "
                    "WHERE company_id = :company_id AND cost_unknown"
                ),
                {"company_id": self.ctx.company_id},
            ).scalar_one()
        )

    def value(self, product_id: UUID, cost: Decimal) -> Any:
        """Rejoue le journal de l'article avec ce prix ; rend les nombres et les jours."""
        return self.session.execute(
            text("SELECT * FROM value_unknown_cost(:company_id, :product_id, :cost)"),
            {"company_id": self.ctx.company_id, "product_id": product_id, "cost": cost},
        ).one()


class StockLocationRepository(TenantRepository[StockLocation]):
    """Les lieux de l'entreprise (ADR 0148) : le Magasin, la Réserve s'il y en a une."""

    model = StockLocation

    def all(self) -> Sequence[StockLocation]:
        """Magasin d'abord, puis par date de création : une boutique en a deux au plus."""
        stmt = self._select().order_by(
            (StockLocation.kind != "store").asc(), StockLocation.created_at.asc()
        )
        return self.session.execute(stmt).scalars().all()

    def of_kind(self, kind: str, *, active_only: bool = True) -> StockLocation | None:
        """Le Magasin, ou la Réserve active (au plus une, index partiel)."""
        stmt = self._select().where(StockLocation.kind == kind)
        if active_only:
            stmt = stmt.where(StockLocation.is_active.is_(True))
        stmt = stmt.order_by(StockLocation.created_at.desc()).limit(1)
        return self.session.execute(stmt).scalar_one_or_none()


class LocationStockRepository:
    """Quantités par lieu. En lecture seule : `t20_inv_apply` est le seul à les écrire."""

    def __init__(self, session: Session, ctx: TenantContext) -> None:
        self.session = session
        self.ctx = ctx

    def _select(self) -> Select[tuple[ProductLocationStock]]:
        return select(ProductLocationStock).where(
            ProductLocationStock.company_id == self.ctx.company_id
        )

    def qty(self, product_id: UUID, location_id: UUID) -> Decimal:
        stmt = (
            self._select()
            .where(
                ProductLocationStock.product_id == product_id,
                ProductLocationStock.location_id == location_id,
            )
            .execution_options(populate_existing=True)
        )
        row = self.session.execute(stmt).scalar_one_or_none()
        return Decimal("0") if row is None else row.qty_on_hand

    def by_product(self, product_ids: Sequence[UUID]) -> dict[UUID, dict[UUID, Decimal]]:
        """`{article: {lieu: quantité}}` pour une page d'articles, en une requête."""
        if not product_ids:
            return {}
        stmt = self._select().where(ProductLocationStock.product_id.in_(list(product_ids)))
        result: dict[UUID, dict[UUID, Decimal]] = {}
        for row in self.session.execute(stmt).scalars().all():
            result.setdefault(row.product_id, {})[row.location_id] = row.qty_on_hand
        return result

    def all(self) -> dict[UUID, dict[UUID, Decimal]]:
        result: dict[UUID, dict[UUID, Decimal]] = {}
        for row in self.session.execute(self._select()).scalars().all():
            result.setdefault(row.product_id, {})[row.location_id] = row.qty_on_hand
        return result

    def total_at(self, location_id: UUID) -> Decimal:
        """Quantité totale rangée dans un lieu, tous articles confondus."""
        stmt = select(func.coalesce(func.sum(ProductLocationStock.qty_on_hand), 0)).where(
            ProductLocationStock.company_id == self.ctx.company_id,
            ProductLocationStock.location_id == location_id,
        )
        return Decimal(self.session.execute(stmt).scalar_one())

    def products_at(self, location_id: UUID) -> int:
        """Articles qui ont encore du stock dans ce lieu."""
        stmt = select(func.count()).where(
            ProductLocationStock.company_id == self.ctx.company_id,
            ProductLocationStock.location_id == location_id,
            ProductLocationStock.qty_on_hand > 0,
        )
        return int(self.session.execute(stmt).scalar_one())

    def product_ids_at(self, location_id: UUID) -> set[UUID]:
        """Les articles qui ont encore du stock dans ce lieu (filtre de l'écran Stock)."""
        stmt = select(ProductLocationStock.product_id).where(
            ProductLocationStock.company_id == self.ctx.company_id,
            ProductLocationStock.location_id == location_id,
            ProductLocationStock.qty_on_hand > 0,
        )
        return set(self.session.execute(stmt).scalars())


class StockTransferRepository(TenantRepository[StockTransfer]):
    """Les transferts, du plus récent au plus ancien."""

    model = StockTransfer

    def page(self, *, page: int = 1, page_size: int = 20) -> Sequence[StockTransfer]:
        _check_page(page, page_size)
        stmt = (
            self._select()
            .order_by(StockTransfer.created_at.desc(), StockTransfer.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        return self.session.execute(stmt).scalars().all()

    def between(self, since: datetime, until: datetime, *, limit: int) -> Sequence[StockTransfer]:
        """Transferts faits de `since` à `until` inclus, du plus ancien au plus récent."""
        stmt = (
            self._select()
            .where(StockTransfer.created_at >= since, StockTransfer.created_at <= until)
            .order_by(StockTransfer.created_at, StockTransfer.id)
            .limit(limit)
        )
        return self.session.execute(stmt).scalars().all()

    def count_between(self, since: datetime, until: datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(StockTransfer)
            .where(
                StockTransfer.company_id == self.ctx.company_id,
                StockTransfer.created_at >= since,
                StockTransfer.created_at <= until,
            )
        )
        return int(self.session.execute(stmt).scalar_one())


class StockTransferLineRepository(TenantRepository[StockTransferLine]):
    model = StockTransferLine

    def for_transfers(self, transfer_ids: Sequence[UUID]) -> dict[UUID, list[StockTransferLine]]:
        if not transfer_ids:
            return {}
        stmt = self._select().where(StockTransferLine.transfer_id.in_(list(transfer_ids)))
        result: dict[UUID, list[StockTransferLine]] = {}
        for line in self.session.execute(stmt).scalars().all():
            result.setdefault(line.transfer_id, []).append(line)
        return result
