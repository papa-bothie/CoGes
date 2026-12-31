"""Inventaire physique (prompt 54, bloc I ; ADR 0157).

Ajouts seuls, rétrocompatibles (ADR 0083) : l'ancienne API ignore ces tables.

- **`stock_counts`** : un inventaire, numéroté `INV-000001`, ouvert puis validé ou
  abandonné. Un seul ouvert à la fois par lieu (deux index partiels uniques) ; fermé, il ne
  change plus (`CG077`).
- **`stock_count_lines`** : un article dans un lieu. Ce qui est compté y est reporté par la
  base depuis la dernière saisie, jamais écrit à la main (`CG078`). `expected_qty`, le stock
  du lieu à l'heure du comptage, est posé à la validation.
- **`stock_count_entries`** : chaque saisie, append-only. Une quantité vide remet la ligne à
  « non compté ».
- La correction du stock reste un mouvement `adjustment` ordinaire, raison `count_error`,
  rattaché à sa ligne (`ref_type = 'stock_count_line'`) : `t15_inv_stock_count` exige
  exactement l'écart de la ligne, `inv_ref_idempotence` un seul mouvement par ligne, et il ne
  s'annule pas. Un inventaire ne passe « validé » que si chaque écart a le sien.
- Droits `inventory:count` et `inventory:validate_count`, donnés au gérant.

Descente : les mouvements restent au journal (le stock ne change pas), sans leur rattachement.

Revision ID: 0065
Revises: 0064
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0065"
down_revision: str | None = "0064"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ERASER_ROLE = "coges_eraser"
ANALYTICS_ROLE = "coges_analytics"
TABLES = ("stock_counts", "stock_count_lines", "stock_count_entries")

DOCUMENT_TYPES_BEFORE = (
    "sale",
    "sale_return",
    "expense",
    "quote",
    "delivery_note",
    "settlement_receipt",
    "supplier_payment",
)
DOCUMENT_TYPES_AFTER = (*DOCUMENT_TYPES_BEFORE, "stock_count")

REF_TYPES_BEFORE = (
    "sale_item",
    "sale_return_item",
    "manual",
    "import",
    "initial",
    "supplier_debt",
    "transfer_line",
)
REF_TYPES_AFTER = (*REF_TYPES_BEFORE, "stock_count_line")

ACTIONS_BEFORE = (
    "read",
    "create",
    "update",
    "delete",
    "confirm",
    "cancel",
    "export",
    "write_off",
    "convert",
    "cash",
    "receivables",
    "trend",
    "transfer",
)
ACTIONS_AFTER = (*ACTIONS_BEFORE, "count", "validate_count")
PERMISSIONS = (("inventory:count", "count"), ("inventory:validate_count", "validate_count"))
_CODES = ", ".join(f"'{code}'" for code, _ in PERMISSIONS)

_COUNT_GUARD = """
        CREATE FUNCTION stock_counts_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
           IF TG_OP = 'DELETE' THEN
              RAISE EXCEPTION 'Un inventaire ne se supprime pas' USING ERRCODE = 'CG077';
           END IF;
           IF TG_OP = 'INSERT' THEN
              IF NEW.status <> 'open' THEN
                 RAISE EXCEPTION 'Un inventaire commence ouvert' USING ERRCODE = 'CG077';
              END IF;
              RETURN NEW;
           END IF;
           IF OLD.status <> 'open' THEN
              RAISE EXCEPTION 'Inventaire % déjà fermé', OLD.count_no USING ERRCODE = 'CG077';
           END IF;
           IF (NEW.id, NEW.company_id, NEW.count_no, NEW.opened_at, NEW.opened_by,
               NEW.print_expected, NEW.category_ids)
              IS DISTINCT FROM
              (OLD.id, OLD.company_id, OLD.count_no, OLD.opened_at, OLD.opened_by,
               OLD.print_expected, OLD.category_ids)
              OR NEW.store_location_id IS DISTINCT FROM OLD.store_location_id
              OR NEW.reserve_location_id IS DISTINCT FROM OLD.reserve_location_id THEN
              RAISE EXCEPTION 'Un inventaire garde son lieu, son étendue et son numéro'
                 USING ERRCODE = 'CG077';
           END IF;
           IF NEW.status = 'validated' AND EXISTS (
                 SELECT 1 FROM stock_count_lines l
                  WHERE l.company_id = NEW.company_id AND l.count_id = NEW.id
                    AND l.counted_qty IS NOT NULL
                    AND (l.expected_qty IS NULL
                         OR (l.counted_qty <> l.expected_qty AND NOT EXISTS (
                               SELECT 1 FROM inventory_movements m
                                WHERE m.company_id = l.company_id
                                  AND m.ref_type = 'stock_count_line' AND m.ref_id = l.id)))) THEN
              RAISE EXCEPTION 'Inventaire % : un écart n''a pas sa correction', NEW.count_no
                 USING ERRCODE = 'CG078';
           END IF;
           RETURN NEW;
        END $$
