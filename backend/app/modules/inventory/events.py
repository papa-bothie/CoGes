"""Événement `stock.updated` émis par Inventory.

Écrit dans l'outbox **à l'intérieur** de la transaction métier, publié seulement
après COMMIT (Diagramme 6) : jamais d'alerte de stock pour un mouvement annulé par
rollback, jamais de mouvement sans son événement.

Les décimaux partent en **chaînes** : un consommateur qui relirait un flottant
recalculerait une valeur de stock fausse.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from app.core.money import serialize

#: Agrégat désigné par l'événement. Le stock se raisonne par produit, pas par
#: mouvement : un abonné qui déduplique le fait sur le produit.
AGGREGATE_TYPE = "product"


def stock_updated_payload(
    *,
    product_id: UUID,
    qty_on_hand: Decimal,
    avg_cost: Decimal,
    movement_id: UUID,
    below_reorder_point: bool,
    transfer: bool = False,
    places: tuple[Decimal, Decimal, bool] | None = None,
) -> dict[str, str | bool]:
    """Corps de `stock.updated`, tel que les abonnés de la phase 08 le liront.

    `transfer` n'apparaît que pour un transfert entre lieux (ADR 0148) : le total n'a pas
    bougé, l'abonné des alertes « à commander » l'ignore. `places` (Magasin, Réserve,
    Magasin au seuil magasin), seulement pour une boutique qui a une Réserve : l'alerte
    « À sortir de la réserve » se décide sur ces trois valeurs.
    """
    payload: dict[str, str | bool] = {
        "product_id": str(product_id),
        "qty_on_hand": serialize(qty_on_hand),
        "avg_cost": serialize(avg_cost),
        "movement_id": str(movement_id),
        "below_reorder_point": below_reorder_point,
    }
    if transfer:
        payload["transfer"] = True
    if places is not None:
        store_qty, reserve_qty, below_store_point = places
        payload["store_qty"] = serialize(store_qty)
        payload["reserve_qty"] = serialize(reserve_qty)
        payload["below_store_point"] = below_store_point
    return payload


def cost_revalued_payload(
    *, product_id: UUID, movement_id: UUID, previous_cost: Decimal, new_cost: Decimal
) -> dict[str, object]:
    """Corps de `cost.revalued` (ADR 0156) : aucune journée passée ne change."""
    return {
        "product_id": str(product_id),
        "movement_id": str(movement_id),
        "previous_cost": serialize(previous_cost),
        "new_cost": serialize(new_cost),
    }


def cost_valued_payload(
    *,
    product_id: UUID,
    cost_price: Decimal,
    sale_days: list[str],
    movements: int,
    sale_lines: int,
    return_lines: int,
) -> dict[str, object]:
    """Corps de `cost.valued` (ADR 0138) : les jours de vente dont le bénéfice change.

    `sale_days` est déjà dans le fuseau de l'entreprise : le consommateur réécrit ces
    journées de `daily_sales_facts` telles quelles.
    """
    return {
        "product_id": str(product_id),
        "cost_price": serialize(cost_price),
        "sale_days": sale_days,
        "movements": movements,
        "sale_lines": sale_lines,
        "return_lines": return_lines,
    }
