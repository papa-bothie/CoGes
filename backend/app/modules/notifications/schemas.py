"""Schémas du module Notifications."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field


class NotificationType(StrEnum):
    """Liste **fermée**, identique au `CHECK` de `notifications.type` (§ 8.8).

    Les deux dernières valeurs appartiennent à CoGes Intelligence (phase 09) ; elles
    figurent ici parce que le `CHECK` les porte déjà, et qu'une énumération qui
    diverge de la base est un 500 qui attend son heure.
    """

    STOCK_LOW = "stock_low"
    STOCK_OUT = "stock_out"
    DEBT_DUE = "debt_due"
    SALE_CANCELLED = "sale_cancelled"
    FORECAST_ALERT = "forecast_alert"
    INSIGHT_CRITICAL = "insight_critical"
    #: Échecs de connexion répétés sur un compte réel (ADR 0078, révision 0022).
    LOGIN_FAILURES = "login_failures"
    #: Fin d'essai proche, à J-7, J-3 et J-1 (ADR 0091, révision 0028).
    TRIAL_ENDING = "trial_ending"
    #: Accès support ouvert par l’équipe CoGes (ADR 0092, révision 0029).
    SUPPORT_ACCESS = "support_access"
    #: Devis envoyé qui expire dans 3 jours, une fois par devis (ADR 0136, révision 0046).
    QUOTE_EXPIRING = "quote_expiring"
    #: Le Magasin au seuil magasin (à 0 sans seuil), la Réserve en a (ADR 0148, 0059).
    STOCK_TO_MOVE = "stock_to_move"


class NotificationSeverity(StrEnum):
    """Gravité d'une alerte, **dérivée de son type** par le serveur (ADR 0059).

    Le front en tire la couleur d'un bandeau ; il ne la devine jamais lui-même.
    """

    WARNING = "warning"
    CRITICAL = "critical"


#: Ce qui bloque une vente ou signale un risque critique ; tout le reste demande attention.
CRITICAL_TYPES = frozenset({NotificationType.STOCK_OUT, NotificationType.INSIGHT_CRITICAL})


def severity_of(notification_type: str) -> NotificationSeverity:
    """Gravité d'un type d'alerte : `critical` pour une rupture ou un insight critique."""
    return (
        NotificationSeverity.CRITICAL
        if notification_type in CRITICAL_TYPES
        else NotificationSeverity.WARNING
    )


class NotificationRead(BaseModel):
    """Une alerte, telle que le fil la présente."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    type: NotificationType
    title: str
    body: str | None
    data: dict[str, Any]
    read_at: datetime | None
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def severity(self) -> NotificationSeverity:
        return severity_of(self.type)


class NotificationPage(BaseModel):
    """Page de fil d'alertes, les plus récentes d'abord."""

    model_config = ConfigDict(extra="forbid")

    items: list[NotificationRead]
    page: int
    page_size: int
    total: int


class NotificationUpdate(BaseModel):
    """Marquer comme lue, ou revenir en non lu.

    `read` est un booléen explicite plutôt qu'une action implicite : rendre une alerte
    à l'état non lu est un besoin réel — on ouvre par erreur, on veut y revenir.
    """

    model_config = ConfigDict(extra="forbid")

    read: bool


class UnreadCount(BaseModel):
    """Compteur de non-lus de l'utilisateur courant."""

    model_config = ConfigDict(extra="forbid")

    unread: int
    #: Dont les alertes graves (`critical`) : seules elles allument le badge de la cloche
    #: (maquette v2, ADR 0070).
    critical: int


# ------------------------------------------------------- Web Push (ADR 0120)


class PushConfig(BaseModel):
    """Ce dont le navigateur a besoin pour s'abonner. `null` : notifications indisponibles."""

    model_config = ConfigDict(extra="forbid")

    public_key: str | None


class PushKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p256dh: str = Field(min_length=80, max_length=100)
    auth: str = Field(min_length=16, max_length=32)


class PushSubscriptionCreate(BaseModel):
    """L'abonnement rendu par `PushManager.subscribe()`, plus un nom d'appareil lisible."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=12, max_length=2048)
    keys: PushKeys
    device_label: str | None = Field(default=None, max_length=120)


class PushSubscriptionRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=12, max_length=2048)


class PushSubscriptionRead(BaseModel):
    """Un appareil abonné, sans ses clés : elles ne repartent jamais vers le client."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    device_label: str | None
    created_at: datetime


class PushSubscriptionList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PushSubscriptionRead]
