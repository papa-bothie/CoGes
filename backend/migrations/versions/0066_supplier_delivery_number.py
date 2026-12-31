"""Numéro des livraisons fournisseur et export des achats (prompt 54, bloc A ; ADR 0161).

Ajouts seuls, rétrocompatibles (ADR 0083) : l'ancienne API ignore la colonne.

- **`debts.delivery_no`** (`LF-000001`, compteur `supplier_delivery`) : posé par la réception
  d'une livraison, vide sur toute autre dette. Unique par entreprise, fournisseur seulement.
- Les livraisons d'avant sont numérotées dans l'ordre des dates. Elles se reconnaissent à
  leurs entrées de stock (`ref_type = 'supplier_debt'`) ; une dette saisie à la main n'en a
  pas et reste sans numéro.
- `export_files.kind` admet `purchases`.

Descente : les numéros, leur compteur et les exports d'achats disparaissent.

Revision ID: 0066
Revises: 0065
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0066"
down_revision: str | None = "0065"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENT_TYPES_BEFORE = (
    "sale",
    "sale_return",
    "expense",
    "quote",
    "delivery_note",
    "settlement_receipt",
    "supplier_payment",
    "stock_count",
)
DOCUMENT_TYPES_AFTER = (*DOCUMENT_TYPES_BEFORE, "supplier_delivery")
EXPORT_KINDS_BEFORE = ("sales", "cash", "stock", "expenses", "debts")
EXPORT_KINDS_AFTER = (*EXPORT_KINDS_BEFORE, "purchases")

#: Lues ou écrites par la reprise : `FORCE` levé le temps de la migration.
_BACKFILL_TABLES = ("debts", "inventory_movements", "document_counters")

_NUMBER_DELIVERIES = """
WITH numbered AS (
   SELECT d.id, row_number() OVER (PARTITION BY d.company_id ORDER BY d.created_at, d.id) AS n
     FROM debts d
    WHERE d.party_type = 'supplier'
      AND EXISTS (SELECT 1 FROM inventory_movements m
                   WHERE m.company_id = d.company_id
                     AND m.ref_type = 'supplier_debt' AND m.ref_id = d.id)
)
UPDATE debts d
   SET delivery_no = 'LF-' || lpad(numbered.n::text, greatest(6, length(numbered.n::text)), '0')
  FROM numbered
 WHERE d.id = numbered.id
"""

_START_COUNTERS = """
INSERT INTO document_counters (company_id, document_type, next_value)
SELECT company_id, 'supplier_delivery', count(*) + 1
  FROM debts WHERE delivery_no IS NOT NULL GROUP BY company_id
"""


def upgrade() -> None:
    _check("document_counters", "document_type", DOCUMENT_TYPES_AFTER)
    _check("export_files", "kind", EXPORT_KINDS_AFTER)
    op.execute("ALTER TABLE debts ADD COLUMN delivery_no text")
    _force("NO FORCE", _BACKFILL_TABLES)
    # Numéroter n'est pas modifier la dette : `updated_at` garde sa date.
    op.execute("ALTER TABLE debts DISABLE TRIGGER debts_set_updated_at")
    op.execute(_NUMBER_DELIVERIES)
    op.execute("ALTER TABLE debts ENABLE TRIGGER debts_set_updated_at")
    op.execute(_START_COUNTERS)
    _force("FORCE", _BACKFILL_TABLES)
    op.execute(
        "ALTER TABLE debts ADD CONSTRAINT debts_delivery_no_supplier "
        "CHECK (delivery_no IS NULL OR party_type = 'supplier')"
    )
    op.execute(
        "CREATE UNIQUE INDEX debts_delivery_no_uq ON debts (company_id, delivery_no) "
        "WHERE delivery_no IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX debts_delivery_no_uq")
    op.execute("ALTER TABLE debts DROP CONSTRAINT debts_delivery_no_supplier")
    op.execute("ALTER TABLE debts DROP COLUMN delivery_no")
    _force("NO FORCE", ("document_counters", "export_files"))
    op.execute("DELETE FROM document_counters WHERE document_type = 'supplier_delivery'")
    op.execute("DELETE FROM export_files WHERE kind = 'purchases'")
    _force("FORCE", ("document_counters", "export_files"))
    _check("export_files", "kind", EXPORT_KINDS_BEFORE)
    _check("document_counters", "document_type", DOCUMENT_TYPES_BEFORE)


def _force(mode: str, tables: Sequence[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} {mode} ROW LEVEL SECURITY")


def _check(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ",".join(f"'{value}'" for value in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_{column}_check")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_check CHECK ({column} IN ({allowed}))"
    )
