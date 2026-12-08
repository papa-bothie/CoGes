"""Pièce de paiement fournisseur (prompt 47, bloc E ; ADR 0144).

Ajout seul, rétrocompatible (ADR 0083) : un nouveau type de compteur
`supplier_payment` dans `document_counters` (`PF-000001`, ADR 0021). La pièce réutilise
le mécanisme du reçu de règlement (révision 0053) : `settlements.receipt_no` et
`balance_after` (ce que la boutique doit encore au fournisseur), lignes figées dans
`settlement_lines`, gardées par `CG068`.

Descente : les numéros `PF-…` et leurs lignes sont effacés (les règlements et leurs
paiements restent), puis le compteur et son type disparaissent.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENT_TYPES_BEFORE = (
    "sale",
    "sale_return",
    "expense",
    "quote",
    "delivery_note",
    "settlement_receipt",
)
DOCUMENT_TYPES_AFTER = (*DOCUMENT_TYPES_BEFORE, "supplier_payment")


def upgrade() -> None:
    _document_types(DOCUMENT_TYPES_AFTER)


def downgrade() -> None:
    # Les pièces fournisseur sont figées (`CG068`) : la descente lève les gardes le temps
    # d'effacer ce que la révision suivante a seule écrit.
    for table in ("settlements", "settlement_lines", "document_counters"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE settlements DISABLE TRIGGER settlements_receipt_frozen")
    op.execute(
        "DELETE FROM settlement_lines WHERE settlement_id IN "
        "(SELECT id FROM settlements WHERE supplier_id IS NOT NULL)"
    )
    op.execute(
        """
        UPDATE settlements SET receipt_no = NULL, balance_after = NULL
         WHERE supplier_id IS NOT NULL
        """
    )
    op.execute("ALTER TABLE settlements ENABLE TRIGGER settlements_receipt_frozen")
    op.execute("DELETE FROM document_counters WHERE document_type = 'supplier_payment'")
    for table in ("settlements", "settlement_lines", "document_counters"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    _document_types(DOCUMENT_TYPES_BEFORE)


def _document_types(types: Sequence[str]) -> None:
    values = ",".join(f"'{value}'" for value in types)
    op.execute(
        "ALTER TABLE document_counters DROP CONSTRAINT IF EXISTS "
        "document_counters_document_type_check"
    )
    op.execute(
        "ALTER TABLE document_counters ADD CONSTRAINT document_counters_document_type_check "
        f"CHECK (document_type IN ({values}))"
    )