"""

#: `FOR SHARE` : la validation, qui prend l'inventaire `FOR UPDATE`, et une saisie ne se
#: croisent jamais.
_LINE_GUARD = """
        CREATE FUNCTION stock_count_lines_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE c stock_counts;
        BEGIN
           IF TG_OP = 'DELETE' THEN
              RAISE EXCEPTION 'Une ligne d''inventaire ne se supprime pas'
                 USING ERRCODE = 'CG077';
           END IF;
           SELECT * INTO c FROM stock_counts
            WHERE company_id = NEW.company_id AND id = NEW.count_id FOR SHARE;
           IF NOT FOUND OR c.status <> 'open' THEN
              RAISE EXCEPTION 'Inventaire fermé ou inconnu' USING ERRCODE = 'CG077';
           END IF;
           IF TG_OP = 'INSERT' THEN
              IF NEW.location_id IS DISTINCT FROM c.store_location_id
                 AND NEW.location_id IS DISTINCT FROM c.reserve_location_id THEN
                 RAISE EXCEPTION 'Ce lieu n''est pas dans l''inventaire'
                    USING ERRCODE = 'CG078';
              END IF;
              IF NEW.counted_qty IS NOT NULL OR NEW.expected_qty IS NOT NULL THEN
                 RAISE EXCEPTION 'Une ligne d''inventaire naît non comptée'
                    USING ERRCODE = 'CG078';
              END IF;
              RETURN NEW;
           END IF;
           IF (NEW.id, NEW.company_id, NEW.count_id, NEW.product_id, NEW.location_id)
              IS DISTINCT FROM
              (OLD.id, OLD.company_id, OLD.count_id, OLD.product_id, OLD.location_id) THEN
              RAISE EXCEPTION 'Une ligne d''inventaire garde son article et son lieu'
                 USING ERRCODE = 'CG078';
           END IF;
           -- Profondeur 1 : un UPDATE direct ; 2 : celui de `stock_count_entries_apply`.
           IF pg_trigger_depth() < 2
              AND (NEW.counted_qty IS DISTINCT FROM OLD.counted_qty
                   OR NEW.counted_at IS DISTINCT FROM OLD.counted_at
                   OR NEW.counted_by IS DISTINCT FROM OLD.counted_by
                   OR NEW.remark IS DISTINCT FROM OLD.remark) THEN
              RAISE EXCEPTION 'Un comptage passe par une saisie' USING ERRCODE = 'CG078';
           END IF;
           RETURN NEW;
        END $$
