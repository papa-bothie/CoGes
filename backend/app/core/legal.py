"""Version des textes légaux en vigueur (prompt 36, ADR 0117).

Une seule valeur pour les deux textes du front (`frontend/content/legal/conditions.md` et
`confidentialite.md`) : la plus récente de leurs lignes `<!-- version: AAAA-MM-JJ -->`.
`tests/unit/test_legal_version.py` vérifie l'égalité, pour qu'un texte republié sans
changer cette constante fasse échouer la CI.

Changer cette valeur redemande l'acceptation aux **gérants** : `core/deps.py` refuse toute
route (sauf l'identité et l'acceptation) à un gérant dont la version acceptée diffère, comme
pour le mot de passe provisoire (ADR 0074). Le gérant accepte pour la boutique, qui est le
client du contrat : un employé n'est jamais bloqué (ADR 0153).
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Final

LEGAL_VERSION: Final = "2026-12-27"

#: Les seules routes ouvertes à un gérant qui n'a pas accepté la version courante.
LEGAL_ACCEPTANCE_PATHS: Final = frozenset({"/api/v1/auth/me", "/api/v1/auth/legal-acceptance"})


#: Droit réservé au rôle gérant, refusé à tout autre rôle (ADR 0099) : il dit qui l'est.
MANAGER_PERMISSION: Final = "company:update"


def acceptance_required(accepted_version: str | None, permissions: Collection[str]) -> bool:
    """Vrai tant qu'un gérant n'a pas accepté **la** version courante."""
    return MANAGER_PERMISSION in permissions and accepted_version != LEGAL_VERSION
