"""Schémas du module Products.

Les montants sont des `Decimal` en Python et des **chaînes** en JSON : les types
annotés de `app/core/money.py` s'en chargent. Aucun flottant ne traverse l'API.

`ProductRead` expose le prix courant, qui n'est pas une colonne de `products` mais
une **jointure** sur l'intervalle ouvert de `product_prices`. C'est ce que la
caisse et le catalogue affichent ; le stocker sur la fiche serait interdit.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.config import get_settings
from app.core.costs import ARTICLE_COST
from app.core.money import Amount, Quantity, Rate, UnitCost
from app.core.validation import reject_explicit_nulls

if TYPE_CHECKING:  # pragma: no cover - uniquement pour le typage
    from app.modules.products.models import Product, ProductPrice

NAME_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 500
SKU_MAX_LENGTH = 64
BARCODE_MAX_LENGTH = 64

#: Les valeurs du `CHECK (unit IN (...))` : les 6 du § 8.3, le sac et la bouteille
#: (révision 0015, ADR 0066), le m², le m³ et le seau (révision 0060, ADR 0150).
type ProductUnit = Literal[
    "piece", "kg", "litre", "carton", "metre", "m2", "m3", "paquet", "sac", "bouteille", "seau"
]

type ProductName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)
]


def _blank_to_none(value: object) -> object:
    """Description vide ou faite d'espaces : rien (ADR 0108)."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


#: Espaces de début et de fin retirés ; vide = `None`.
type Description = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=DESCRIPTION_MAX_LENGTH)]
    | None,
    BeforeValidator(_blank_to_none),
]
#: Le SKU est mis en majuscules : `products_sku_uq` est sensible à la casse, et
#: « riz-25 » puis « RIZ-25 » désigneraient deux produits pour le même article.
type Sku = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=1, max_length=SKU_MAX_LENGTH
    ),
]
type Barcode = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=BARCODE_MAX_LENGTH)
]

# Les bornes des `CHECK` du § 8.3, portées par le schéma : une valeur hors bornes
# sort en 422 avec le champ fautif, au lieu d'un 500 sur violation de contrainte.
# La base reste l'autorité — elle tient même si un jour un appel contourne l'API.
type TaxRate = Annotated[Rate, Field(ge=Decimal("0"), lt=Decimal("1"))]
type SellingPrice = Annotated[Amount, Field(gt=Decimal("0"))]
type CostPrice = Annotated[UnitCost, Field(ge=Decimal("0"))]
type ReorderPoint = Annotated[Quantity, Field(ge=Decimal("0"))]


class ProductPhoto(BaseModel):
    """Où lire la photo chez Cloudinary (ADR 0121). Jamais de secret : une image publique.

    Le navigateur compose l'adresse `https://res.cloudinary.com/<cloud_name>/image/upload/
    <transformation>/v<version>/<public_id>` et choisit sa taille. `null` partout quand
    les photos ne sont pas configurées : l'article garde son carré coloré.
    """

    model_config = ConfigDict(extra="forbid")

    cloud_name: str
    public_id: str
    version: int
    width: int
    height: int


class PhotoConfig(BaseModel):
    """Les photos sont-elles disponibles ? Sans compte Cloudinary : non, sans erreur."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


def photo_of(product: Product) -> ProductPhoto | None:
    """La photo de l'article, si elle existe et si le compte est configuré."""
    cloud_name = get_settings().cloudinary_cloud_name
    if (
        cloud_name is None
        or product.photo_public_id is None
        or product.photo_version is None
        or product.photo_width is None
        or product.photo_height is None
    ):
        return None
    return ProductPhoto(
        cloud_name=cloud_name,
        public_id=product.photo_public_id,
        version=product.photo_version,
        width=product.photo_width,
        height=product.photo_height,
    )


class ProductRead(BaseModel):
    """Fiche produit, augmentée de son prix courant."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    category_id: UUID | None
    sku: str
    barcode: str | None
    name: str
    description: str | None
    unit: ProductUnit
    is_stock_tracked: bool
    default_tax_rate: TaxRate
    #: « Exonéré de TVA » (ADR 0147).
    tax_exempt: bool = False
    reorder_point: ReorderPoint | None
    #: Seuil Magasin (ADR 0148), `null` sans alerte Magasin.
    store_reorder_point: ReorderPoint | None = None
    is_active: bool
    created_at: datetime
    #: Intervalle ouvert de `product_prices`. `null` signale un produit non tarifé,
    #: donc non vendable — un cas que la création rend impossible.
    unit_price: SellingPrice | None
    #: Prix d'achat : au gérant seul (ADR 0137).
    cost_price: Annotated[CostPrice | None, ARTICLE_COST]
    #: Photo de l'article (ADR 0121), `null` sans photo.
    photo: ProductPhoto | None = None

    @classmethod
    def build(cls, product: Product, price: ProductPrice | None) -> ProductRead:
        """Assemble la fiche et son prix courant en une seule vue."""
        return cls(
            id=product.id,
            category_id=product.category_id,
            sku=product.sku,
            barcode=product.barcode,
            name=product.name,
            description=product.description,
            unit=product.unit,
            is_stock_tracked=product.is_stock_tracked,
            default_tax_rate=product.default_tax_rate,
            tax_exempt=product.tax_exempt,
            reorder_point=product.reorder_point,
            store_reorder_point=product.store_reorder_point,
            is_active=product.is_active,
            created_at=product.created_at,
            unit_price=None if price is None else price.unit_price,
            cost_price=None if price is None else price.cost_price,
            photo=photo_of(product),
        )


class ProductSummary(BaseModel):
    """Ce qu'un autre module a le droit de savoir d'un produit.

    Inventory s'en sert pour la vue « produits + stock » (ADR 0012) : il lit
    **ceci**, jamais le modèle `Product`. Pas de prix ici — le stock et le prix
    sont deux faits datés distincts.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    sku: str
    #: Lu par l'écran de livraison après un scan (ADR 0106).
    barcode: str | None = None
    name: str
    #: Ce qui distingue deux articles de même nom, à l'écran (ADR 0108).
    description: str | None = None
    category_id: UUID | None
    unit: ProductUnit
    is_stock_tracked: bool
    #: Taux **par défaut**, valeur de saisie. Sales le fige sur sa ligne à la
    #: confirmation et ne le relit jamais ensuite (§ 4.5).
    default_tax_rate: TaxRate
    #: Un 0 % voulu : jamais remplacé par le taux de la boutique (ADR 0147).
    tax_exempt: bool = False
    reorder_point: ReorderPoint | None
    #: Seuil Magasin (ADR 0148).
    store_reorder_point: ReorderPoint | None = None
    #: Photo (ADR 0121) : la liste du Stock la montre en vignette.
    photo: ProductPhoto | None = None


