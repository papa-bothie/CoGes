"""Prix d'achat et gain par article : au gérant seul (prompt 46, bloc G ; ADR 0137).

Un champ de coût se **marque** dans son schéma de réponse :

    cost_price: Annotated[CostPrice | None, ARTICLE_COST]

`ARTICLE_COST` (prix d'achat, coût moyen, coût d'un mouvement ou d'une ligne, valeur du
stock d'un article) se montre à qui porte `costs:read`, le gérant et lui seul.
`TOTAL_COST` (la valeur **totale** du stock) se montre aussi à qui voit déjà les bénéfices
globaux (`analytics:read`) : comparée avant et après une vente, elle donnerait le coût de
l'article vendu à qui ne voit pas l'argent.

`mask` met à `None` tout champ marqué que le lecteur ne doit pas voir, à n'importe quelle
profondeur. Le router l'appelle avant de répondre (et avant d'enregistrer une réponse
idempotente) : c'est la protection, l'écran ne fait que suivre. La marque passe dans
l'OpenAPI (`x-coges-cost`), où le registre `tests/architecture/test_cost_fields_registry.py`
la retrouve.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from pydantic import BaseModel, Field

from app.core.tenancy import TenantContext

#: Le droit, réservé au gérant (`rbac.service._MANAGER_ONLY_CODES`).
COSTS_READ: Final = "costs:read"
#: Les bénéfices globaux : qui les voit peut voir la valeur totale du stock.
MONEY_READ: Final = "analytics:read"

#: Clé de la marque, dans le schéma JSON et dans `json_schema_extra`.
MARK: Final = "x-coges-cost"
ARTICLE: Final = "article"
TOTAL: Final = "total"

ARTICLE_COST: Any = Field(json_schema_extra={MARK: ARTICLE})
TOTAL_COST: Any = Field(json_schema_extra={MARK: TOTAL})

#: Clés d'un `diff` d'audit qui portent un coût par article (journal d'activité).
AUDIT_COST_KEYS: Final = frozenset(
    {"cost_price", "unit_cost", "avg_cost", "avg_ecart", "last_purchase_cost", "stock_value"}
)

#: Avis de Conseils qui donnent une marge par article (« X vous rapporte moins ») : absents
#: pour qui n'a pas `costs:read` (liste, compteurs, changement de statut en 404).
RESERVED_INSIGHT_TYPES: Final = frozenset({"margin_drop"})

#: Code rendu à la place d'un classement par gain (`ProductRanking.unavailable_reason`).
RESERVED_REASON: Final = "costs_reserved"


def can_see_costs(ctx: TenantContext) -> bool:
    return ctx.has_permission(COSTS_READ)


def can_see_total(ctx: TenantContext) -> bool:
    return ctx.has_permission(COSTS_READ) or ctx.has_permission(MONEY_READ)


#: Aucun coût : ni détail, ni total.
NONE: Final = "none"


def view(ctx: TenantContext) -> str:
    """Ce que ce lecteur voit des coûts : `article`, `total` ou `none`.

    Un document fait par le worker (lecture figée, sans droits, ADR 0114) reçoit la vue
    décidée à la demande, gardée dans `export_files.params["costs"]`.
    """
    if can_see_costs(ctx):
        return ARTICLE
    return TOTAL if can_see_total(ctx) else NONE


def can_read_view(ctx: TenantContext, document_view: str | None) -> bool:
    """Ce lecteur peut-il ouvrir un document fait pour cette vue ? Sans vue : le détail."""
    if document_view == NONE:
        return True
    if document_view == TOTAL:
        return can_see_total(ctx)
    return can_see_costs(ctx)


def _scope(model: type[BaseModel], name: str) -> str | None:
    extra = model.model_fields[name].json_schema_extra
    if isinstance(extra, dict):
        value = extra.get(MARK)
        return value if isinstance(value, str) else None
    return None


def marked_fields(model: type[BaseModel]) -> dict[str, str]:
    """Champs marqués d'un schéma, avec leur portée (`article` ou `total`)."""
    return {
        name: scope for name in model.model_fields if (scope := _scope(model, name)) is not None
    }


def mask[M](value: M, ctx: TenantContext) -> M:
    """Rend `value` sans ce que `ctx` ne doit pas lire : les champs marqués passent à `None`.

    Modifie les modèles en place et les rend, pour s'écrire `return mask(…, ctx)`.
    """
    articles = can_see_costs(ctx)
    if articles:
        return value
    _walk(value, hide_total=not can_see_total(ctx))
    return value


def _walk(value: Any, *, hide_total: bool) -> None:
    if isinstance(value, BaseModel):
        model = type(value)
        for name, scope in marked_fields(model).items():
            if scope == ARTICLE or hide_total:
                object.__setattr__(value, name, None)
        for name in model.model_fields:
            _walk(getattr(value, name), hide_total=hide_total)
    elif isinstance(value, dict):
        for item in value.values():
            _walk(item, hide_total=hide_total)
    elif isinstance(value, (list, tuple)):
        _walk_all(value, hide_total=hide_total)


def _walk_all(values: Iterable[Any], *, hide_total: bool) -> None:
    for item in values:
        _walk(item, hide_total=hide_total)


def redact_diff(diff: Any, ctx: TenantContext) -> Any:
    """Le `diff` d'une ligne du journal, sans les clés de coût pour qui n'a pas le droit."""
    if can_see_costs(ctx):
        return diff
    return _redact(diff)


def _redact(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: (None if key in AUDIT_COST_KEYS and value is not None else _redact(value))
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [_redact(item) for item in node]
    return node
