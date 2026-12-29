"""Routes HTTP du module Inventory. Aucune requête SQL ici.

Le journal n'expose ni `PATCH` ni `DELETE` : il est append-only, et la seule
correction possible est `POST /movements/{id}/reverse`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from fastapi.responses import JSONResponse

from app.core import costs, idempotency
from app.core.deps import TenantSession, client_ip, require_feature, require_permission
from app.core.idempotency import IdempotencyKey, OptionalIdempotencyKey
from app.core.repository import MAX_PAGE_SIZE
from app.modules.inventory import service
from app.modules.inventory.schemas import (
    CorrectionShortcuts,
    CostPendingPage,
    DeliveryCreate,
    DeliveryRead,
    LocationKind,
    LocationPage,
    LocationRead,
    LookalikeList,
    MovementCreate,
    MovementPage,
    MovementRead,
    MovementType,
    NewProductCreate,
    NewProductRead,
    ProductPriceUpdate,
    PurchaseCostCreate,
    PurchaseCostRead,
    ScannedProduct,
    StockFilter,
    StockPage,
    StockSort,
    StockSummary,
    TransferCreate,
    TransferPage,
    TransferRead,
)
from app.modules.products.schemas import ProductPriceRead

router = APIRouter(prefix="/inventory", tags=["inventory"])
#: « Changer les prix » garde son adresse, sous `/products` (ADR 0156).
prices_router = APIRouter(prefix="/products", tags=["products"])
PRICES_ENDPOINT = "POST /api/v1/products/{id}/prices"


@router.get("/stock", response_model=StockPage)
def list_stock(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    product_id: Annotated[list[UUID] | None, Query(max_length=MAX_PAGE_SIZE)] = None,
    stock_status: Annotated[StockFilter | None, Query(alias="status")] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    location: Annotated[LocationKind | None, Query()] = None,
    sort: Annotated[StockSort, Query()] = "status",
) -> StockPage:
    """Stock valorisé, article par article, ruptures en tête.

    C'est la vue « produits + stock » de l'ADR 0012 : elle appartient à Inventory,
    parce que Products n'a pas le droit de lire le stock. `product_id` se répète
    (au plus 100) pour lire le stock d'un lot d'articles ; un article sans aucun
    mouvement n'a pas de ligne. `status`, `category_id` et `search` filtrent la liste de
    l'écran Stock (ADR 0071) ; chaque ligne porte son prix de vente et son niveau.
    `location` donne la vue d'un lieu (ADR 0148) : au Magasin, tous les articles (l'écran
    Stock), ceux à sortir de la Réserve d'abord ; à la Réserve, ceux qu'elle contient ;
    avec `place_qty`, `place_status` et `place_level`, `status` et le tri se lisent sur
    le lieu. `sort=qty` classe par quantité, la plus grande d'abord.
    """
    items, total = service.get_stock(
        tenant.session,
        tenant.ctx,
        page=page,
        page_size=page_size,
        product_ids=product_id,
        status=stock_status,
        category_id=category_id,
        search=search,
        location=location,
        sort=sort,
    )
    return costs.mask(
        StockPage(items=items, page=page, page_size=page_size, total=total), tenant.ctx
    )


@router.get("/stock/correction-shortcuts", response_model=CorrectionShortcuts)
def correction_shortcuts(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
) -> CorrectionShortcuts:
    """5 articles à proposer sous la recherche de « Corriger le stock » (ADR 0151) :
    épuisés ou bientôt épuisés d'abord, sinon les derniers corrigés."""
    return costs.mask(service.correction_shortcuts(tenant.session, tenant.ctx), tenant.ctx)


@router.get("/stock/summary", response_model=StockSummary)
def stock_summary(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    location: Annotated[LocationKind | None, Query()] = None,
) -> StockSummary:
    """Nombre d'articles, valeur du stock au prix d'achat, bientôt épuisés et épuisés.

    `location` donne le résumé d'un lieu (ADR 0148) : ses articles, sa quantité et sa
    valeur. Avec un dépôt, `store_value` + `reserve_value` = la valeur totale (ADR 0155).
    La valeur d'un lieu est au gérant seul ; le total aussi à qui voit les bénéfices.
    """
    summary = service.stock_summary(tenant.session, tenant.ctx, location=location)
    if location is not None and not costs.can_see_costs(tenant.ctx):
        summary.stock_value = None
    return costs.mask(summary, tenant.ctx)


@router.get("/movements", response_model=MovementPage)
def list_movements(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    product_id: Annotated[UUID | None, Query()] = None,
    movement_type: Annotated[MovementType | None, Query(alias="type")] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
) -> MovementPage:
    """Journal des mouvements, filtrable par produit, type et période."""
    rows, total = service.list_movements(
        tenant.session,
        tenant.ctx,
        page=page,
        page_size=page_size,
        product_id=product_id,
        movement_type=movement_type,
        date_from=date_from,
        date_to=date_to,
    )
    return costs.mask(
        MovementPage(
            items=[MovementRead.model_validate(movement) for movement in rows],
            page=page,
            page_size=page_size,
            total=total,
        ),
        tenant.ctx,
    )