class ProductCreate(BaseModel):
    """Création d'un produit **et** de son premier intervalle de prix.

    `unit_price` est obligatoire : un produit sans prix n'est pas vendable, et
    Sales n'aurait rien à figer sur sa ligne (ADR 0011).
    """

    model_config = ConfigDict(extra="forbid")

    #: Omis : le serveur attribue `ART-0001`… (ADR 0066).
    sku: Sku | None = None
    name: ProductName
    description: Description = None
    unit: ProductUnit = "piece"
    barcode: Barcode | None = None
    category_id: UUID | None = None
    is_stock_tracked: bool = True
    #: Omis ou nul : le taux par défaut de l'entreprise, 0 sans réglage (ADR 0066).
    default_tax_rate: TaxRate | None = None
    #: « Exonéré de TVA » (ADR 0147).
    tax_exempt: bool = False
    reorder_point: ReorderPoint | None = None
    #: Seuil Magasin, facultatif (ADR 0148).
    store_reorder_point: ReorderPoint | None = None
    unit_price: SellingPrice
    cost_price: CostPrice | None = None
    # `barcode` omis : le serveur génère un EAN-13 interne (préfixe 2, ADR 0066). Un code
    # fabricant scanné reste prioritaire.


class ProductUpdate(BaseModel):
    """Modification de la fiche. **Jamais** du prix : il a son propre endpoint."""

    model_config = ConfigDict(extra="forbid")

    sku: Sku | None = None
    name: ProductName | None = None
    #: `null` ou vide efface la description.
    description: Description = None
    unit: ProductUnit | None = None
    barcode: Barcode | None = None
    category_id: UUID | None = None
    is_stock_tracked: bool | None = None
    default_tax_rate: TaxRate | None = None
    tax_exempt: bool | None = None
    reorder_point: ReorderPoint | None = None
    #: `null` retire le seuil Magasin (ADR 0148).
    store_reorder_point: ReorderPoint | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _no_null_on_required_fields(self) -> Self:
        reject_explicit_nulls(
            self,
            (
                "sku",
                "name",
                "unit",
                "is_stock_tracked",
                "default_tax_rate",
                "tax_exempt",
                "is_active",
            ),
        )
        return self


class ProductPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ProductRead]
    page: int
    page_size: int
    total: int


class ProductPriceRead(BaseModel):
    """Un intervalle de tarification. `valid_to = null` : c'est le prix courant."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    product_id: UUID
    unit_price: SellingPrice
    #: Au gérant seul (ADR 0137).
    cost_price: Annotated[CostPrice | None, ARTICLE_COST]
    valid_from: datetime
    valid_to: datetime | None
    created_by: UUID | None


class ProductPriceCreate(BaseModel):
    """Nouveau prix. L'intervalle courant est fermé au même instant."""

    model_config = ConfigDict(extra="forbid")

    unit_price: SellingPrice
    cost_price: CostPrice | None = None


class ProductPricePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ProductPriceRead]
    page: int
    page_size: int
    total: int


class CurrentPrice(BaseModel):
    """Prix courant, tel que les autres modules le reçoivent de la façade.

    Sales et Inventory lisent **ceci**, jamais le modèle `ProductPrice` : un module
    n'importe pas les modèles d'un autre (décision 01).
    """

    model_config = ConfigDict(extra="forbid")

    #: Identifiant de l'intervalle de `product_prices`. C'est lui que la ligne de
    #: vente conserve : une vente reste rattachable au tarif qui s'appliquait,
    #: même après plusieurs changements de prix (§ 5.1 étape 3).
    price_id: UUID
    product_id: UUID
    unit_price: SellingPrice
    cost_price: CostPrice | None
    valid_from: datetime


class CategoryCount(BaseModel):
    """Nombre d'articles vivants d'un rayon."""

    model_config = ConfigDict(extra="forbid")

    category_id: UUID
    product_count: int


class CategoryCounts(BaseModel):
    """Articles par rayon (écran 12 « Rayons », ADR 0071). Un rayon vide est absent."""

    model_config = ConfigDict(extra="forbid")

    items: list[CategoryCount]
