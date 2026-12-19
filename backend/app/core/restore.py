"""Remettre ce qu'on vient de supprimer (prompt 50, bloc E, ADR 0150).

Une catégorie, un client ou un fournisseur est supprimé **logiquement** (`deleted_at`) :
la ligne reste en base. « Annuler », dans les secondes qui suivent la suppression, la
remet par `POST /<ressource>/{id}/restore`, au même droit que la suppression. Le serveur
accepte pendant `RESTORE_WINDOW` après la suppression (bien plus que les 6 s du message :
un réseau lent ne doit pas faire perdre l'annulation), refuse au-delà, et refuse si le
nom ou le code a été repris entre-temps : l'index unique des lignes vivantes le dit.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.errors import BusinessRuleError

#: Délai pendant lequel une suppression se défait encore (ADR 0150).
RESTORE_WINDOW = timedelta(minutes=10)


class RestoreWindowClosedError(BusinessRuleError):
    code = "restore_window_closed"
    default_message = "La suppression date de plus de 10 minutes : elle ne s'annule plus."


class RestoreConflictError(BusinessRuleError):
    code = "restore_conflict"
    default_message = "Une autre fiche porte déjà ce nom ou ce code : rien n'a été remis."


def now() -> datetime:
    """Heure réelle, comme celle que pose la suppression (remplacée par les tests)."""
    return datetime.now(UTC)


def check_window(deleted_at: datetime, *, details: dict[str, Any]) -> None:
    """Refuse une annulation plus vieille que `RESTORE_WINDOW`."""
    if now() - deleted_at > RESTORE_WINDOW:
        raise RestoreWindowClosedError(details=details)


__all__ = [
    "RESTORE_WINDOW",
    "RestoreConflictError",
    "RestoreWindowClosedError",
    "check_window",
    "now",
]
