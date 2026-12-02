"""Devis (prompt 45, bloc D, ADR 0136).

Ajout seul, rétrocompatible (ADR 0083) : le code déjà en production ignore les tables et
la colonne nouvelles, et n'écrit jamais `sales.quote_id`.

- **`quotes`** : un devis, numéroté `DEV-000001` par `document_counters` (sans trou, ni
  réemploi). Client existant (`customer_id`) **ou** client rapide (nom + téléphone) :
  la fiche client n'est créée qu'à la transformation. Validité de 1 à 365 jours.
  Statuts : `draft`, `sent`, `negotiating`, `accepted`, `refused`, `expired`,
  `converted`. `converted` ⇔ `sale_id` renseigné, et le devis est alors verrouillé
  (`quotes_guard`, `CG061`).
- **`quote_lines`** : article du catalogue, libellé et unité figés, quantité, prix,
  remise de ligne, taux figé ; montants en colonnes générées, comme `sale_items`. Pas de
  DELETE pour `coges_app` (T36 inchangé) : une ligne remplacée est **retirée**
  (`removed_at`). Lignes figées hors des statuts modifiables (`CG062`).
- **`sales.quote_id`** : le brouillon ouvert par « Transformer en vente ». Une seule vente
  non annulée par devis (`sales_quote_live_uq`). À la confirmation, dans la même
  transaction, `sale_confirm_converts_quote` passe le devis en `converted` avec le lien
  vers la vente, ou refuse (`CG060`) s'il n'est plus transformable.
  `sales.pending_customer_name|phone` : le client rapide du devis, en attente sur le
  brouillon ; la fiche client n'est créée qu'à la confirmation.
- Permissions `quotes:read|create|update|convert` (verbe `convert` ajouté au vocabulaire),
  type d'alerte `quote_expiring`, droit d'offre `quotes` pour Business et Premium.
- RLS FORCE sur les deux tables ; `coges_analytics` n'y a aucun accès.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANALYTICS_ROLE = "coges_analytics"
TENANT_TABLES = ("quotes", "quote_lines")

MANAGER_ROLE = "gerant"
SALESPERSON_ROLE = "vendeur"
ACCOUNTANT_ROLE = "comptable"

#: Verbes de `permissions.action` avant cette révision (0009 a ajouté `write_off`).
ACTIONS_BEFORE = (
    "read",
    "create",
    "update",
    "delete",
    "confirm",
    "cancel",
    "export",
    "write_off",
)
ACTIONS_AFTER = (*ACTIONS_BEFORE, "convert")

NEW_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("quotes:read", "quotes", "read"),
    ("quotes:create", "quotes", "create"),
    ("quotes:update", "quotes", "update"),
    ("quotes:convert", "quotes", "convert"),
)
#: Le vendeur fait les devis et les transforme ; le comptable les lit (ADR 0136).
PERMISSION_GRANTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("quotes:read", (SALESPERSON_ROLE, ACCOUNTANT_ROLE)),
    ("quotes:create", (SALESPERSON_ROLE,)),
    ("quotes:update", (SALESPERSON_ROLE,)),
    ("quotes:convert", (SALESPERSON_ROLE,)),
)

_TYPES_BEFORE = (
    "'stock_low','stock_out','debt_due','sale_cancelled','forecast_alert',"
    "'insight_critical','login_failures','trial_ending','support_access'"
)
_TYPES_AFTER = f"{_TYPES_BEFORE},'quote_expiring'"

DOCUMENT_TYPES_BEFORE = ("sale", "sale_return", "expense")
DOCUMENT_TYPES_AFTER = (*DOCUMENT_TYPES_BEFORE, "quote")

#: Offres qui donnent les devis (ADR 0136) : Business et Premium, jamais Pro.
QUOTE_PLANS = ("business", "premium")
FEATURE = "quotes"


def upgrade() -> None:
    _quotes()
    _quote_lines()
    for table in TENANT_TABLES:
        _rls(table)
    _sales_quote_link()
    _document_types(DOCUMENT_TYPES_AFTER)
    _notification_types(_TYPES_AFTER)
    _action_check(ACTIONS_AFTER)
    _add_permissions()
    _plan_feature(add=True)


def downgrade() -> None:
    _plan_feature(add=False)
    _drop_permissions()
    _action_check(ACTIONS_BEFORE)
    # Comme la révision 0029 : les alertes et les compteurs d'un type qui disparaît
    # partent avec les devis, sans quoi l'ancienne règle ne se reposerait pas (une
    # révision plus ancienne la revalide en descendant).
    for table in ("notifications", "document_counters"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM notifications WHERE type = 'quote_expiring'")
    op.execute("DELETE FROM document_counters WHERE document_type = 'quote'")
    for table in ("notifications", "document_counters"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    _notification_types(_TYPES_BEFORE)
    _document_types(DOCUMENT_TYPES_BEFORE)
    op.execute("DROP TRIGGER IF EXISTS sale_confirm_converts_quote ON sales")
    op.execute("DROP FUNCTION IF EXISTS sale_confirm_converts_quote()")
    op.execute("DROP INDEX IF EXISTS sales_quote_live_uq")
    op.execute("ALTER TABLE sales DROP CONSTRAINT IF EXISTS sales_quote_fk")
    op.execute("ALTER TABLE sales DROP CONSTRAINT IF EXISTS sales_pending_customer_check")
    op.execute("ALTER TABLE sales DROP COLUMN IF EXISTS pending_customer_phone")
    op.execute("ALTER TABLE sales DROP COLUMN IF EXISTS pending_customer_name")
    op.execute("ALTER TABLE sales DROP COLUMN IF EXISTS quote_id")
    op.execute("DROP TABLE quote_lines")
    op.execute("DROP TABLE quotes")
    op.execute("DROP FUNCTION IF EXISTS quotes_guard()")
    op.execute("DROP FUNCTION IF EXISTS quote_lines_guard()")


# --------------------------------------------------------------------- tables


def _quotes() -> None:
    op.execute(
        """
        CREATE TABLE quotes (
          id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          company_id      uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
          quote_no        text NOT NULL,
          customer_id     uuid,
          customer_name   text,
          customer_phone  text,
          issued_on       date NOT NULL,
          valid_until     date NOT NULL,
          note            text,
          status          text NOT NULL DEFAULT 'draft',
          sale_id         uuid,
          sent_at         timestamptz,
          reminded_at     timestamptz,
          converted_at    timestamptz,
          created_by      uuid NOT NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          updated_at      timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT quotes_tenant_uq UNIQUE (company_id, id),
          CONSTRAINT quotes_no_uq UNIQUE (company_id, quote_no),
          CONSTRAINT quotes_customer_fk FOREIGN KEY (company_id, customer_id)
            REFERENCES customers (company_id, id),
          CONSTRAINT quotes_sale_fk FOREIGN KEY (company_id, sale_id)
            REFERENCES sales (company_id, id),
          CONSTRAINT quotes_created_by_fk FOREIGN KEY (company_id, created_by)
            REFERENCES users (company_id, id),
          CONSTRAINT quotes_status_check CHECK (
            status IN ('draft','sent','negotiating','accepted','refused','expired','converted')
          ),
          -- Un client existant, ou un client rapide (nom obligatoire), jamais les deux.
          CONSTRAINT quotes_customer_check CHECK (
            (customer_id IS NOT NULL AND customer_name IS NULL AND customer_phone IS NULL)
            OR (customer_id IS NULL AND customer_name IS NOT NULL)
          ),
          CONSTRAINT quotes_customer_name_length CHECK (
            customer_name IS NULL OR char_length(btrim(customer_name)) BETWEEN 1 AND 120
          ),
          CONSTRAINT quotes_customer_phone_length CHECK (char_length(customer_phone) <= 32),
          CONSTRAINT quotes_note_length CHECK (char_length(note) <= 1000),
          CONSTRAINT quotes_validity CHECK (
            valid_until >= issued_on + 1 AND valid_until <= issued_on + 365
          ),
          CONSTRAINT quotes_converted_coherent CHECK (
            (status = 'converted') = (sale_id IS NOT NULL)
            AND (status = 'converted') = (converted_at IS NOT NULL)
          )
        )
        """
    )
    op.execute(
        "CREATE INDEX quotes_company_status ON quotes (company_id, status, valid_until)"
    )
    op.execute("CREATE INDEX quotes_company_created ON quotes (company_id, created_at DESC)")
    op.execute(
        "CREATE TRIGGER quotes_set_updated_at BEFORE UPDATE ON quotes "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    # Un devis transformé est verrouillé : sa vente le raconte, plus rien ne le change.
    op.execute(
        """
        CREATE FUNCTION quotes_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status = 'converted' THEN
            RAISE EXCEPTION 'quote % is converted and locked', OLD.quote_no
              USING ERRCODE = 'CG061';
          END IF;
          IF NEW.quote_no <> OLD.quote_no OR NEW.created_by <> OLD.created_by THEN
            RAISE EXCEPTION 'quote number and author never change' USING ERRCODE = 'CG061';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER quotes_guard BEFORE UPDATE ON quotes "
        "FOR EACH ROW EXECUTE FUNCTION quotes_guard()"
    )


