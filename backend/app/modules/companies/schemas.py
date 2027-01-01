"""Schémas du module Companies."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core import receipt_qr, vat

#: Réglages booléens connus ; absents, ils valent « activé » (ADR 0022, 0036).
BOOLEAN_SETTINGS = ("tax_enabled", "intelligence_enabled")
#: Seuil d'alerte appliqué à un produit suivi créé sans seuil (ADR 0054).
DEFAULT_REORDER_POINT = "default_reorder_point"
#: Même borne que `products.reorder_point` : `numeric(14,3)`.
_MAX_REORDER = Decimal("99999999999.999")
#: Taux de TVA appliqué à un article créé sans taux (ADR 0066, complément).
DEFAULT_TAX_RATE = "default_tax_rate"
#: Reçu ouvert par défaut après une vente (écran 24, ADR 0075) ; absent = petit ticket.
RECEIPT_FORMAT = "receipt_format"
RECEIPT_FORMATS = ("ticket", "a4")
#: Mode de TVA (ADR 0147) : « Pas de TVA », « pour tous », « clients entreprises ».
TAX_MODE = "tax_mode"


def _checked_tax_rate(value: Any) -> str | None:
    if value is None:
        return None
    # Chaîne décimale seulement, comme `products.default_tax_rate` (`numeric(6,4)`).
    if not isinstance(value, str):
        raise ValueError('Le taux par défaut s\'envoie en chaîne décimale, par exemple "0.18".')
    try:
        rate = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Taux par défaut illisible.") from exc
    exponent = rate.as_tuple().exponent
    if (
        not rate.is_finite()
        or rate < 0
        or rate >= 1
        or (isinstance(exponent, int) and exponent < -4)
    ):
        raise ValueError("Taux par défaut : de 0 à moins de 1, quatre décimales au plus.")
    return str(rate)


def _checked_reorder_point(value: Any) -> str | None:
    if value is None:
        return None
    # Chaîne décimale seulement : jamais de float pour une quantité (CLAUDE.md § 4).
    if not isinstance(value, str):
        raise ValueError('Le seuil par défaut s\'envoie en chaîne décimale, par exemple "5".')
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Seuil par défaut illisible.") from exc
    exponent = number.as_tuple().exponent
    if (
        not number.is_finite()
        or number < 0
        or number > _MAX_REORDER
        or (isinstance(exponent, int) and exponent < -3)
    ):
        raise ValueError("Seuil par défaut : un nombre positif, trois décimales au plus.")
    return str(number)


#: Coordonnées de la boutique (révision 0016) → longueur maximale, comme en base.
SHOP_FIELDS: dict[str, int] = {
    "address": 200,
    "phone": 30,
    "wave_number": 30,
    "ninea": 30,
    "rc": 40,
    "receipt_footer": 300,
    "email": 254,
}

#: Une adresse e-mail plausible, comme `companies_email_format` en base (ADR 0139).
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CompanyRead(BaseModel):
    """Vue publique de l'entreprise courante."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    name: str
    slug: str
    currency: str
    timezone: str
    settings: dict[str, Any]
    address: str | None
    phone: str | None
    wave_number: str | None
    ninea: str | None
    rc: str | None
    receipt_footer: str | None
    email: str | None
    created_at: datetime
    updated_at: datetime
    #: Date du logo présent, ou `None` sans logo (ADR 0111). Le front s'en sert pour
    #: savoir s'il lit l'image, et quand la relire.
    logo_updated_at: datetime | None = None


class CompanyLogoRead(BaseModel):
    """Logo enregistré, après ré-encodage (ADR 0111)."""

    model_config = ConfigDict(extra="forbid")

    width: int
    height: int
    updated_at: datetime