"""

_ENTRY_APPLY = """
        CREATE FUNCTION stock_count_entries_apply() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE c stock_counts;
        BEGIN
           SELECT s.* INTO c FROM stock_count_lines l
             JOIN stock_counts s ON s.company_id = l.company_id AND s.id = l.count_id
            WHERE l.company_id = NEW.company_id AND l.id = NEW.line_id
              FOR SHARE OF s;
           IF NOT FOUND OR c.status <> 'open' THEN
              RAISE EXCEPTION 'Inventaire fermé ou inconnu' USING ERRCODE = 'CG077';
           END IF;
           IF NEW.counted_at < c.opened_at
              OR NEW.counted_at > clock_timestamp() + interval '5 minutes' THEN
              RAISE EXCEPTION 'Heure de comptage hors de l''inventaire' USING ERRCODE = 'CG079';
           END IF;
           UPDATE stock_count_lines
              SET counted_qty = NEW.qty,
                  counted_at  = CASE WHEN NEW.qty IS NULL THEN NULL ELSE NEW.counted_at END,
                  counted_by  = CASE WHEN NEW.qty IS NULL THEN NULL ELSE NEW.created_by END,
                  remark      = NEW.remark
            WHERE company_id = NEW.company_id AND id = NEW.line_id;
           RETURN NULL;
        END $$
"""

_ENTRY_FROZEN = """
        CREATE FUNCTION stock_count_entries_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
           RAISE EXCEPTION '% est append-only : % interdit', TG_TABLE_NAME, TG_OP
              USING ERRCODE = 'restrict_violation';
        END $$
"""

#: Avant `t20_inv_apply` : la correction est exactement l'écart de sa ligne.
_MOVEMENT_GUARD = """
        CREATE FUNCTION inv_check_stock_count() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE l record;
        BEGIN
           IF NEW.reversal_of_movement_id IS NOT NULL THEN
              RAISE EXCEPTION 'La correction d''un inventaire ne s''annule pas'
                 USING ERRCODE = 'CG077';
           END IF;
           SELECT x.product_id, x.location_id, x.counted_qty - x.expected_qty AS gap, c.status
             INTO l
             FROM stock_count_lines x
             JOIN stock_counts c ON c.company_id = x.company_id AND c.id = x.count_id
            WHERE x.company_id = NEW.company_id AND x.id = NEW.ref_id;
           IF NOT FOUND OR l.status <> 'open' OR l.gap IS NULL
              OR l.product_id <> NEW.product_id
              OR l.location_id IS DISTINCT FROM NEW.location_id
              OR l.gap <> NEW.qty_delta
              OR NEW.type::text <> 'adjustment'
              OR NEW.reason_code::text IS DISTINCT FROM 'count_error' THEN
              RAISE EXCEPTION 'Correction différente de l''écart de la ligne %', NEW.ref_id
                 USING ERRCODE = 'CG078';
           END IF;
           RETURN NEW;
        END $$
"""

_GRANT_MANAGERS = f"""
DO $$
DECLARE v_company uuid; v_companies uuid[]; v_role record;
BEGIN
   SELECT coalesce(array_agg(id), '{{}}') INTO v_companies FROM companies;
   FOREACH v_company IN ARRAY v_companies LOOP
      PERFORM set_config('app.company_id', v_company::text, true);
      FOR v_role IN
         SELECT r.id FROM roles r
          WHERE r.company_id = v_company AND r.is_system AND r.name = 'gerant'
      LOOP
         INSERT INTO role_permissions (company_id, role_id, permission_id)
         SELECT v_company, v_role.id, p.id FROM permissions p
          WHERE p.code IN ({_CODES})
            AND NOT EXISTS (SELECT 1 FROM role_permissions rp
                             WHERE rp.company_id = v_company AND rp.role_id = v_role.id
                               AND rp.permission_id = p.id);
         INSERT INTO audit_logs
            (company_id, actor_user_id, action, entity_table, entity_id, diff)
         VALUES (v_company, NULL, 'update', 'roles', v_role.id,
                 jsonb_build_object('source', '0065',
                    'reason', 'ADR 0157 : compter et valider un inventaire',
                    'added', jsonb_build_array({_CODES})));
      END LOOP;
   END LOOP;
