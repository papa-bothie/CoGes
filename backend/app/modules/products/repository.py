"""Accès aux données du module Products : fiches et intervalles de prix.

Requêtes filtrées par tenant, et rien d'autre. Les deux tables appartiennent au
même module : `product_prices` n'existe que pour `products`.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, ColumnElement, Integer, Select, cast, func, or_, select, update

from app.core.codes import INTERNAL_EAN_PATTERN, number_pattern
from app.core.repository import TenantRepository
from app.core.search import code_matches, name_matches, relevance_order, text_contains
from app.modules.products.models import Product, ProductPrice


class ProductRepository(TenantRepository[Product]):
    """Hérite du filtre tenant : aucune requête ne peut s'en passer."""

    model = Product

    def _live(self) -> Select[tuple[Product]]:
        return self._select().where(Product.deleted_at.is_(None))

    def _filters(
        self, *, search: str | None, category_id: UUID | None, is_active: bool | None
    ) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if search is not None:
            # Le nom par approximation, les codes par égalité stricte : un
            # code-barres scanné ne doit jamais ramener « le plus ressemblant ». La
            # description par sous-chaîne (« 5 litres », ADR 0108).
            conditions.append(
                or_(
                    name_matches(Product.name, search),
                    text_contains(Product.description, search),
                    code_matches((Product.sku, Product.barcode), search),
                )
            )
        if category_id is not None:
            conditions.append(Product.category_id == category_id)
        if is_active is not None:
            conditions.append(Product.is_active.is_(is_active))
        return conditions

    def get_live(self, product_id: UUID) -> Product | None:
        return self.session.execute(
            self._live().where(Product.id == product_id)
        ).scalar_one_or_none()

    def live_by_ids(self, product_ids: Sequence[UUID]) -> dict[UUID, Product]:
        """Fiches vivantes d'une page d'identifiants, en une requête (pas de N+1).

        Sert la façade `get_summaries`, par laquelle Inventory joint le stock aux
        fiches produit sans jamais toucher à ce modèle (ADR 0012).
        """
        if not product_ids:
            return {}
        stmt = self._live().where(Product.id.in_(product_ids))
        return {product.id: product for product in self.session.execute(stmt).scalars()}

    def by_ids_including_deleted(self, product_ids: Sequence[UUID]) -> dict[UUID, Product]:
        """Fiches d'une page d'identifiants, supprimées comprises (retours, ADR 0088)."""
        if not product_ids:
            return {}
        stmt = self._select().where(Product.id.in_(product_ids))
        return {product.id: product for product in self.session.execute(stmt).scalars()}

    def active_ids(self) -> list[UUID]:
        """Identifiants des produits vivants et actifs, dans un ordre stable."""
        stmt = self._live().where(Product.is_active.is_(True)).order_by(Product.id)
        return list(self.session.execute(stmt.with_only_columns(Product.id)).scalars())

    def reorder_points(self) -> dict[UUID, Decimal]:
        """Seuils d'alerte des produits suivis en stock qui en ont un.

        Les produits sans seuil sont absents : ils ne peuvent pas déclencher d'alerte,
        et les faire remonter pour les écarter ensuite serait lire pour rien.
        """
        stmt = self._live().where(
            Product.reorder_point.is_not(None),
            Product.is_stock_tracked.is_(True),
            Product.is_active.is_(True),
        )
        rows = self.session.execute(stmt.with_only_columns(Product.id, Product.reorder_point)).all()
        return {row[0]: row[1] for row in rows}

    def get_by_sku(self, sku: str) -> Product | None:
        """Homonyme de SKU, **y compris supprimé**.

        `products_sku_uq` n'est pas restreinte aux lignes vivantes : un SKU reste
        réservé après une suppression logique. Le contrôle doit donc voir les
        lignes supprimées, sinon le message serait « SKU libre » puis 500.
        """
        return self.session.execute(self._select().where(Product.sku == sku)).scalar_one_or_none()

    def max_sku_number(self, prefix: str) -> int:
        """Plus grand compteur de référence `ART-0001` de l'entreprise, supprimés compris."""
        stmt = select(
            func.max(cast(func.substring(Product.sku, number_pattern(prefix)), Integer))
        ).where(Product.company_id == self.ctx.company_id)
        return int(self.session.execute(stmt).scalar_one() or 0)

    def max_internal_barcode_number(self) -> int:
        """Plus grand compteur d'EAN-13 interne de l'entreprise, supprimés compris."""
        stmt = select(
            func.max(cast(func.substring(Product.barcode, INTERNAL_EAN_PATTERN), BigInteger))
        ).where(Product.company_id == self.ctx.company_id)
        return int(self.session.execute(stmt).scalar_one() or 0)

    def get_by_barcode(self, barcode: str) -> Product | None:
        """Homonyme de code-barres vivant (`products_barcode_uq` est partielle)."""
        return self.session.execute(
            self._live().where(Product.barcode == barcode)
        ).scalar_one_or_none()

    def by_codes(self, codes: Sequence[str], *, deleted: bool) -> Sequence[Product]:
        """Articles dont le code-barres ou la référence est **exactement** l'un de ces codes,
        vivants ou supprimés (scan d'une livraison, ADR 0106)."""
        state = Product.deleted_at.is_not(None) if deleted else Product.deleted_at.is_(None)
        stmt = self._select().where(state, or_(Product.barcode.in_(codes), Product.sku.in_(codes)))
        return self.session.execute(stmt).scalars().all()

    def count_live(
        self,
        *,
        search: str | None = None,
        category_id: UUID | None = None,
        is_active: bool | None = None,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(Product)
            .where(Product.company_id == self.ctx.company_id, Product.deleted_at.is_(None))
            .where(*self._filters(search=search, category_id=category_id, is_active=is_active))
        )
        return int(self.session.execute(stmt).scalar_one())

    def page_live(
        self,
        *,
        page: int,
        page_size: int,
        search: str | None = None,
        category_id: UUID | None = None,
        is_active: bool | None = None,
    ) -> Sequence[Product]:
        stmt = (
            self._live()
            .where(*self._filters(search=search, category_id=category_id, is_active=is_active))
            .order_by(*relevance_order(Product.name, (Product.sku, Product.barcode), search))
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        return self.session.execute(stmt).scalars().all()

    def counts_by_category(self) -> dict[UUID, int]:
        """Produits vivants par catégorie : ce que la garde de suppression regarde."""
        stmt = (
            select(Product.category_id, func.count())
            .where(
                Product.company_id == self.ctx.company_id,
                Product.deleted_at.is_(None),
                Product.category_id.is_not(None),
            )
            .group_by(Product.category_id)
        )
        return {
            category_id: int(count)
            for category_id, count in self.session.execute(stmt).all()
            if category_id is not None
        }

    def live_names(self) -> list[tuple[UUID, str]]:
        """Identifiant et nom de chaque produit vivant (doublons, prompt 49 F3)."""
        stmt = self._live().with_only_columns(Product.id, Product.name)
        return [(row[0], row[1]) for row in self.session.execute(stmt).all()]

    def ids_matching(self, search: str) -> list[UUID]:
        """Produits vivants dont le nom, la référence ou le code-barres répond."""
        stmt = self._live().where(*self._filters(search=search, category_id=None, is_active=None))
        return list(self.session.execute(stmt.with_only_columns(Product.id)).scalars())

    def count_live_in_category(self, category_id: UUID) -> int:
        """Produits actifs rattachés à une catégorie.

        Sert à Products seul ; la garde de suppression d'une catégorie, elle, est
        en base (trigger `categories_guard_soft_delete`), parce que `Categories`
        ne dépend d'aucun module.
        """
        stmt = (
            select(func.count())
            .select_from(Product)
            .where(
                Product.company_id == self.ctx.company_id,
                Product.category_id == category_id,
                Product.deleted_at.is_(None),
                Product.is_active.is_(True),
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def photo_references(self) -> list[tuple[str, int]]:
        """Image et version de chaque article qui a une photo, supprimé compris."""
        stmt = select(Product.photo_public_id, Product.photo_version).where(
            Product.company_id == self.ctx.company_id, Product.photo_public_id.is_not(None)
        )
        return [(str(row[0]), int(row[1])) for row in self.session.execute(stmt).all()]

    def photo_public_ids(self) -> set[str]:
        """Images nommées par un article, supprimé compris (balayage, ADR 0121)."""
        stmt = select(Product.photo_public_id).where(
            Product.company_id == self.ctx.company_id, Product.photo_public_id.is_not(None)
        )
        return {str(value) for value in self.session.execute(stmt).scalars()}


class ProductPriceRepository(TenantRepository[ProductPrice]):
    """Historique de tarification. Une ligne ne se corrige pas : elle se ferme."""

    model = ProductPrice

    def current(self, product_id: UUID) -> ProductPrice | None:
        """Intervalle ouvert (`valid_to IS NULL`), servi par l'index `prices_current`."""
        stmt = self._select().where(
            ProductPrice.product_id == product_id, ProductPrice.valid_to.is_(None)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def current_by_product(self, product_ids: Sequence[UUID]) -> dict[UUID, ProductPrice]:
        """Prix courants d'une page de produits, en une requête (pas de N+1)."""
        if not product_ids:
            return {}
        stmt = self._select().where(
            ProductPrice.product_id.in_(product_ids), ProductPrice.valid_to.is_(None)
        )
        return {price.product_id: price for price in self.session.execute(stmt).scalars()}

    def close_current(self, product_id: UUID) -> None:
        """Ferme l'intervalle ouvert à `now()` — l'instant de la transaction.

        `now()` est évalué **par PostgreSQL** et vaut le début de la transaction :
        le nouvel intervalle, ouvert dans la même transaction, commence donc
        exactement là où l'ancien s'arrête, sans trou ni recouvrement, et sans
        dépendre de l'horloge du serveur d'application.
        """
        stmt = (
            update(ProductPrice)
            .where(
                ProductPrice.company_id == self.ctx.company_id,
                ProductPrice.product_id == product_id,
                ProductPrice.valid_to.is_(None),
            )
            .values(valid_to=func.now())
        )
        self.session.execute(stmt)

    def count_for_product(self, product_id: UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(ProductPrice)
            .where(
                ProductPrice.company_id == self.ctx.company_id,
                ProductPrice.product_id == product_id,
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def page_for_product(
        self, product_id: UUID, *, page: int, page_size: int
    ) -> Sequence[ProductPrice]:
        """Historique du plus récent au plus ancien (index `prices_history`)."""
        stmt = (
            self._select()
            .where(ProductPrice.product_id == product_id)
            .order_by(ProductPrice.valid_from.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        return self.session.execute(stmt).scalars().all()
