"""Règlement en plusieurs moyens (prompt 47, bloc M ; ADR 0141).

Ajouts seuls, rétrocompatibles (ADR 0083) : l'ancienne API ignore la table et la colonne.

- **`settlements`** : un règlement d'un client (`inflow`) ou d'un fournisseur (`outflow`)
  sur ses factures, fait d'une à quatre parts. Chaque part reste un vrai paiement ; le
  règlement les regroupe, et portera le numéro et le contenu du reçu (bloc R). RLS FORCE,
  aucun accès pour `coges_analytics`, aucun DELETE (privilèges par défaut, ADR 0004).
  `settlements_party_check` : exactement un client pour un encaissement, un fournisseur
  pour un paiement.
- **`payments.settlement_id`** : facultative, clé composite avec l'entreprise.
  `payments_settlement_guard` : la part a le sens de son règlement, et ne change jamais
  de règlement (posée à l'insertion seulement).

Descente : la colonne puis la table disparaissent ; les paiements restent, chacun pour
lui-même, comme avant.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANALYTICS_ROLE = "coges_analytics"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE settlements (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          company_id  uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
          direction   cash_direction NOT NULL,
          customer_id uuid,
          supplier_id uuid,
          created_by  uuid NOT NULL,
          created_at  timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT settlements_tenant_uq UNIQUE (company_id, id),
          CONSTRAINT settlements_customer_fk FOREIGN KEY (company_id, customer_id)
            REFERENCES customers (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT settlements_supplier_fk FOREIGN KEY (company_id, supplier_id)
            REFERENCES suppliers (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT settlements_creator_fk FOREIGN KEY (company_id, created_by)
            REFERENCES users (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT settlements_party_check CHECK (
            (direction = 'inflow' AND customer_id IS NOT NULL AND supplier_id IS NULL)
            OR (direction = 'outflow' AND supplier_id IS NOT NULL AND customer_id IS NULL)
          )
        )
        """
    )
    op.execute(
        "CREATE INDEX settlements_customer ON settlements (company_id, customer_id, created_at)"
    )
    op.execute(
        "CREATE INDEX settlements_supplier ON settlements (company_id, supplier_id, created_at)"
    )
    op.execute("ALTER TABLE settlements ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE settlements FORCE  ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY settlements_tenant ON settlements
          USING      (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
          WITH CHECK (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
        """
    )
    op.execute(f"REVOKE ALL ON settlements FROM {ANALYTICS_ROLE}")

    op.execute(
        """
        ALTER TABLE payments
          ADD COLUMN settlement_id uuid,
          ADD CONSTRAINT payments_settlement_fk FOREIGN KEY (company_id, settlement_id)
            REFERENCES settlements (company_id, id) ON DELETE RESTRICT
        """
    )
    op.execute(
        "CREATE INDEX payments_settlement ON payments (company_id, settlement_id) "
        "WHERE settlement_id IS NOT NULL"
    )
    op.execute(
        """
        CREATE FUNCTION payments_settlement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          settlement_direction cash_direction;
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            IF NEW.settlement_id IS DISTINCT FROM OLD.settlement_id THEN
              RAISE EXCEPTION 'a payment never changes settlement' USING ERRCODE = 'CG067';
            END IF;
            RETURN NEW;
          END IF;
          IF NEW.settlement_id IS NULL THEN
            RETURN NEW;
          END IF;
          SELECT direction INTO settlement_direction FROM settlements
           WHERE company_id = NEW.company_id AND id = NEW.settlement_id;
          IF settlement_direction IS DISTINCT FROM NEW.direction THEN
            RAISE EXCEPTION 'a payment has the direction of its settlement'
              USING ERRCODE = 'CG067';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER payments_settlement_guard BEFORE INSERT OR UPDATE ON payments "
        "FOR EACH ROW EXECUTE FUNCTION payments_settlement_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER payments_settlement_guard ON payments")
    op.execute("DROP FUNCTION payments_settlement_guard()")
    op.execute("DROP INDEX payments_settlement")
    op.execute("ALTER TABLE payments DROP CONSTRAINT payments_settlement_fk")
    op.execute("ALTER TABLE payments DROP COLUMN settlement_id")
    op.execute("DROP TABLE settlements")
