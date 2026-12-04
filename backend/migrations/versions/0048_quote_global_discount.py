"""Remise globale d'un devis (retouches du lot 45, ADR 0136).

Ajout seul, rétrocompatible (ADR 0083).

- **`quotes.global_discount_amount`** (montant) **ou** **`quotes.global_discount_rate`**
  (taux, 0,1 = 10 %), jamais les deux (`quotes_global_discount_one`). Aucune des deux : pas
  de remise globale. Le taux est relu à chaque calcul, au franc près : si une ligne change,
  la remise suit le pourcentage choisi.
- La remise porte sur le hors-taxe des lignes après leurs remises ; elle est répartie au
  prorata des lignes par le service (`quotes/discount.py`), à l'affichage comme à la
  transformation en vente. Elle n'existe que sur le devis : la vente n'a pas de remise
  globale, elle reçoit des remises de ligne.
- Les privilèges de table de `coges_app` couvrent les nouvelles colonnes.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE quotes
          ADD COLUMN global_discount_amount numeric(14,2),
          ADD COLUMN global_discount_rate numeric(6,4),
          ADD CONSTRAINT quotes_global_discount_one CHECK (
            global_discount_amount IS NULL OR global_discount_rate IS NULL
          ),
          ADD CONSTRAINT quotes_global_discount_bounds CHECK (
            (global_discount_amount IS NULL OR global_discount_amount >= 0)
            AND (global_discount_rate IS NULL
                 OR (global_discount_rate >= 0 AND global_discount_rate <= 1))
          )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE quotes
          DROP CONSTRAINT quotes_global_discount_bounds,
          DROP CONSTRAINT quotes_global_discount_one,
          DROP COLUMN global_discount_rate,
          DROP COLUMN global_discount_amount
        """
    )