@router.post("/movements", response_model=MovementRead, status_code=status.HTTP_201_CREATED)
def record_movement(
    payload: MovementCreate,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:create"))],
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> MovementRead:
    """Enregistre un mouvement manuel : stock, audit et événement en une transaction.

    `Idempotency-Key` est facultatif. Fourni, il rend le rejeu inoffensif : un
    second envoi de la même saisie est refusé par l'index `inv_ref_idempotence`.
    """
    movement = service.record_movement(
        tenant.session,
        tenant.ctx,
        payload,
        idempotency_key=idempotency_key,
        ip_address=client_ip(request),
    )
    return costs.mask(MovementRead.model_validate(movement), tenant.ctx)


@router.get("/products/lookalikes", response_model=LookalikeList)
def find_lookalikes(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    name: Annotated[str | None, Query(max_length=200)] = None,
    barcode: Annotated[str | None, Query(max_length=200)] = None,
) -> LookalikeList:
    """Articles qui ressemblent à celui qu'on va créer (prompt 49 F3, ADR 0149).

    Même code-barres, ou même nom sans tenir compte des majuscules, des accents, des
    espaces ni de la ponctuation ; cinq au plus, avec leur stock par lieu. Toutes les
    offres. Rien ne change : « Nouvel article » prévient avant d'enregistrer.
    """
    return service.lookalikes(tenant.session, tenant.ctx, name=name, barcode=barcode)


@router.get("/products/by-barcode/{code}", response_model=ScannedProduct)
def find_product_by_code(
    code: Annotated[str, Path(max_length=200)],
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
) -> ScannedProduct:
    """L'article qui porte exactement ce code-barres (ou cette référence), avec son stock.

    Scan de l'écran « Recevoir une livraison » (ADR 0106). Espaces ignorés ; un UPC-A et
    son EAN-13 sont le même code ; une clé de contrôle fausse répond 422
    `invalid_barcode`. Rien : 404 `product_not_found`, `deleted_product` vrai si un
    article supprimé le portait.
    """
    return costs.mask(service.find_by_code(tenant.session, tenant.ctx, code), tenant.ctx)


@router.post("/products", response_model=NewProductRead, status_code=status.HTTP_201_CREATED)
def create_product_with_stock(
    payload: NewProductCreate,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("products:create"))],
    _stock: Annotated[TenantSession, Depends(require_permission("inventory:create"))],
) -> NewProductRead:
    """Crée un article et son stock d'ouverture dans la même transaction (ADR 0066).

    Sans référence ni code-barres, le serveur attribue `ART-0001` et un EAN-13 interne.
    Une quantité positive exige le prix d'achat, qui valorise le mouvement `initial`.
    """
    return costs.mask(
        service.create_product_with_stock(
            tenant.session, tenant.ctx, payload, ip_address=client_ip(request)
        ),
        tenant.ctx,
    )


#: Identifie l'écriture dans `idempotency_keys` : une livraison fait entrer du stock et
#: peut décaisser, rejouée après une coupure elle doublerait tout (ADR 0027, ADR 0071).
DELIVERY_ENDPOINT = "POST /api/v1/inventory/deliveries"


@router.post("/deliveries", response_model=DeliveryRead, status_code=status.HTTP_201_CREATED)
def receive_delivery(
    payload: DeliveryCreate,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:create"))],
    _debts: Annotated[TenantSession, Depends(require_permission("debts:create"))],
    idempotency_key: IdempotencyKey,
) -> Response:
    """Reçoit une livraison : stock, dette fournisseur et paiement, tout ou rien (ADR 0071).

    « Tout maintenant » paie le total, « Une partie » le montant donné, « Plus tard »
    rien : le reste devient une dette envers le fournisseur, payable avant `due_date`.
    """
    replay = idempotency.reserve(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        endpoint=DELIVERY_ENDPOINT,
        payload=payload,
    )
    if replay is not None:
        return idempotency.replay_response(replay)
    delivery = service.receive_delivery(
        tenant.session, tenant.ctx, payload, ip_address=client_ip(request)
    )
    return idempotency.completed(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        status_code=status.HTTP_201_CREATED,
        # Masquée avant d'être gardée : le rejeu ne rend pas plus que la première réponse.
        model=costs.mask(delivery, tenant.ctx),
    )


@router.post(
    "/movements/{movement_id}/reverse",
    response_model=MovementRead,
    status_code=status.HTTP_201_CREATED,
)
def reverse_movement(
    movement_id: UUID,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:update"))],
) -> MovementRead:
    """Annule un mouvement par son inverse. Réservé au gérant (ADR 0007).

    Renvoie le mouvement **inverse** créé, pas celui d'origine : ce dernier n'a pas
    changé, et ne changera jamais.
    """
    reversal = service.reverse_movement(
        tenant.session, tenant.ctx, movement_id, ip_address=client_ip(request)
    )
    return costs.mask(MovementRead.model_validate(reversal), tenant.ctx)


# ----------------------------------------------------- prix d'achat inconnu (ADR 0138)


