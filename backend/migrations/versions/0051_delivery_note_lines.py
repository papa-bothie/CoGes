"""Bon de livraison en plusieurs fois, comme le bordereau papier (ADR 0139, amende 0136).

Ajouts, plus le retrait d'un index unique (rétrocompatible : l'ancienne API ne crée
jamais deux bons vivants, elle continue de marcher sur le nouveau schéma, ADR 0083).

- **`delivery_note_lines`** : ce que **ce** bon livre de chaque ligne de la vente
  (`qty_delivered` ≥ 0, `observation`). RLS FORCE, aucun accès pour `coges_analytics`,
  aucun DELETE. `delivery_note_lines_guard` :
  - la ligne appartient à la vente du bon, le bon est ouvert (`CG064`) ;
  - la vente est verrouillée (`FOR UPDATE`) : deux bons simultanés passent l'un après
    l'autre ;
  - une quantité qui monte ne dépasse jamais le reste à livrer : vendu − rendu − ce que
    portent les autres bons non annulés (`CG065`). Une quantité qui baisse passe toujours.
- **`delivery_notes_sale_uq` retiré** : plusieurs bons par vente ; un index simple le
  remplace.
- **`delivery_notes.reservations`** : les réserves du client, saisies au passage à
  « livré » (500 caractères).
- **`sales.delivery_state`** (`not_delivered`, `partial`, `delivered`, `NULL` sans bon
  vivant) tenue par la base : `sale_delivery_state()` compte les bons **livrés** contre
  vendu − rendu ; rafraîchie quand un bon est créé ou change de statut et quand un retour
  est enregistré. Sales la lit sans connaître Deliveries (sens des dépendances).
- **Bons existants** : une ligne par article de la vente, livrée en entier (vendu − rendu),
  puis l'état de leurs ventes.
- **`companies.email`** : l'adresse de la boutique, en tête des documents A4.

Descente : l'ancien schéma n'a qu'un bon vivant par vente ; les plus anciens des bons
vivants d'une même vente y passent « annulé », les lignes disparaissent avec leur table.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANALYTICS_ROLE = "coges_analytics"

#: Tables lues ou écrites par le remplissage, sous RLS FORCE (le propriétaire n'a pas de
#: contexte d'entreprise pendant la migration).
_BACKFILL_TABLES = ("sales", "sale_items", "sale_return_items", "delivery_notes")


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE companies
          ADD COLUMN email text,
          ADD CONSTRAINT companies_email_format CHECK (
            email IS NULL
            OR (char_length(email) <= 254 AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$')
          )
        """
    )
    op.execute(
        """
        ALTER TABLE delivery_notes
          ADD COLUMN reservations text,
          ADD CONSTRAINT delivery_notes_reservations_length CHECK (char_length(reservations) <= 500)
        """
    )
    op.execute("DROP INDEX delivery_notes_sale_uq")
    op.execute("CREATE INDEX delivery_notes_sale ON delivery_notes (company_id, sale_id)")
    op.execute(
        """
        ALTER TABLE sales
          ADD COLUMN delivery_state text,
          ADD CONSTRAINT sales_delivery_state_check CHECK (
            delivery_state IN ('not_delivered','partial','delivered')
          )
        """
    )
    op.execute(
        """
        CREATE TABLE delivery_note_lines (
          id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          company_id       uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
          delivery_note_id uuid NOT NULL,
          sale_item_id     uuid NOT NULL,
          qty_delivered    numeric(14,3) NOT NULL,
          observation      text,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT delivery_note_lines_tenant_uq UNIQUE (company_id, id),
          CONSTRAINT delivery_note_lines_item_uq
            UNIQUE (company_id, delivery_note_id, sale_item_id),
          CONSTRAINT delivery_note_lines_note_fk FOREIGN KEY (company_id, delivery_note_id)
            REFERENCES delivery_notes (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT delivery_note_lines_item_fk FOREIGN KEY (company_id, sale_item_id)
            REFERENCES sale_items (company_id, id) ON DELETE RESTRICT,
          CONSTRAINT delivery_note_lines_qty_check CHECK (qty_delivered >= 0),
          CONSTRAINT delivery_note_lines_observation_length
            CHECK (char_length(observation) <= 300)
        )
        """
    )
    op.execute(
        "CREATE INDEX delivery_note_lines_item ON delivery_note_lines (company_id, sale_item_id)"
    )
    op.execute(
        "CREATE TRIGGER delivery_note_lines_set_updated_at BEFORE UPDATE ON delivery_note_lines "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute(
        """
        CREATE FUNCTION delivery_note_lines_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
          note_state text;
          note_sale  uuid;
          item_sale  uuid;
          sold       numeric;
          returned   numeric;
          others     numeric;
        BEGIN
          IF TG_OP = 'UPDATE' AND (
               NEW.company_id <> OLD.company_id
            OR NEW.delivery_note_id <> OLD.delivery_note_id
            OR NEW.sale_item_id <> OLD.sale_item_id) THEN
            RAISE EXCEPTION 'a delivery line never moves' USING ERRCODE = 'CG064';
          END IF;
          SELECT status, sale_id INTO note_state, note_sale FROM delivery_notes
           WHERE company_id = NEW.company_id AND id = NEW.delivery_note_id;
          IF note_state IS NULL OR note_state NOT IN ('to_deliver','in_transit') THEN
            RAISE EXCEPTION 'delivery note is closed' USING ERRCODE = 'CG064';
          END IF;
          -- Un bon après l'autre pour une même vente : le second relit le premier.
          PERFORM 1 FROM sales WHERE company_id = NEW.company_id AND id = note_sale FOR UPDATE;
          SELECT sale_id, qty INTO item_sale, sold FROM sale_items
           WHERE company_id = NEW.company_id AND id = NEW.sale_item_id;
          IF item_sale IS DISTINCT FROM note_sale THEN
            RAISE EXCEPTION 'line is not in the sale of the note' USING ERRCODE = 'CG066';
          END IF;
          IF TG_OP = 'UPDATE' AND NEW.qty_delivered <= OLD.qty_delivered THEN
            RETURN NEW;
          END IF;
          SELECT coalesce(sum(r.qty), 0) INTO returned FROM sale_return_items r
           WHERE r.company_id = NEW.company_id AND r.sale_item_id = NEW.sale_item_id;
          SELECT coalesce(sum(l.qty_delivered), 0) INTO others
            FROM delivery_note_lines l
            JOIN delivery_notes n ON n.company_id = l.company_id AND n.id = l.delivery_note_id
           WHERE l.company_id = NEW.company_id
             AND l.sale_item_id = NEW.sale_item_id
             AND l.id <> NEW.id
             AND n.status <> 'cancelled';
          IF others + NEW.qty_delivered > sold - returned THEN
            RAISE EXCEPTION 'delivered quantity exceeds what remains to deliver'
              USING ERRCODE = 'CG065';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER delivery_note_lines_guard BEFORE INSERT OR UPDATE ON delivery_note_lines "
        "FOR EACH ROW EXECUTE FUNCTION delivery_note_lines_guard()"
    )
    op.execute("ALTER TABLE delivery_note_lines ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE delivery_note_lines FORCE  ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY delivery_note_lines_tenant ON delivery_note_lines
          USING      (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
          WITH CHECK (company_id = NULLIF(current_setting('app.company_id', true), '')::uuid)
        """
    )
    op.execute(f"REVOKE ALL ON delivery_note_lines FROM {ANALYTICS_ROLE}")

    # ----------------------------------------------------------- état de livraison
    op.execute(
        """
        CREATE FUNCTION sale_delivery_state(p_company uuid, p_sale uuid)
          RETURNS text LANGUAGE sql STABLE AS $$
          WITH items AS (
            SELECT greatest(si.qty - coalesce((
                     SELECT sum(r.qty) FROM sale_return_items r
                      WHERE r.company_id = si.company_id AND r.sale_item_id = si.id), 0), 0)
                     AS due,
                   coalesce((
                     SELECT sum(l.qty_delivered)
                       FROM delivery_note_lines l
                       JOIN delivery_notes n
                         ON n.company_id = l.company_id AND n.id = l.delivery_note_id
                      WHERE l.company_id = si.company_id AND l.sale_item_id = si.id
                        AND n.status = 'delivered'), 0) AS done
              FROM sale_items si
             WHERE si.company_id = p_company AND si.sale_id = p_sale
          )
          SELECT CASE
            WHEN NOT EXISTS (
              SELECT 1 FROM delivery_notes n
               WHERE n.company_id = p_company AND n.sale_id = p_sale
                 AND n.status <> 'cancelled') THEN NULL
            WHEN NOT EXISTS (SELECT 1 FROM items WHERE done < due) THEN 'delivered'
            WHEN EXISTS (SELECT 1 FROM items WHERE done > 0) THEN 'partial'
            ELSE 'not_delivered'
          END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION sales_refresh_delivery_state(p_company uuid, p_sale uuid)
          RETURNS void LANGUAGE plpgsql AS $$
        DECLARE
          state text := sale_delivery_state(p_company, p_sale);
        BEGIN
          UPDATE sales SET delivery_state = state
           WHERE company_id = p_company AND id = p_sale
             AND delivery_state IS DISTINCT FROM state;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION delivery_notes_refresh_sale() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM sales_refresh_delivery_state(NEW.company_id, NEW.sale_id);
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER delivery_notes_refresh_sale "
        "AFTER INSERT OR UPDATE OF status ON delivery_notes "
        "FOR EACH ROW EXECUTE FUNCTION delivery_notes_refresh_sale()"
    )
    op.execute(
        """
        CREATE FUNCTION sale_return_items_refresh_delivery() RETURNS trigger
          LANGUAGE plpgsql AS $$
        DECLARE
          item_sale uuid;
        BEGIN
          SELECT sale_id INTO item_sale FROM sale_items
           WHERE company_id = NEW.company_id AND id = NEW.sale_item_id;
          IF EXISTS (SELECT 1 FROM delivery_notes
                      WHERE company_id = NEW.company_id AND sale_id = item_sale) THEN
            PERFORM sales_refresh_delivery_state(NEW.company_id, item_sale);
          END IF;
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER sale_return_items_refresh_delivery "
        "AFTER INSERT ON sale_return_items "
        "FOR EACH ROW EXECUTE FUNCTION sale_return_items_refresh_delivery()"
    )

    # ----------------------------------------------------------- bons existants
    _no_force(_BACKFILL_TABLES + ("delivery_note_lines",))
    op.execute("ALTER TABLE delivery_note_lines DISABLE TRIGGER delivery_note_lines_guard")
    op.execute("ALTER TABLE sales DISABLE TRIGGER sales_set_updated_at")
    op.execute(
        """
        INSERT INTO delivery_note_lines (company_id, delivery_note_id, sale_item_id, qty_delivered)
        SELECT n.company_id, n.id, si.id,
               greatest(si.qty - coalesce((
                 SELECT sum(r.qty) FROM sale_return_items r
                  WHERE r.company_id = si.company_id AND r.sale_item_id = si.id), 0), 0)
          FROM delivery_notes n
          JOIN sale_items si ON si.company_id = n.company_id AND si.sale_id = n.sale_id
         WHERE n.status <> 'cancelled'
        """
    )
    op.execute(
        """
        UPDATE sales s SET delivery_state = sale_delivery_state(s.company_id, s.id)
         WHERE EXISTS (SELECT 1 FROM delivery_notes n
                        WHERE n.company_id = s.company_id AND n.sale_id = s.id)
        """
    )
    op.execute("ALTER TABLE sales ENABLE TRIGGER sales_set_updated_at")
    op.execute("ALTER TABLE delivery_note_lines ENABLE TRIGGER delivery_note_lines_guard")
    _force(_BACKFILL_TABLES + ("delivery_note_lines",))


def downgrade() -> None:
    op.execute("DROP TRIGGER sale_return_items_refresh_delivery ON sale_return_items")
    op.execute("DROP FUNCTION sale_return_items_refresh_delivery()")
    op.execute("DROP TRIGGER delivery_notes_refresh_sale ON delivery_notes")
    op.execute("DROP FUNCTION delivery_notes_refresh_sale()")
    op.execute("DROP FUNCTION sales_refresh_delivery_state(uuid, uuid)")
    op.execute("DROP FUNCTION sale_delivery_state(uuid, uuid)")
    op.execute("DROP TABLE delivery_note_lines")
    op.execute("DROP FUNCTION delivery_note_lines_guard()")
    op.execute(
        "ALTER TABLE sales DROP CONSTRAINT sales_delivery_state_check, DROP COLUMN delivery_state"
    )
    op.execute("DROP INDEX delivery_notes_sale")
    # L'ancien schéma n'admet qu'un bon vivant par vente : les plus anciens des bons
    # vivants d'une même vente passent « annulé » (garde levée le temps de l'écriture).
    _no_force(("delivery_notes",))
    op.execute("ALTER TABLE delivery_notes DISABLE TRIGGER delivery_notes_guard")
    op.execute(
        """
        UPDATE delivery_notes n SET status = 'cancelled'
         WHERE n.status <> 'cancelled'
           AND EXISTS (
             SELECT 1 FROM delivery_notes later
              WHERE later.company_id = n.company_id AND later.sale_id = n.sale_id
                AND later.status <> 'cancelled'
                AND (later.created_at, later.id) > (n.created_at, n.id))
        """
    )
    op.execute("ALTER TABLE delivery_notes ENABLE TRIGGER delivery_notes_guard")
    _force(("delivery_notes",))
    op.execute(
        "CREATE UNIQUE INDEX delivery_notes_sale_uq ON delivery_notes (company_id, sale_id) "
        "WHERE status <> 'cancelled'"
    )
    op.execute(
        "ALTER TABLE delivery_notes DROP CONSTRAINT delivery_notes_reservations_length, "
        "DROP COLUMN reservations"
    )
    op.execute(
        "ALTER TABLE companies DROP CONSTRAINT companies_email_format, DROP COLUMN email"
    )


def _no_force(tables: Sequence[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")


def _force(tables: Sequence[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