class CompanyUpdate(BaseModel):
    """Paramètres modifiables. Chaque modification est auditée en transactionnel."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    #: Remplace l'objet entier : l'appelant renvoie les clés qu'il ne modifie pas. Les
    #: réglages connus sont vérifiés ; les autres sont conservés tels quels.
    settings: dict[str, Any] | None = None
    #: Coordonnées imprimées sur le reçu. `null` ou une chaîne vide les efface.
    address: str | None = Field(default=None, max_length=SHOP_FIELDS["address"])
    phone: str | None = Field(default=None, max_length=SHOP_FIELDS["phone"])
    wave_number: str | None = Field(default=None, max_length=SHOP_FIELDS["wave_number"])
    ninea: str | None = Field(default=None, max_length=SHOP_FIELDS["ninea"])
    rc: str | None = Field(default=None, max_length=SHOP_FIELDS["rc"])
    receipt_footer: str | None = Field(default=None, max_length=SHOP_FIELDS["receipt_footer"])
    #: Imprimée en tête de la facture, du devis et du bon de livraison (ADR 0139).
    email: str | None = Field(default=None, max_length=SHOP_FIELDS["email"])

    @field_validator(*SHOP_FIELDS, mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        # Une ligne vide ne s'imprime pas : elle s'enregistre comme absente.
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("email")
    @classmethod
    def _plausible_email(cls, value: str | None) -> str | None:
        if value is not None and not EMAIL_PATTERN.match(value):
            raise ValueError("Adresse e-mail invalide : par exemple boutique@exemple.sn.")
        return value

    @model_validator(mode="after")
    def _check_settings(self) -> Self:
        if self.settings is None:
            return self
        for key in BOOLEAN_SETTINGS:
            if key in self.settings and not isinstance(self.settings[key], bool):
                raise ValueError(f"`{key}` doit valoir true ou false.")
        if RECEIPT_FORMAT in self.settings and self.settings[RECEIPT_FORMAT] not in (
            None,
            *RECEIPT_FORMATS,
        ):
            raise ValueError("`receipt_format` vaut « ticket » ou « a4 ».")
        if TAX_MODE in self.settings:
            mode = self.settings[TAX_MODE]
            if mode not in vat.TAX_MODES:
                raise ValueError("`tax_mode` vaut « none », « all » ou « business ».")
            # L'ancienne API ne lit que `tax_enabled` : « business » l'écrit à faux, pour
            # qu'un retour arrière ne taxe personne par erreur (révision 0057).
            self.settings["tax_enabled"] = mode == "all"
        if DEFAULT_TAX_RATE in self.settings:
            self.settings[DEFAULT_TAX_RATE] = _checked_tax_rate(self.settings[DEFAULT_TAX_RATE])
        if DEFAULT_REORDER_POINT in self.settings:
            self.settings[DEFAULT_REORDER_POINT] = _checked_reorder_point(
                self.settings[DEFAULT_REORDER_POINT]
            )
        if receipt_qr.SETTING in self.settings:
            # QR code du ticket (ADR 0151) : https seulement, numéro vérifié, phrase bornée.
            try:
                self.settings[receipt_qr.SETTING] = receipt_qr.check_setting(
                    self.settings[receipt_qr.SETTING]
                )
            except receipt_qr.QrSettingError as error:
                raise ValueError(str(error)) from error
        return self


class SupportAccessWindow(BaseModel):
    """Un accès support en cours : depuis quand, jusqu'à quand. Jamais qui."""

    model_config = ConfigDict(extra="forbid")

    started_at: datetime
    expires_at: datetime


class SupportAccessRead(BaseModel):
    """Le bandeau « Accès support actif » (ADR 0092) : `session` vide s'il n'y en a pas."""

    model_config = ConfigDict(extra="forbid")

    session: SupportAccessWindow | None


class RenewalBanner(BaseModel):
    """Le bandeau de relance de J-1 à J+2 (ADR 0133), calculé depuis `current_plan()` dans
    le fuseau de l'entreprise. Le front le montre au gérant, et aux autres à J+2."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["trial", "paid"]
    stage: Literal["eve", "due", "last"]
    ends_at: datetime
    #: Jour où la boutique sera mise en pause, au plus tôt (fuseau de l'entreprise).
    pause_on: date
    #: Jours d'ouverture qui restent avant la pause (1 la veille de la pause).
    days_left: int


class PlanSummary(BaseModel):
    """L'offre de la boutique, pour masquer ou verrouiller à l'écran (ADR 0132).

    `features` = droits **effectifs** : ceux de l'offre et les droits acquis.
    """

    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    status: Literal["trial", "active", "past_due", "suspended"]
    is_license: bool
    features: list[str]
    #: `None` hors de la fenêtre des relances (ADR 0133).
    renewal: RenewalBanner | None = None


class SubscriptionRead(PlanSummary):
    """« Mon abonnement » (gérant, `company:update`). Sans prix : ils viennent de la
    source partagée du front (`frontend/content/offres.json`), testée contre `plans`."""

    trial_ends_at: datetime | None
    current_period_end: datetime | None
    #: Plafond effectif : le plafond acquis s'il existe, sinon celui de l'offre.
    max_users: int | None
    active_users: int
    #: Limite effective d'articles actifs, exception comprise ; `None` : sans limite (ADR 0162).
    max_products: int | None
    active_products: int
    #: Droits acquis (accordés en plus de l'offre, par exemple l'import des boutiques
    #: d'avant les offres Pro et Business).
    extra_features: list[str]