@router.get("/cost-pending", response_model=CostPendingPage)
def list_cost_pending(
    tenant: Annotated[TenantSession, Depends(require_permission(costs.COSTS_READ))],
    _stock: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> CostPendingPage:
    """« À compléter » : les articles enregistrés sans prix d'achat, au gérant seul."""
    return service.list_cost_pending(tenant.session, tenant.ctx, page=page, page_size=page_size)


@router.post("/products/{product_id}/purchase-cost", response_model=PurchaseCostRead)
def give_purchase_cost(
    product_id: UUID,
    payload: PurchaseCostCreate,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission(costs.COSTS_READ))],
    _prices: Annotated[TenantSession, Depends(require_permission("prices:create"))],
) -> PurchaseCostRead:
    """« Renseigner le prix d'achat » : stock, coût moyen, ventes et retours passés
    valorisés en une transaction, audit critique et `cost.valued` (ADR 0138). Déjà fait :
    409 `cost_already_known`, avec le prix renseigné."""
    return costs.mask(
        service.give_purchase_cost(
            tenant.session, tenant.ctx, product_id, payload, ip_address=client_ip(request)
        ),
        tenant.ctx,
    )


@prices_router.post(
    "/{product_id}/prices", response_model=ProductPriceRead, status_code=status.HTTP_201_CREATED
)
def change_price(
    product_id: UUID,
    payload: ProductPriceUpdate,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("prices:create"))],
    idempotency_key: OptionalIdempotencyKey,
) -> Response:
    """Ferme le prix courant et en ouvre un nouveau, au même instant, sous audit.

    Un prix d'achat nouveau (`costs:read`) devient aussitôt le coût du stock en place, dans
    la même transaction (ADR 0156) ; les ventes déjà faites gardent leur coût. Avec
    `Idempotency-Key`, un rejeu rend la première réponse ; facultative, pour les écrans
    pas encore à jour.
    """
    if idempotency_key is not None:
        replay = idempotency.reserve(
            tenant.session,
            tenant.ctx,
            key=idempotency_key,
            endpoint=PRICES_ENDPOINT.replace("{id}", str(product_id)),
            payload=payload,
        )
        if replay is not None:
            return idempotency.replay_response(replay)
    price = costs.mask(
        service.change_price(
            tenant.session, tenant.ctx, product_id, payload, ip_address=client_ip(request)
        ),
        tenant.ctx,
    )
    if idempotency_key is None:
        return JSONResponse(status_code=201, content=price.model_dump(mode="json"))
    return idempotency.completed(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        status_code=status.HTTP_201_CREATED,
        model=price,
    )


# ------------------------------------------------------- lieux et transferts (ADR 0148)


@router.get("/locations", response_model=LocationPage)
def list_locations(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> LocationPage:
    """Les lieux de stock : le Magasin, et la Réserve si elle est activée."""
    return service.list_locations(tenant.session, tenant.ctx, page=page, page_size=page_size)


@router.post("/locations/reserve", response_model=LocationRead, status_code=status.HTTP_201_CREATED)
def activate_reserve(
    request: Request,
    response: Response,
    tenant: Annotated[TenantSession, Depends(require_permission("company:update"))],
    _plan: Annotated[None, Depends(require_feature("stock_locations"))],
) -> LocationRead:
    """« Activer la réserve » : gérant, offre Business. Déjà active : 200, rien de créé."""
    location, created = service.activate_reserve(
        tenant.session, tenant.ctx, ip_address=client_ip(request)
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return location


#: Identifie l'écriture dans `idempotency_keys` : rejoué après une coupure, un transfert
#: déplacerait deux fois (ADR 0027).
TRANSFER_ENDPOINT = "POST /api/v1/inventory/transfers"


@router.post("/transfers", response_model=TransferRead, status_code=status.HTTP_201_CREATED)
def transfer_stock(
    payload: TransferCreate,
    request: Request,
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:transfer"))],
    idempotency_key: IdempotencyKey,
) -> Response:
    """Transfère entre le Magasin et la Réserve, en une transaction, tout ou rien.

    Vers la Réserve : offre Business. De la Réserve vers le Magasin : toujours permis, même
    à une boutique repassée sur Pro. Pas assez au départ : 409
    `insufficient_stock_at_location`, rien d'écrit.
    """
    replay = idempotency.reserve(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        endpoint=TRANSFER_ENDPOINT,
        payload=payload,
    )
    if replay is not None:
        return idempotency.replay_response(replay)
    transfer = service.transfer_stock(
        tenant.session, tenant.ctx, payload, ip_address=client_ip(request)
    )
    return idempotency.completed(
        tenant.session,
        tenant.ctx,
        key=idempotency_key,
        status_code=status.HTTP_201_CREATED,
        model=transfer,
    )


@router.get("/transfers", response_model=TransferPage)
def list_transfers(
    tenant: Annotated[TenantSession, Depends(require_permission("inventory:read"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> TransferPage:
    """Historique des transferts : qui, quand, quoi, du plus récent au plus ancien."""
    return service.list_transfers(tenant.session, tenant.ctx, page=page, page_size=page_size)
