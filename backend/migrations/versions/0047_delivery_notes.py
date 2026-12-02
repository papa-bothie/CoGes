"""Bons de livraison (prompt 45, bloc L, ADR 0136).

Ajout seul, rétrocompatible (ADR 0083).

- **`delivery_notes`** : un bon vivant par vente confirmée (`delivery_notes_sale_uq`, index
  partiel hors bons annulés : un bon annulé se refait),
  numéroté `BL-000001` par `document_counters`. Un document, pas un mouvement : il ne
  touche ni au stock, ni à la caisse. Les lignes ne sont **pas** recopiées : ce sont
  celles de la vente, lues à l'affichage.
- Statuts : `to_deliver` → `in_transit` → `delivered` (date et nom du récepteur exigés),
  `cancelled` tant qu'il n'est pas livré. Livré ou annulé : figé (`delivery_notes_guard`,
  `CG064`). Créé seulement sur une vente confirmée (`CG063`).
- Prix masqués par défaut (`show_prices` faux).
- Permissions `deliveries:read|create|update` : vendeur les trois, comptable la lecture.
- RLS FORCE ; `coges_analytics` n'y a aucun accès.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANALYTICS_ROLE = "coges_analytics"
MANAGER_ROLE = "gerant"
SALESPERSON_ROLE = "vendeur"
ACCOUNTANT_ROLE = "comptable"

NEW_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("deliveries:read", "deliveries", "read"),
    ("deliveries:create", "deliveries", "create"),
    ("deliveries:update", "deliveries", "update"),
)
PERMISSION_GRANTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("deliveries:read", (SALESPERSON_ROLE, ACCOUNTANT_ROLE)),
    ("deliveries:create", (SALESPERSON_ROLE,)),
    ("deliveries:update", (SALESPERSON_ROLE,)),
)

DOCUMENT_TYPES_BEFORE = ("sale", "sale_return", "expense", "quote")
DOCUMENT_TYPES_AFTER = (*DOCUMENT_TYPES_BEFORE, "delivery_note")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE delivery_notes (
          id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          company_id      uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
          delivery_no     text NOT NULL,
          sale_id         uuid NOT NULL,
          address         text,
          district        text,
          landmark        text,
          recipient_name  text,
          recipient_phone text,
          courier         text,
          status          text NOT NULL DEFAULT 'to_deliver',
          delivered_at    timestamptz,
          note            text,
          show_prices     boolean NOT NULL DEFAULT false,
          created_by      uuid NOT NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          updated_at      timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT delivery_notes_tenant_uq UNIQUE (company_id, id),
          CONSTRAINT delivery_notes_no_uq UNIQUE (company_id, delivery_no),
          CONSTRAINT delivery_notes_sale_fk FOREIGN KEY (company_id, sale_id)
            REFERENCES sales (company_id, id),
          CONSTRAINT delivery_notes_created_by_fk FOREIGN KEY (company_id, created_by)
            REFERENCES users (company_id, id),
          CONSTRAINT delivery_notes_status_check CHECK (
            status IN ('to_deliver','in_transit','delivered','cancelled')
          ),
          CONSTRAINT delivery_notes_delivered_complete CHECK (
            status <> 'delivered'
            OR (delivered_at IS NOT NULL AND char_length(btrim(recipient_name)) >= 1)
          ),
          CONSTRAINT delivery_notes_lengths CHECK (
            char_length(address) <= 300 AND char_length(district) <= 120
            AND char_length(landmark) <= 300 AND char_length(recipient_name) <= 120
            AND char_length(recipient_phone) <= 32 AND char_length(courier) <= 120
            AND char_length(note) <= 1000
          )
        )
        """
    )
    # Un seul bon vivant par vente (L1) : un bon annulé laisse la place à un nouveau.
    op.execute(
        "CREATE UNIQUE INDEX delivery_notes_sale_uq ON delivery_notes (company_id, sale_id) "
        "WHERE status <> 'cancelled'"
    )
    op.execute(
        "CREATE INDEX delivery_notes_company_status "
        "ON delivery_notes (company_id, status, created_at DESC)"
    )
    op.execute(
        "CREATE TRIGGER delivery_notes_set_updated_at BEFORE UPDATE ON delivery_notes "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    # Un bon naît d'une vente confirmée ; livré ou annulé, il ne bouge plus.
    op.execute(
        """
        CREATE FUNCTION delivery_notes_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          sale_state text;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            SELECT status::text INTO sale_state FROM sales
             WHERE company_id = NEW.company_id AND id = NEW.sale_id;
            IF sale_state IS DISTINCT FROM 'confirmed' THEN
              RAISE EXCEPTION 'a delivery note needs a confirmed sale' USING ERRCODE = 'CG063';
            END IF;
            RETURN NEW;
          END IF;
          IF OLD.status IN ('delivered','cancelled') THEN
            RAISE EXCEPTION 'delivery note % is closed', OLD.delivery_no USING ERRCODE = 'CG064';
          END IF;
          IF NEW.sale_id <> OLD.sale_id OR NEW.delivery_no <> OLD.delivery_no THEN
            RAISE EXCEPTION 'sale and number never change' USING ERRCODE = 'CG064';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER delivery_notes_guard BEFORE INSERT OR UPDATE ON delivery_notes "
        "FOR EACH ROW EXECUTE FUNCTION delivery_notes_guard()"
    )
    op.execute("ALTER TABLE delivery_notes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE delivery_notes FORCE  ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY delivery_notes_tenant ON delivery_notes
          USING      (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
          WITH CHECK (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
        """
    )
    op.execute(f"REVOKE ALL ON delivery_notes FROM {ANALYTICS_ROLE}")
    _document_types(DOCUMENT_TYPES_AFTER)
    _add_permissions()


def downgrade() -> None:
    _drop_permissions()
    op.execute("ALTER TABLE document_counters NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM document_counters WHERE document_type = 'delivery_note'")
    op.execute("ALTER TABLE document_counters FORCE ROW LEVEL SECURITY")
    _document_types(DOCUMENT_TYPES_BEFORE)
    op.execute("DROP TABLE delivery_notes")
    op.execute("DROP FUNCTION IF EXISTS delivery_notes_guard()")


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


def _add_permissions() -> None:
    rows = ", ".join(
        f"('{code}', '{resource}', '{action}')" for code, resource, action in NEW_PERMISSIONS
    )
    op.execute(f"INSERT INTO permissions (code, resource, action) VALUES {rows}")
    op.execute("ALTER TABLE role_permissions NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE roles            NO FORCE ROW LEVEL SECURITY")
    for code, _, _ in NEW_PERMISSIONS:
        _grant_to_roles(code, (MANAGER_ROLE,))
    for code, roles in PERMISSION_GRANTS:
        _grant_to_roles(code, roles)
    op.execute("ALTER TABLE roles            FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE role_permissions FORCE ROW LEVEL SECURITY")


def _grant_to_roles(code: str, roles: tuple[str, ...]) -> None:
    names = ", ".join(f"'{role}'" for role in roles)
    op.execute(
        f"""
        INSERT INTO role_permissions (company_id, role_id, permission_id)
        SELECT r.company_id, r.id, p.id
          FROM roles r
          CROSS JOIN permissions p
         WHERE r.name IN ({names})
           AND r.is_system
           AND p.code = '{code}'
        ON CONFLICT DO NOTHING
        """
    )


def _drop_permissions() -> None:
    codes = ", ".join(f"'{code}'" for code, _, _ in NEW_PERMISSIONS)
    op.execute("ALTER TABLE role_permissions NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"DELETE FROM role_permissions "
        f"WHERE permission_id IN (SELECT id FROM permissions WHERE code IN ({codes}))"
    )
    op.execute("ALTER TABLE role_permissions FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM permissions WHERE code IN ({codes})")
