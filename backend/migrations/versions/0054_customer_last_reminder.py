"""Dernière relance d'un client (prompt 47, bloc A ; ADR 0143).

Ajouts seuls, rétrocompatibles (ADR 0083).

- **`customers.last_reminded_at`** et **`customers.last_reminded_by`** : la date de la
  dernière relance WhatsApp et la personne qui l'a ouverte, ensemble ou pas du tout. Posées
  quand on touche « Ouvrir WhatsApp » (CoGes ne sait pas si le message est parti) ; aucune
  tâche ne les lit, aucun rappel automatique n'en découle. Chaque relance est aussi au
  journal d'activité.

Descente : les deux colonnes disparaissent.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE customers
          ADD COLUMN last_reminded_at timestamptz,
          ADD COLUMN last_reminded_by uuid,
          ADD CONSTRAINT customers_reminder_by_fk FOREIGN KEY (company_id, last_reminded_by)
            REFERENCES users (company_id, id) ON DELETE RESTRICT,
          ADD CONSTRAINT customers_reminder_check CHECK (
            (last_reminded_at IS NULL) = (last_reminded_by IS NULL)
          )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE customers
          DROP CONSTRAINT IF EXISTS customers_reminder_check,
          DROP CONSTRAINT IF EXISTS customers_reminder_by_fk,
          DROP COLUMN IF EXISTS last_reminded_by,
          DROP COLUMN IF EXISTS last_reminded_at
        """
    )
