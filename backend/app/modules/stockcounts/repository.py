"""Requêtes du module Stockcounts — filtrées par tenant, sans règle métier."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.repository import TenantRepository
from app.modules.stockcounts.models import StockCount, StockCountEntry, StockCountLine


class StockCountRepository(TenantRepository[StockCount]):
    model = StockCount

    def get_for_update(self, count_id: UUID) -> StockCount | None:
        stmt = self._select().where(StockCount.id == count_id).with_for_update()
        return self.session.execute(
            stmt, execution_options={"populate_existing": True}
        ).scalar_one_or_none()

    def recent(self, *, page: int, page_size: int) -> Sequence[StockCount]:
        """Du plus récent au plus ancien."""
        stmt = (
            self._select()
            .order_by(StockCount.opened_at.desc(), StockCount.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return self.session.execute(stmt).scalars().all()

    def db_now(self) -> datetime:
        """L'horloge de la base : la même que celle des mouvements de stock."""
        value: datetime = self.session.execute(text("SELECT clock_timestamp()")).scalar_one()
        return value


class StockCountLineRepository(TenantRepository[StockCountLine]):
    model = StockCountLine

    def for_count(self, count_id: UUID) -> Sequence[StockCountLine]:
        stmt = self._select().where(StockCountLine.count_id == count_id)
        return (
            self.session.execute(stmt, execution_options={"populate_existing": True})
            .scalars()
            .all()
        )

    def find(self, count_id: UUID, product_id: UUID, location_id: UUID) -> StockCountLine | None:
        stmt = self._select().where(
            StockCountLine.count_id == count_id,
            StockCountLine.product_id == product_id,
            StockCountLine.location_id == location_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def ensure(self, count_id: UUID, product_id: UUID, location_id: UUID) -> StockCountLine:
        """La ligne d'un article créé depuis l'ouverture ; deux personnes peuvent la vouloir
        au même instant, une seule est écrite."""
        self.session.execute(
            pg_insert(StockCountLine)
            .values(
                company_id=self.ctx.company_id,
                count_id=count_id,
                product_id=product_id,
                location_id=location_id,
            )
            .on_conflict_do_nothing(constraint="stock_count_lines_once")
        )
        line = self.find(count_id, product_id, location_id)
        assert line is not None
        return line

    def add_many(self, rows: Sequence[dict[str, Any]]) -> None:
        if rows:
            self.session.execute(
                insert(StockCountLine), [{"company_id": self.ctx.company_id, **row} for row in rows]
            )

    def progress(self, count_ids: Sequence[UUID]) -> dict[UUID, tuple[int, int]]:
        """(lignes, lignes comptées) de chaque inventaire."""
        if not count_ids:
            return {}
        stmt = (
            select(
                StockCountLine.count_id,
                func.count().label("total"),
                func.count(StockCountLine.counted_qty).label("counted"),
            )
            .where(
                StockCountLine.company_id == self.ctx.company_id,
                StockCountLine.count_id.in_(list(count_ids)),
            )
            .group_by(StockCountLine.count_id)
        )
        return {row.count_id: (row.total, row.counted) for row in self.session.execute(stmt)}


class StockCountEntryRepository(TenantRepository[StockCountEntry]):
    model = StockCountEntry

    def for_line(self, line_id: UUID) -> Sequence[StockCountEntry]:
        """De la plus récente à la plus ancienne."""
        stmt = (
            self._select()
            .where(StockCountEntry.line_id == line_id)
            .order_by(StockCountEntry.created_at.desc(), StockCountEntry.id.desc())
        )
        return self.session.execute(stmt).scalars().all()

    def add_many(self, rows: Sequence[dict[str, Any]]) -> None:
        if rows:
            self.session.execute(
                insert(StockCountEntry),
                [{"company_id": self.ctx.company_id, **row} for row in rows],
            )
