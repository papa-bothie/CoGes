"""Alerte « À sortir de la réserve » (prompt 49, lot F2, ADR 0148).

Un type de notification de plus, `stock_to_move` : le Magasin est au seuil magasin (à 0
sans seuil) alors que la Réserve en a. Distinct de « à commander » (`stock_low`) et de
« épuisé » (`stock_out`), qui regardent le total.

Revision ID: 0059
Revises: 0058
"""

from __future__ import annotations

from alembic import op

revision: str = "0059"
down_revision: str | None = "0058"
branch_labels = None
depends_on = None

_TYPES_BEFORE = (
    "'stock_low','stock_out','debt_due','sale_cancelled','forecast_alert',"
    "'insight_critical','login_failures','trial_ending','support_access','quote_expiring'"
)
_TYPES_AFTER = f"{_TYPES_BEFORE},'stock_to_move'"


def upgrade() -> None:
    _notification_types(_TYPES_AFTER)


def downgrade() -> None:
    # Comme la révision 0046 : les alertes d'un type qui disparaît partent avec lui,
    # sans quoi l'ancienne règle ne se reposerait pas.
    op.execute("ALTER TABLE notifications NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM notifications WHERE type = 'stock_to_move'")
    op.execute("ALTER TABLE notifications FORCE ROW LEVEL SECURITY")
    _notification_types(_TYPES_BEFORE)


def _notification_types(types: str) -> None:
    op.execute("ALTER TABLE notifications DROP CONSTRAINT notifications_type_check")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT notifications_type_check "
        f"CHECK (type IN ({types}))"
    )
