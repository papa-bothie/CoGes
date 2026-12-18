"""Unités m², m³ et seau ; une unité qui se compte exige un stock entier (prompt 50, ADR 0150).

* `products_unit_check` gagne `m2`, `m3` et `seau` (ajout seul : l'ancien code continue
  d'écrire les huit unités d'avant).
* `products_guard_whole_unit` : passer un article à une unité qui se compte (pièce,
  carton, paquet, sac, bouteille, seau) est refusé (`CG073`) tant que son stock, total ou
  dans un lieu, n'est pas entier. La règle lit le stock d'Inventory, que Products ne peut
  pas appeler (sens des dépendances) : elle descend en base, comme l'ADR 0014. Rien de ce
  qui existe n'est réécrit.

Revision ID: 0060
Revises: 0059
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0060"
down_revision: str | None = "0059"
branch_labels = None
depends_on = None

_UNITS_BEFORE = ("piece", "kg", "litre", "carton", "metre", "paquet", "sac", "bouteille")
_UNITS_AFTER = (*_UNITS_BEFORE, "m2", "m3", "seau")
#: Copie de `app.core.units.WHOLE_UNITS` à la date de la révision (une révision ne lit
#: jamais le code de l'application, qui changera après elle).
_WHOLE_UNITS = ("piece", "carton", "paquet", "sac", "bouteille", "seau")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _unit_check(units: Sequence[str]) -> None:
    op.execute("ALTER TABLE products DROP CONSTRAINT products_unit_check")
    op.execute(
        f"ALTER TABLE products ADD CONSTRAINT products_unit_check "
        f"CHECK (unit IN ({_quoted(units)}))"
    )


def upgrade() -> None:
    _unit_check(_UNITS_AFTER)
    op.execute(
        f"""
        CREATE FUNCTION products_guard_whole_unit() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
           IF NEW.unit IN ({_quoted(_WHOLE_UNITS)}) AND (
                EXISTS (SELECT 1 FROM product_stock s
                        WHERE s.company_id = NEW.company_id
                          AND s.product_id = NEW.id
                          AND s.qty_on_hand <> trunc(s.qty_on_hand))
             OR EXISTS (SELECT 1 FROM product_location_stock l
                        WHERE l.company_id = NEW.company_id
                          AND l.product_id = NEW.id
                          AND l.qty_on_hand <> trunc(l.qty_on_hand))
           ) THEN
              RAISE EXCEPTION USING ERRCODE = 'CG073',
                MESSAGE = 'Le stock de cet article n''est pas un nombre entier.';
           END IF;
           RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER products_guard_whole_unit BEFORE UPDATE OF unit ON products
          FOR EACH ROW
          WHEN (OLD.unit IS DISTINCT FROM NEW.unit)
          EXECUTE FUNCTION products_guard_whole_unit()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER products_guard_whole_unit ON products")
    op.execute("DROP FUNCTION products_guard_whole_unit()")
    # Comme la révision 0015 : une unité qui disparaît redevient sa plus proche voisine.
    op.execute("ALTER TABLE products DISABLE TRIGGER USER")
    op.execute("ALTER TABLE products NO FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        UPDATE products SET unit = CASE unit WHEN 'seau' THEN 'piece' ELSE 'metre' END
        WHERE unit IN ('m2', 'm3', 'seau')
        """
    )
    op.execute("ALTER TABLE products FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE products ENABLE TRIGGER USER")
    _unit_check(_UNITS_BEFORE)
