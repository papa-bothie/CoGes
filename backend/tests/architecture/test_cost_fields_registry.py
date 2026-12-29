"""Registre des coûts exposés (prompt 46, bloc G ; ADR 0137).

Deux règles, lues dans le contrat OpenAPI :

1. tout champ de réponse dont le nom évoque un coût ou une marge est soit **marqué**
   (`x-coges-cost`, masqué par `app.core.costs.mask`), soit classé ici comme chiffre
   **global** (bénéfices de l'écran Argent, inchangés), avec sa raison ;
2. toute route dont la réponse porte un champ marqué figure dans `COST_ROUTES` : son
   router appelle `costs.mask`, et `tests/integration/test_costs_reserved_to_manager.py`
   la vérifie pour chaque rôle quand c'est une lecture.

Un nouveau champ ou une nouvelle route de coût fait échouer ce test tant qu'il n'est pas
classé.
"""

from __future__ import annotations

import re
from typing import Any

from app.core.costs import MARK
from app.main import app

#: Noms qui évoquent un coût ou une marge.
COSTLY = re.compile(r"cost|margin|cogs|(stock|store|reserve)_value|avg_ecart|gain|profit|purchase")

#: Chiffres globaux, laissés à leur droit d'aujourd'hui (`analytics:read`) : ils ne portent
#: sur aucun article (décision 1 du propriétaire, ADR 0137).
GLOBAL_FIGURES: dict[tuple[str, str], str] = {
    ("FinanceOverview", "cogs_net"): "coût des ventes de la période, toutes ventes",
    ("FinanceOverview", "gross_margin"): "marge de la période, toutes ventes",
    ("FinanceOverview", "cogs_gross"): "coût des ventes de la période, toutes ventes",
    ("FinanceOverview", "cogs_returned"): "coût des retours de la période",
    ("MoneyOverview", "cogs"): "coût des ventes de la période (écran Argent)",
    ("Dashboard", "estimated_margin_month"): "marge estimée du mois, toutes ventes",
    ("FinanceOverview", "unknown_cost_revenue"): "CA de la période sorti du bénéfice (ADR 0138)",
    ("MoneyOverview", "unknown_cost_sold"): "vendu de la période sorti du bénéfice (ADR 0138)",
}

#: Marques et comptes « coût inconnu » (ADR 0138) : ni montant ni coût, seulement le fait
#: qu'un prix d'achat manque. Visibles à qui lit la ligne, pour dire « Bénéfice incomplet ».
COST_FLAGS: frozenset[tuple[str, str]] = frozenset(
    {
        ("MovementRead", "cost_unknown"),
        ("SaleItemRead", "cost_unknown"),
        ("SaleReturnItemRead", "cost_unknown"),
        ("app__modules__inventory__schemas__DeliveryLineRead", "cost_unknown"),
        ("StockLine", "cost_pending"),
        # Le motif du changement de prix d'achat, sans montant (ADR 0156).
        ("MovementRead", "cost_reason"),
        ("CostPendingRow", "cost_pending"),
        ("FinanceOverview", "unknown_cost_products"),
        ("MoneyOverview", "unknown_cost_products"),
        ("Dashboard", "unknown_cost_products"),
    }
)

