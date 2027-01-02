"""500 articles actifs en Pro (prompt 58, bloc T ; ADR 0162, 0165).

La limite annoncée par les CGU 1.2, en vigueur le 3 février 2027 : **ne pas déployer avant**.
Le mécanisme existe depuis la révision 0067 ; seule la valeur de Pro change. Business et
Premium restent sans limite (NULL). Une boutique déjà au-dessus garde tous ses articles :
`products_plan_limit` ne refuse qu'une nouvelle place.

Revision ID: 0070
Revises: 0069
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0070"
down_revision: str | None = "0069"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE plans SET max_products = 500 WHERE code = 'starter'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE plans SET max_products = NULL WHERE code = 'starter'
        """
    )