def _quote_lines() -> None:
    op.execute(
        """
        CREATE TABLE quote_lines (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          company_id  uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
          quote_id    uuid NOT NULL,
          position    integer NOT NULL,
          product_id  uuid NOT NULL,
          label       text NOT NULL,
          unit        text NOT NULL,
          qty         numeric(14,3) NOT NULL,
          unit_price  numeric(14,2) NOT NULL,
          discount    numeric(14,2) NOT NULL DEFAULT 0,
          tax_rate    numeric(6,4) NOT NULL DEFAULT 0,
          net_amount  numeric(14,2)
            GENERATED ALWAYS AS (round(qty * unit_price - discount, 2)) STORED,
          tax_amount  numeric(14,2)
            GENERATED ALWAYS AS (round((qty * unit_price - discount) * tax_rate, 2)) STORED,
          line_total  numeric(14,2) GENERATED ALWAYS AS (
            round(qty * unit_price - discount, 2)
            + round((qty * unit_price - discount) * tax_rate, 2)
          ) STORED,
          removed_at  timestamptz,
          created_at  timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT quote_lines_tenant_uq UNIQUE (company_id, id),
          CONSTRAINT quote_lines_quote_fk FOREIGN KEY (company_id, quote_id)
            REFERENCES quotes (company_id, id),
          CONSTRAINT quote_lines_product_fk FOREIGN KEY (company_id, product_id)
            REFERENCES products (company_id, id),
          CONSTRAINT quote_lines_position CHECK (position BETWEEN 1 AND 200),
          CONSTRAINT quote_lines_label_length CHECK (char_length(label) BETWEEN 1 AND 200),
          CONSTRAINT quote_lines_qty_positive CHECK (qty > 0),
          CONSTRAINT quote_lines_price_positive CHECK (unit_price >= 0),
          CONSTRAINT quote_lines_discount_bounds CHECK (
            discount >= 0 AND discount <= qty * unit_price
          ),
          CONSTRAINT quote_lines_tax_rate CHECK (tax_rate >= 0 AND tax_rate < 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX quote_lines_live ON quote_lines (company_id, quote_id, position) "
        "WHERE removed_at IS NULL"
    )
    # Les lignes ne bougent que sur un devis modifiable ; une ligne retirée ne revient pas.
    op.execute(
        """
        CREATE FUNCTION quote_lines_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          parent_status text;
        BEGIN
          SELECT status INTO parent_status FROM quotes
           WHERE company_id = NEW.company_id AND id = NEW.quote_id;
          IF parent_status NOT IN ('draft','sent','negotiating','accepted') THEN
            RAISE EXCEPTION 'quote lines are frozen (status %)', parent_status
              USING ERRCODE = 'CG062';
          END IF;
          IF TG_OP = 'UPDATE' AND OLD.removed_at IS NOT NULL THEN
            RAISE EXCEPTION 'a removed quote line never comes back' USING ERRCODE = 'CG062';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER quote_lines_guard BEFORE INSERT OR UPDATE ON quote_lines "
        "FOR EACH ROW EXECUTE FUNCTION quote_lines_guard()"
    )


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE  ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_tenant ON {table}
          USING      (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
          WITH CHECK (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
        """
    )
    op.execute(f"REVOKE ALL ON {table} FROM {ANALYTICS_ROLE}")


def _sales_quote_link() -> None:
    op.execute("ALTER TABLE sales ADD COLUMN quote_id uuid")
    # Client rapide d'un devis, en attente : sa fiche n'est créée qu'à la confirmation de la
    # vente ; une transformation abandonnée ne laisse aucun client derrière elle.
    op.execute(
        """
        ALTER TABLE sales
          ADD COLUMN pending_customer_name text,
          ADD COLUMN pending_customer_phone text,
          ADD CONSTRAINT sales_pending_customer_check CHECK (
            (pending_customer_name IS NULL AND pending_customer_phone IS NULL)
            OR (customer_id IS NULL AND status = 'draft'
                AND char_length(btrim(pending_customer_name)) BETWEEN 1 AND 120
                AND coalesce(char_length(pending_customer_phone), 0) <= 32)
          )
        """
    )
    op.execute(
        "ALTER TABLE sales ADD CONSTRAINT sales_quote_fk FOREIGN KEY (company_id, quote_id) "
        "REFERENCES quotes (company_id, id)"
    )
    # Une seule vente vivante par devis : deux transformations simultanées n'en ouvrent
    # qu'une, la seconde reprend le même brouillon (ADR 0136).
    op.execute(
        "CREATE UNIQUE INDEX sales_quote_live_uq ON sales (company_id, quote_id) "
        "WHERE quote_id IS NOT NULL AND status <> 'cancelled'"
    )
    op.execute(
        """
        CREATE FUNCTION sale_confirm_converts_quote() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          UPDATE quotes
             SET status = 'converted', sale_id = NEW.id, converted_at = now()
           WHERE company_id = NEW.company_id
             AND id = NEW.quote_id
             AND status IN ('sent','negotiating','accepted');
          IF NOT FOUND THEN
            RAISE EXCEPTION 'quote % can no longer become a sale', NEW.quote_id
              USING ERRCODE = 'CG060';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER sale_confirm_converts_quote
          AFTER UPDATE OF status ON sales
          FOR EACH ROW
          WHEN (OLD.status = 'draft' AND NEW.status = 'confirmed' AND NEW.quote_id IS NOT NULL)
          EXECUTE FUNCTION sale_confirm_converts_quote()
        """
    )


# ------------------------------------------------------------------ catalogues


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


def _notification_types(types: str) -> None:
    op.execute("ALTER TABLE notifications DROP CONSTRAINT notifications_type_check")
    op.execute(
        f"ALTER TABLE notifications ADD CONSTRAINT notifications_type_check "
        f"CHECK (type IN ({types}))"
    )


def _action_check(actions: Sequence[str]) -> None:
    values = ",".join(f"'{action}'" for action in actions)
    op.execute("ALTER TABLE permissions DROP CONSTRAINT IF EXISTS permissions_action_check")
    op.execute(
        f"ALTER TABLE permissions ADD CONSTRAINT permissions_action_check "
        f"CHECK (action IN ({values}))"
    )


def _add_permissions() -> None:
    rows = ", ".join(
        f"('{code}', '{resource}', '{action}')" for code, resource, action in NEW_PERMISSIONS
    )
    op.execute(f"INSERT INTO permissions (code, resource, action) VALUES {rows}")
    # `roles` et `role_permissions` sont en FORCE : sans ce NO FORCE, l'INSERT … SELECT du
    # propriétaire n'insérerait rien, en silence (ADR 0008, révision 0010).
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


def _plan_feature(*, add: bool) -> None:
    plans = ", ".join(f"'{code}'" for code in QUOTE_PLANS)
    if add:
        op.execute(
            f"""
            UPDATE plans SET features = features || '["{FEATURE}"]'::jsonb
             WHERE code IN ({plans}) AND NOT features ? '{FEATURE}'
            """
        )
    else:
        op.execute(f"UPDATE plans SET features = features - '{FEATURE}' WHERE features ? '{FEATURE}'")