#: Routes dont la réponse porte un champ marqué : leur router appelle `costs.mask`.
COST_ROUTES: frozenset[str] = frozenset(
    {
        "GET /api/v1/products",
        "POST /api/v1/products",
        "GET /api/v1/products/{product_id}",
        "PATCH /api/v1/products/{product_id}",
        "DELETE /api/v1/products/{product_id}",
        "PUT /api/v1/products/{product_id}/photo",
        "DELETE /api/v1/products/{product_id}/photo",
        "GET /api/v1/products/{product_id}/prices",
        "POST /api/v1/products/{product_id}/prices",
        "GET /api/v1/inventory/stock",
        "GET /api/v1/inventory/stock/summary",
        "GET /api/v1/inventory/stock/correction-shortcuts",
        "GET /api/v1/inventory/movements",
        "POST /api/v1/inventory/movements",
        "POST /api/v1/inventory/movements/{movement_id}/reverse",
        "GET /api/v1/inventory/products/by-barcode/{code}",
        "POST /api/v1/inventory/products",
        "POST /api/v1/inventory/deliveries",
        # « Prix d'achat changé : 500 F → 600 F » (ADR 0156).
        "GET /api/v1/analytics/products/{product_id}/history",
        "POST /api/v1/inventory/products/{product_id}/purchase-cost",
        # Valeur des écarts d'un inventaire (ADR 0157).
        "GET /api/v1/stock-counts/{count_id}/lines",
        "POST /api/v1/stock-counts/{count_id}/entries",
        "POST /api/v1/sales",
        "GET /api/v1/sales/{sale_id}",
        "PATCH /api/v1/sales/{sale_id}",
        "POST /api/v1/sales/{sale_id}/items",
        "PATCH /api/v1/sales/{sale_id}/items/{item_id}",
        # Vider le panier et « Annuler » (ADR 0150) : les lignes rendues, coûts masqués.
        "DELETE /api/v1/sales/{sale_id}/items",
        "POST /api/v1/sales/{sale_id}/items/restore",
        "POST /api/v1/sales/{sale_id}/confirm",
        "POST /api/v1/sales/{sale_id}/cancel",
        "POST /api/v1/sales/{sale_id}/correct",
        "POST /api/v1/sales/{sale_id}/returns",
        "GET /api/v1/sale-returns/{return_id}",
        "POST /api/v1/sale-returns/{return_id}/refunds",
    }
)


def _schema() -> dict[str, Any]:
    app.openapi_schema = None
    return app.openapi()


def _refs(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            found.add(ref.rsplit("/", 1)[-1])
        for value in node.values():
            found |= _refs(value)
    elif isinstance(node, list):
        for value in node:
            found |= _refs(value)
    return found


def _closure(names: set[str], components: dict[str, Any]) -> set[str]:
    seen: set[str] = set()
    todo = list(names)
    while todo:
        name = todo.pop()
        if name in seen or name not in components:
            continue
        seen.add(name)
        todo.extend(_refs(components[name]))
    return seen


def _marked(schema: dict[str, Any]) -> set[str]:
    return {
        name
        for name, prop in schema.get("properties", {}).items()
        if isinstance(prop, dict) and MARK in prop
    }


def test_every_costly_field_is_marked_or_global() -> None:
    components = _schema()["components"]["schemas"]
    unclassified = sorted(
        f"{schema_name}.{field}"
        for schema_name, schema in components.items()
        if not schema_name.endswith(("Create", "Update", "Input"))
        for field, prop in schema.get("properties", {}).items()
        if COSTLY.search(field)
        and MARK not in prop
        and (schema_name, field) not in GLOBAL_FIGURES
        and (schema_name, field) not in COST_FLAGS
    )
    assert unclassified == [], f"champs de coût ni marqués ni globaux : {unclassified}"


def test_every_route_returning_a_cost_is_registered() -> None:
    schema = _schema()
    components = schema["components"]["schemas"]
    with_costs = {name for name, body in components.items() if _marked(body)}
    found: set[str] = set()
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            responses = {
                code: body for code, body in operation.get("responses", {}).items() if code < "300"
            }
            if _closure(_refs(responses), components) & with_costs:
                found.add(f"{method.upper()} {path}")
    assert sorted(found - COST_ROUTES) == [], "routes de coût non classées"
    assert sorted(COST_ROUTES - found) == [], "routes classées qui ne rendent plus de coût"


def test_global_figures_still_exist() -> None:
    components = _schema()["components"]["schemas"]
    missing = [
        f"{name}.{field}"
        for name, field in GLOBAL_FIGURES
        if field not in components.get(name, {}).get("properties", {})
    ]
    assert missing == []


def test_every_cost_route_masks_its_answer() -> None:
    """Classer une route ne suffit pas : son router passe la réponse par `costs.mask`."""
    import inspect

    from tests.architecture.test_plan_feature_routes import _routes

    seen: set[str] = set()
    unmasked: list[str] = []
    for path, route in _routes(app.routes):
        for method in route.methods:
            key = f"{method} {path}"
            if key not in COST_ROUTES:
                continue
            seen.add(key)
            if "costs.mask(" not in inspect.getsource(route.endpoint):
                unmasked.append(key)
    assert seen == COST_ROUTES, "le parcours des routeurs est cassé"
    assert sorted(unmasked) == [], f"routes de coût sans `costs.mask` : {unmasked}"
