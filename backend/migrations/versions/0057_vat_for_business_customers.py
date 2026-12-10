"""TVA ajoutée pour les clients entreprises (prompt 48, bloc V, ADR 0147).

Ajouts seuls, rétrocompatibles (ADR 0083) :

- `customers.vat_liable` (faux), `customers.ninea`, `customers.trade_register` : la case
  « Facturer avec TVA (client entreprise) » et les deux numéros du client ;
- `products.tax_exempt` (faux) : « Exonéré de TVA ». En mode « clients entreprises », un
  article à 0 % qui n'est pas exonéré prend le taux par défaut de la boutique ;
- `sales.with_vat`, `quotes.with_vat` : la vente (le devis) est « Avec TVA ». `NULL` pour tout
  ce qui existe et pour les modes « Pas de TVA » et « TVA pour tous » ; figé dès la
  confirmation (`sales_with_vat_frozen`, `CG069`) ;
- `sale_items.tax_whole_franc`, `quote_lines.tax_whole_franc` (faux) : la TVA de la ligne est
  arrondie **au franc** (choix du propriétaire) ; les colonnes calculées `tax_amount` et
  `line_total` prennent `round(…, 0)` pour ces lignes et gardent `round(…, 2)` pour toutes les
  autres : aucune ligne existante ne change de valeur (expression changée en place,
  PostgreSQL ≥ 17) ;
- `companies.settings.tax_mode` (`none` | `all` | `business`) écrit d'après `tax_enabled`
  (absent = activé, ADR 0022) : rien ne change pour une boutique existante.

L'ancienne API ignore les colonnes nouvelles et lit `tax_enabled`, tenu à jour par le service
(`business` l'écrit à faux : en retour arrière, personne n'est taxé par erreur).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NET = "round(((qty * unit_price) - discount), 2)"
_TAX_OLD = "round(((((qty * unit_price) - discount)) * tax_rate), 2)"
_TAX_NEW = (
    "round(((((qty * unit_price) - discount)) * tax_rate), "
    "CASE WHEN tax_whole_franc THEN 0 ELSE 2 END)"
)


def _expressions(table: str, tax: str) -> None:
    op.execute(f"ALTER TABLE {table} ALTER COLUMN tax_amount SET EXPRESSION AS ({tax})")
    op.execute(f"ALTER TABLE {table} ALTER COLUMN line_total SET EXPRESSION AS ({_NET} + {tax})")


_FREEZE = """
CREATE FUNCTION sales_with_vat_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
   IF OLD.status <> 'draft' AND NEW.with_vat IS DISTINCT FROM OLD.with_vat THEN
      RAISE EXCEPTION 'Vente % : « Avec TVA » est figé après confirmation', OLD.id
         USING ERRCODE = 'CG069';
   END IF;
   RETURN NEW;
END $$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE customers ADD COLUMN vat_liable boolean NOT NULL DEFAULT false")
    op.execute(
        "ALTER TABLE customers ADD COLUMN ninea text "
        "CONSTRAINT customers_ninea_len CHECK (char_length(ninea) BETWEEN 1 AND 30)"
    )
    op.execute(
        "ALTER TABLE customers ADD COLUMN trade_register text "
        "CONSTRAINT customers_trade_register_len "
        "CHECK (char_length(trade_register) BETWEEN 1 AND 40)"
    )
    op.execute("ALTER TABLE products ADD COLUMN tax_exempt boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE sales ADD COLUMN with_vat boolean")
    op.execute("ALTER TABLE quotes ADD COLUMN with_vat boolean")
    for table in ("sale_items", "quote_lines"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN tax_whole_franc boolean NOT NULL DEFAULT false")
        _expressions(table, _TAX_NEW)

    op.execute(_FREEZE)
    op.execute(
        "CREATE TRIGGER sales_with_vat_frozen BEFORE UPDATE OF with_vat ON sales "
        "FOR EACH ROW EXECUTE FUNCTION sales_with_vat_frozen()"
    )

    # Le mode reprend l'interrupteur : absent ou vrai ⇒ « all », faux ⇒ « none ».
    op.execute("ALTER TABLE companies NO FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        UPDATE companies SET settings = settings || jsonb_build_object(
           'tax_mode',
           CASE WHEN coalesce((settings->>'tax_enabled')::boolean, true) THEN 'all' ELSE 'none' END)
         WHERE NOT settings ? 'tax_mode'
        """
    )
    op.execute("ALTER TABLE companies FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("ALTER TABLE companies NO FORCE ROW LEVEL SECURITY")
    # `business` avait déjà `tax_enabled = false` : l'ancienne API ne taxe personne.
    op.execute("UPDATE companies SET settings = settings - 'tax_mode' WHERE settings ? 'tax_mode'")
    op.execute("ALTER TABLE companies FORCE ROW LEVEL SECURITY")

    op.execute("DROP TRIGGER IF EXISTS sales_with_vat_frozen ON sales")
    op.execute("DROP FUNCTION IF EXISTS sales_with_vat_frozen()")
    for table in ("sale_items", "quote_lines"):
        # Les lignes arrondies au franc reprennent l'arrondi au centime : leur TVA peut
        # bouger de moins d'un franc. Le retour arrière n'efface aucune vente.
        _expressions(table, _TAX_OLD)
        op.execute(f"ALTER TABLE {table} DROP COLUMN tax_whole_franc")
    op.execute("ALTER TABLE quotes DROP COLUMN with_vat")
    op.execute("ALTER TABLE sales DROP COLUMN with_vat")
    op.execute("ALTER TABLE products DROP COLUMN tax_exempt")
    op.execute("ALTER TABLE customers DROP COLUMN trade_register")
    op.execute("ALTER TABLE customers DROP COLUMN ninea")
    op.execute("ALTER TABLE customers DROP COLUMN vat_liable")