END $$
"""

_BACKFILL_TABLES = ("companies", "roles", "role_permissions")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _check(table: str, name: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({_quoted(values)}))")


def _checks(documents: Sequence[str], refs: Sequence[str], actions: Sequence[str]) -> None:
    _check("document_counters", "document_counters_document_type_check", "document_type", documents)
    _check("inventory_movements", "inventory_movements_ref_type_check", "ref_type", refs)
    _check("permissions", "permissions_action_check", "action", actions)


def _force(tables: Sequence[str], *, on: bool) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} {'' if on else 'NO '}FORCE ROW LEVEL SECURITY")


def _role_exists(role: str) -> bool:
    found = op.get_bind().execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
    )
    return found.scalar() is not None


def _tables() -> None:
    op.execute(
        """
        CREATE TABLE stock_counts (
           id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
           company_id           uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           count_no             text NOT NULL,
           store_location_id    uuid,
           reserve_location_id  uuid,
           category_ids         uuid[] NOT NULL DEFAULT '{}',
           print_expected       boolean NOT NULL DEFAULT true,
           status               text NOT NULL DEFAULT 'open'
                                CHECK (status IN ('open', 'validated', 'abandoned')),
           opened_by            uuid NOT NULL,
           opened_at            timestamptz NOT NULL DEFAULT now(),
           closed_by            uuid,
           closed_at            timestamptz,
           CONSTRAINT stock_counts_tenant_uq UNIQUE (company_id, id),
           CONSTRAINT stock_counts_no_uq UNIQUE (company_id, count_no),
           CONSTRAINT stock_counts_one_place
             CHECK (store_location_id IS NOT NULL OR reserve_location_id IS NOT NULL),
           CONSTRAINT stock_counts_closed
             CHECK ((status = 'open') = (closed_at IS NULL)
                    AND (closed_at IS NULL) = (closed_by IS NULL)),
           CONSTRAINT stock_counts_store_fk FOREIGN KEY (company_id, store_location_id)
             REFERENCES stock_locations (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_counts_reserve_fk FOREIGN KEY (company_id, reserve_location_id)
             REFERENCES stock_locations (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_counts_opener_fk FOREIGN KEY (company_id, opened_by)
             REFERENCES users (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_counts_closer_fk FOREIGN KEY (company_id, closed_by)
             REFERENCES users (company_id, id) ON DELETE RESTRICT
        )
        """
    )
    for place in ("store", "reserve"):
        op.execute(
            f"CREATE UNIQUE INDEX stock_counts_one_open_{place} "
            f"ON stock_counts (company_id, {place}_location_id) "
            f"WHERE status = 'open' AND {place}_location_id IS NOT NULL"
        )
    op.execute("CREATE INDEX stock_counts_recent ON stock_counts (company_id, opened_at DESC)")
    op.execute(
        """
        CREATE TABLE stock_count_lines (
           id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
           company_id    uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           count_id      uuid NOT NULL,
           product_id    uuid NOT NULL,
           location_id   uuid NOT NULL,
           counted_qty   numeric(14,3) CHECK (counted_qty >= 0),
           counted_at    timestamptz,
           counted_by    uuid,
           remark        text CHECK (char_length(remark) <= 200),
           expected_qty  numeric(14,3),
           zeroed        boolean NOT NULL DEFAULT false,
           CONSTRAINT stock_count_lines_tenant_uq UNIQUE (company_id, id),
           CONSTRAINT stock_count_lines_once UNIQUE (company_id, count_id, product_id, location_id),
           CONSTRAINT stock_count_lines_counted
             CHECK ((counted_qty IS NULL) = (counted_at IS NULL)
                    AND (counted_qty IS NULL) = (counted_by IS NULL)),
           CONSTRAINT stock_count_lines_count_fk FOREIGN KEY (company_id, count_id)
             REFERENCES stock_counts (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_count_lines_product_fk FOREIGN KEY (company_id, product_id)
             REFERENCES products (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_count_lines_location_fk FOREIGN KEY (company_id, location_id)
             REFERENCES stock_locations (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_count_lines_counter_fk FOREIGN KEY (company_id, counted_by)
             REFERENCES users (company_id, id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE TABLE stock_count_entries (
           id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
           company_id  uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           line_id     uuid NOT NULL,
           qty         numeric(14,3) CHECK (qty >= 0),
           counted_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
           source      text NOT NULL CHECK (source IN ('manual', 'import', 'zeroed')),
           remark      text CHECK (char_length(remark) <= 200),
           created_by  uuid NOT NULL,
           created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
           CONSTRAINT stock_count_entries_tenant_uq UNIQUE (company_id, id),
           CONSTRAINT stock_count_entries_line_fk FOREIGN KEY (company_id, line_id)
             REFERENCES stock_count_lines (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_count_entries_creator_fk FOREIGN KEY (company_id, created_by)
             REFERENCES users (company_id, id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX stock_count_entries_line "
        "ON stock_count_entries (company_id, line_id, created_at)"
    )
    for table in TABLES:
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
    if _role_exists(ERASER_ROLE):
        op.execute(f"GRANT SELECT, DELETE ON {', '.join(TABLES)} TO {ERASER_ROLE}")


def _triggers() -> None:
    not_eraser = f"WHEN (current_user <> '{ERASER_ROLE}')"
    for function in (_COUNT_GUARD, _LINE_GUARD, _ENTRY_APPLY, _ENTRY_FROZEN, _MOVEMENT_GUARD):
        op.execute(function)
    for table in ("stock_counts", "stock_count_lines"):
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW {not_eraser} EXECUTE FUNCTION {table}_guard()"
        )
    op.execute(
        "CREATE TRIGGER stock_count_entries_frozen BEFORE UPDATE OR DELETE "
        f"ON stock_count_entries FOR EACH ROW {not_eraser} "
        "EXECUTE FUNCTION stock_count_entries_frozen()"
    )
    op.execute(
        "CREATE TRIGGER stock_count_entries_apply AFTER INSERT ON stock_count_entries "
        "FOR EACH ROW EXECUTE FUNCTION stock_count_entries_apply()"
    )
    op.execute(
        "CREATE TRIGGER t15_inv_stock_count BEFORE INSERT ON inventory_movements "
        "FOR EACH ROW WHEN (NEW.ref_type = 'stock_count_line') "
        "EXECUTE FUNCTION inv_check_stock_count()"
    )


def upgrade() -> None:
    _checks(DOCUMENT_TYPES_AFTER, REF_TYPES_AFTER, ACTIONS_AFTER)
    _tables()
    _triggers()
    for code, action in PERMISSIONS:
        op.execute(
            "INSERT INTO permissions (code, resource, action) "
            f"VALUES ('{code}', 'inventory', '{action}')"
        )
    _force(_BACKFILL_TABLES, on=False)
    op.execute(_GRANT_MANAGERS)
    _force(_BACKFILL_TABLES, on=True)


def downgrade() -> None:
    touched = ("role_permissions", "document_counters", "inventory_movements")
    _force(touched, on=False)
    op.execute(
        "DELETE FROM role_permissions rp USING permissions p "
        f"WHERE p.id = rp.permission_id AND p.code IN ({_CODES})"
    )
    op.execute(f"DELETE FROM permissions WHERE code IN ({_CODES})")
    op.execute("DELETE FROM document_counters WHERE document_type = 'stock_count'")

    op.execute("DROP TRIGGER t15_inv_stock_count ON inventory_movements")
    # La correction reste, comme une correction faite à la main : le stock ne bouge pas.
    op.execute("ALTER TABLE inventory_movements DISABLE TRIGGER inv_no_update")
    op.execute(
        """
        UPDATE inventory_movements
           SET ref_type = 'manual'
         WHERE ref_type = 'stock_count_line'
        """
    )
    op.execute("ALTER TABLE inventory_movements ENABLE TRIGGER inv_no_update")
    _force(touched, on=True)

    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    for function in (
        "stock_counts_guard",
        "stock_count_lines_guard",
        "stock_count_entries_apply",
        "stock_count_entries_frozen",
        "inv_check_stock_count",
    ):
        op.execute(f"DROP FUNCTION {function}()")
    _checks(DOCUMENT_TYPES_BEFORE, REF_TYPES_BEFORE, ACTIONS_BEFORE)
