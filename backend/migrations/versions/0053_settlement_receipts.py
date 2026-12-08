"""Reçu de règlement (prompt 47, bloc R ; ADR 0142).

Ajouts seuls, rétrocompatibles (ADR 0083).

- **`settlements.receipt_no`** (`RG-000001`, compteur `settlement_receipt` de
  `document_counters`, ADR 0021) et **`settlements.balance_after`** (ce que le client doit
  encore, toutes factures, juste après ce règlement) : posés à la création, jamais réécrits.
- **`settlement_lines`** : une ligne par facture réglée, montants **figés** au moment du
  règlement (montant, déjà payé avant, payé ce jour, reste). Un reçu réimprimé plus tard
  se lit ici, jamais dans les dettes, qui auront bougé. RLS FORCE, aucun DELETE.
- **`settlement_receipt_frozen`** (`CG068`) : les lignes ne changent jamais ; le numéro et
  le reste dû se posent une fois (encore vides), puis ne changent plus.

Descente : le compteur `settlement_receipt`, la table, les deux colonnes disparaissent ;
les règlements restent.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANALYTICS_ROLE = "coges_analytics"
DOCUMENT_TYPES_BEFORE = ("sale", "sale_return", "expense", "quote", "delivery_note")
DOCUMENT_TYPES_AFTER = (*DOCUMENT_TYPES_BEFORE, "settlement_receipt")


def upgrade() -> None:
    _document_types(DOCUMENT_TYPES_AFTER)
    op.execute(
        """
        ALTER TABLE settlements
          ADD COLUMN receipt_no text,
          ADD COLUMN balance_after numeric(14,2),
          ADD CONSTRAINT settlements_receipt_check CHECK (
            (receipt_no IS NULL AND balance_after IS NULL)
            OR (receipt_no IS NOT NULL AND balance_after IS NOT NULL AND balance_after >= 0)
          )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX settlements_receipt_uq ON settlements (company_id, receipt_no) "
        "WHERE receipt_no IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE settlement_lines (
          id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          company_id     uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
          settlement_id  uuid NOT NULL,
          debt_id        uuid NOT NULL,
          position       smallint NOT NULL CHECK (position >= 0),
          principal      numeric(14,2) NOT NULL CHECK (principal > 0),
          paid_before    numeric(14,2) NOT NULL CHECK (paid_before >= 0),
          paid_now       numeric(14,2) NOT NULL CHECK (paid_now > 0),
          balance_after  numeric(14,2) NOT NULL CHECK (balance_after >= 0),
          CONSTRAINT settlement_lines_tenant_uq UNIQUE (company_id, id),
          CONSTRAINT settlement_lines_debt_uq UNIQUE (settlement_id, debt_id),
          CONSTRAINT settlement_lines_settlement_fk FOREIGN KEY (company_id, settlement_id)
            REFERENCES settlements (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT settlement_lines_debt_fk FOREIGN KEY (company_id, debt_id)
            REFERENCES debts (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT settlement_lines_sum_check
            CHECK (balance_after = principal - paid_before - paid_now)
        )
        """
    )
    op.execute(
        "CREATE INDEX settlement_lines_settlement ON settlement_lines "
        "(company_id, settlement_id, position)"
    )
    op.execute("ALTER TABLE settlement_lines ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE settlement_lines FORCE  ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY settlement_lines_tenant ON settlement_lines
          USING      (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
          WITH CHECK (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
        """
    )
    op.execute(f"REVOKE ALL ON settlement_lines FROM {ANALYTICS_ROLE}")
    op.execute(
        """
        CREATE FUNCTION settlement_receipt_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME = 'settlement_lines' THEN
            RAISE EXCEPTION 'a receipt line never changes' USING ERRCODE = 'CG068';
          END IF;
          -- Posé une fois, dans la transaction de l'encaissement, puis figé.
          IF OLD.receipt_no IS NOT NULL
             AND (NEW.receipt_no IS DISTINCT FROM OLD.receipt_no
                  OR NEW.balance_after IS DISTINCT FROM OLD.balance_after) THEN
            RAISE EXCEPTION 'a receipt never changes' USING ERRCODE = 'CG068';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER settlement_lines_frozen BEFORE UPDATE ON settlement_lines "
        "FOR EACH ROW EXECUTE FUNCTION settlement_receipt_frozen()"
    )
    op.execute(
        "CREATE TRIGGER settlements_receipt_frozen BEFORE UPDATE ON settlements "
        "FOR EACH ROW EXECUTE FUNCTION settlement_receipt_frozen()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER settlements_receipt_frozen ON settlements")
    op.execute("DROP TRIGGER settlement_lines_frozen ON settlement_lines")
    op.execute("DROP FUNCTION settlement_receipt_frozen()")
    op.execute("DROP TABLE settlement_lines")
    op.execute("DROP INDEX settlements_receipt_uq")
    op.execute("ALTER TABLE settlements DROP CONSTRAINT settlements_receipt_check")
    op.execute("ALTER TABLE settlements DROP COLUMN balance_after")
    op.execute("ALTER TABLE settlements DROP COLUMN receipt_no")
    op.execute("ALTER TABLE document_counters NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM document_counters WHERE document_type = 'settlement_receipt'")
    op.execute("ALTER TABLE document_counters FORCE ROW LEVEL SECURITY")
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
