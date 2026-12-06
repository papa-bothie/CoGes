"""Un article enregistré sans prix d'achat (prompt 46, bloc P, ADR 0138).

Ajouts seuls, rétrocompatibles (ADR 0083) :

- `inventory_movements.cost_unknown`, `sale_items.cost_unknown`,
  `sale_return_items.cost_unknown` (faux par défaut) : le coût de la ligne est provisoire ;
- `product_stock.cost_pending` : des unités sans prix sont en stock, l'article attend ;
- `daily_sales_facts.unknown_cost_revenue` : le chiffre d'affaires net des lignes à coût
  inconnu, sorti du bénéfice ; les colonnes `cogs_*` ne portent plus que les lignes connues
  (les faits se réécrivent la nuit, ou au passage d'un événement) ;
- `inv_apply_movement` : une entrée sans prix est comptée au coût moyen du moment, qui ne
  bouge donc pas ; tant que l'article attend, chaque sortie est marquée ; le stock à 0 met
  fin à l'attente. `rebuild_product_stock` applique la même règle ;
- `inv_check_reversal` reprend aussi la marque du mouvement annulé ;
- `value_unknown_cost(entreprise, article, prix)` rejoue le journal de l'article au coût
  moyen avec ce prix, et fait passer les mouvements, lignes de vente et lignes de retour
  marqués à leur coût. Seule voie d'écriture : `inv_immutable` et `sale_items_frozen`
  n'acceptent qu'un passage d'« inconnu » à « connu », coût seul, sous le drapeau de
  transaction `app.cost_valuation` que la fonction pose et retire ;
- onzième événement `cost.valued`.

L'ancienne API n'écrit jamais de marque : tout reste « connu », comme avant.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_CHECK = "business_events_event_type_check"
EVENTS_BEFORE = (
    "sale.confirmed",
    "sale.cancelled",
    "sale.returned",
    "sale_return.refunded",
    "stock.updated",
    "payment.received",
    "payment.cancelled",
    "debt.created",
    "debt.settled",
    "expense.created",
)
EVENTS_AFTER = (*EVENTS_BEFORE, "cost.valued")

MARKED = ("inventory_movements", "sale_items", "sale_return_items")

#: Une entrée « au prix de l'article » : ni l'inverse d'un mouvement, ni un retour (qui
#: reprennent le coût de ce qu'ils compensent).
_PRICED_ENTRY = (
    "{m}.cost_unknown AND {m}.qty_delta > 0 AND {m}.reversal_of_movement_id IS NULL "
    "AND {m}.ref_type IS DISTINCT FROM 'sale_return_item'"
)

_SUPERSEDED_GUARD = """
           IF NEW.qty_delta < 0 AND NEW.reversal_of_movement_id IS NOT NULL THEN
              SELECT created_at, occurred_at INTO v_origin_created, v_origin_occurred
                FROM inventory_movements
               WHERE company_id = NEW.company_id AND id = NEW.reversal_of_movement_id;
              IF EXISTS (
                 SELECT 1 FROM inventory_movements m
                  WHERE m.company_id = NEW.company_id
                    AND m.product_id = NEW.product_id
                    AND m.id <> NEW.reversal_of_movement_id
                    AND (m.created_at > v_origin_created OR m.occurred_at > v_origin_occurred))
              THEN
                 RAISE EXCEPTION
                    'Entrée % suivie d''autres mouvements : corriger par un ajustement daté',
                    NEW.reversal_of_movement_id USING ERRCODE = 'CG022';
              END IF;
           END IF;
"""

_APPLY = f"""
        CREATE OR REPLACE FUNCTION inv_apply_movement() RETURNS trigger AS $$
        DECLARE
           v_tracked boolean;
           v_qty numeric(14,3); v_avg numeric(14,4); v_pending boolean;
           v_new_qty numeric(14,3); v_new_avg numeric(14,4);
           v_origin_created timestamptz; v_origin_occurred timestamptz;
        BEGIN
           SELECT is_stock_tracked INTO v_tracked FROM products
            WHERE company_id = NEW.company_id AND id = NEW.product_id;
           IF NOT FOUND THEN
              RAISE EXCEPTION 'Produit % inconnu dans ce tenant', NEW.product_id;
           END IF;
           IF NOT v_tracked THEN
              RAISE EXCEPTION 'Produit % non suivi en stock : aucun mouvement autorisé',
                 NEW.product_id USING ERRCODE = 'CG021';
           END IF;

           INSERT INTO product_stock (product_id, company_id, qty_on_hand, avg_cost)
           VALUES (NEW.product_id, NEW.company_id, 0, 0)
           ON CONFLICT (product_id) DO NOTHING;

           -- verrou de ligne : sérialise deux caisses sur le même article (T38)
           SELECT qty_on_hand, avg_cost, cost_pending INTO v_qty, v_avg, v_pending
             FROM product_stock WHERE product_id = NEW.product_id FOR UPDATE;
{_SUPERSEDED_GUARD}
           IF NEW.qty_delta < 0 AND NEW.reversal_of_movement_id IS NULL THEN
              -- SORTIE : le coût de sortie est le CMP applicable à cet instant ;
              -- provisoire, et marqué, tant que l'article attend un prix (ADR 0138).
              NEW.unit_cost := v_avg;
              NEW.cost_unknown := v_pending;
           END IF;
           IF {_PRICED_ENTRY.format(m="NEW")} THEN
              -- ENTRÉE SANS PRIX : comptée au CMP du moment, qui ne bouge donc pas.
              NEW.unit_cost := v_avg;
           END IF;

           v_new_qty := v_qty + NEW.qty_delta;
           IF v_new_qty < 0 THEN
              RAISE EXCEPTION
                 'Stock négatif interdit : produit %, disponible %, sortie demandée %',
                 NEW.product_id, v_qty, abs(NEW.qty_delta)
                 USING ERRCODE = 'CG020';
           END IF;
           IF NEW.qty_delta > 0 AND NEW.unit_cost IS NULL THEN
              RAISE EXCEPTION 'Entrée de stock sans coût unitaire : CMP indéfinissable';
           END IF;

           v_new_avg := cmp_next_avg(v_qty, v_avg, NEW.qty_delta, NEW.unit_cost,
                                     NEW.reversal_of_movement_id IS NOT NULL);

           UPDATE product_stock
              SET qty_on_hand      = v_new_qty,
                  avg_cost         = v_new_avg,
                  -- L'attente commence avec des unités sans prix, finit avec le stock.
                  cost_pending     = CASE
                                        WHEN v_new_qty = 0 THEN false
                                        WHEN NEW.cost_unknown AND NEW.qty_delta > 0 THEN true
                                        ELSE cost_pending
                                     END,
                  last_movement_at = GREATEST(COALESCE(last_movement_at, NEW.occurred_at),
                                              NEW.occurred_at)
            WHERE product_id = NEW.product_id;
           RETURN NEW;
        END $$ LANGUAGE plpgsql
"""

_REBUILD = f"""
        CREATE OR REPLACE FUNCTION rebuild_product_stock(p_company uuid)
        RETURNS TABLE (product_id uuid, qty_ecart numeric, avg_ecart numeric)
        LANGUAGE plpgsql AS $$
        DECLARE m record; v_qty numeric(14,3); v_avg numeric(14,4); v_prod uuid;
                v_cost numeric(14,4);
        BEGIN
           CREATE TEMP TABLE _rebuilt (product_id uuid PRIMARY KEY,
              qty numeric(14,3), avg numeric(14,4)) ON COMMIT DROP;
           v_prod := NULL;
           FOR m IN
              SELECT * FROM inventory_movements
                 WHERE company_id = p_company
                 ORDER BY product_id, occurred_at, id         -- ordre canonique
           LOOP
              IF v_prod IS DISTINCT FROM m.product_id THEN
                 IF v_prod IS NOT NULL THEN
                    INSERT INTO _rebuilt VALUES (v_prod, v_qty, v_avg);
                 END IF;
                 v_prod := m.product_id; v_qty := 0; v_avg := 0;
              END IF;
              v_cost := m.unit_cost;
              IF {_PRICED_ENTRY.format(m="m")} THEN
                 v_cost := v_avg;      -- entrée sans prix : le CMP ne bouge pas (ADR 0138)
              END IF;
              v_avg := cmp_next_avg(v_qty, v_avg, m.qty_delta, v_cost,
                                    m.reversal_of_movement_id IS NOT NULL);
              v_qty := v_qty + m.qty_delta;
              IF v_qty < 0 THEN
                 RAISE WARNING 'État intermédiaire négatif : produit %, mouvement % '
                               '(antidatage probable)', m.product_id, m.id;
              END IF;
           END LOOP;
           IF v_prod IS NOT NULL THEN
              INSERT INTO _rebuilt VALUES (v_prod, v_qty, v_avg);
           END IF;

           RETURN QUERY
              SELECT r.product_id, r.qty - s.qty_on_hand, r.avg - s.avg_cost
                  FROM _rebuilt r JOIN product_stock s USING (product_id)
                 WHERE r.qty <> s.qty_on_hand OR r.avg <> s.avg_cost;

           UPDATE product_stock s
                 SET qty_on_hand = r.qty, avg_cost = r.avg, recomputed_at = now()
              FROM _rebuilt r
            WHERE s.product_id = r.product_id AND s.company_id = p_company;
        END $$
"""

_REVERSAL = """
        CREATE OR REPLACE FUNCTION inv_check_reversal() RETURNS trigger AS $$
        DECLARE o inventory_movements;
        BEGIN
           IF NEW.reversal_of_movement_id IS NULL THEN RETURN NEW; END IF;
           SELECT * INTO o FROM inventory_movements
            WHERE company_id = NEW.company_id AND id = NEW.reversal_of_movement_id
            FOR SHARE;
           IF NOT FOUND THEN
              RAISE EXCEPTION 'Mouvement à annuler introuvable dans ce tenant';
           END IF;
           IF o.reversal_of_movement_id IS NOT NULL THEN
              RAISE EXCEPTION 'On ne peut pas annuler une annulation (mouvement %)', o.id;
           END IF;
           IF o.product_id <> NEW.product_id THEN
              RAISE EXCEPTION 'Le mouvement inverse doit porter sur le même produit';
           END IF;
           IF NEW.qty_delta <> -o.qty_delta THEN
              RAISE EXCEPTION 'Quantité inverse attendue % , reçue %',
                 -o.qty_delta, NEW.qty_delta;
           END IF;
           NEW.unit_cost := o.unit_cost;   -- on rend la marchandise à son coût de sortie
           {marked}
           NEW.ref_type  := o.ref_type;    -- traçabilité conservée vers l'objet métier
           NEW.ref_id    := o.ref_id;
           RETURN NEW;
        END $$ LANGUAGE plpgsql
"""

#: Le seul UPDATE accepté : coût et marque, d'« inconnu » à « connu », sous le drapeau.
#: Les colonnes générées (`net_amount`, `tax_amount`, `line_total` des lignes de vente)
#: valent NULL dans un trigger BEFORE : elles découlent des colonnes comparées.
_IGNORED = " - ".join(
    f"'{column}'"
    for column in ("unit_cost", "cost_unknown", "net_amount", "tax_amount", "line_total")
)
_VALUATION_ONLY = f"""
              current_setting('app.cost_valuation', true) = 'on'
              AND OLD.cost_unknown AND NOT NEW.cost_unknown
              AND to_jsonb(NEW) - {_IGNORED} = to_jsonb(OLD) - {_IGNORED}
"""

_IMMUTABLE = f"""
        CREATE OR REPLACE FUNCTION inv_immutable() RETURNS trigger AS $$
        BEGIN
           IF TG_OP = 'UPDATE' AND {_VALUATION_ONLY} THEN
              RETURN NEW;                -- valorisation d'un coût inconnu (ADR 0138)
           END IF;
           RAISE EXCEPTION 'inventory_movements est append-only : % interdit. '
                           'Corriger par un mouvement inverse ou un ajustement.', TG_OP
             USING ERRCODE = 'restrict_violation';
        END $$ LANGUAGE plpgsql
"""

_IMMUTABLE_BEFORE = """
        CREATE OR REPLACE FUNCTION inv_immutable() RETURNS trigger AS $$
        BEGIN
           RAISE EXCEPTION 'inventory_movements est append-only : % interdit. '
                           'Corriger par un mouvement inverse ou un ajustement.', TG_OP
             USING ERRCODE = 'restrict_violation';
        END $$ LANGUAGE plpgsql
"""

_FROZEN = """
        CREATE OR REPLACE FUNCTION sale_items_frozen() RETURNS trigger AS $$
        DECLARE v_status sale_status;
        BEGIN
           {exception}
           SELECT status INTO v_status FROM sales
            WHERE company_id = COALESCE(NEW.company_id, OLD.company_id)
              AND id = COALESCE(NEW.sale_id, OLD.sale_id);
           IF v_status <> 'draft' THEN
              RAISE EXCEPTION 'Vente % : les lignes sont figees apres confirmation',
                 COALESCE(NEW.sale_id, OLD.sale_id) USING ERRCODE = 'restrict_violation';
           END IF;
           RETURN COALESCE(NEW, OLD);
        END $$ LANGUAGE plpgsql
"""

_FROZEN_EXCEPTION = f"""IF TG_OP = 'UPDATE' AND {_VALUATION_ONLY} THEN
              RETURN NEW;                -- valorisation d'un coût inconnu (ADR 0138)
           END IF;"""

_VALUE = f"""
        CREATE FUNCTION value_unknown_cost(p_company uuid, p_product uuid, p_cost numeric)
        RETURNS TABLE (movements integer, sale_lines integer, return_lines integer,
                       sale_days date[])
        LANGUAGE plpgsql AS $$
        DECLARE
           m record;
           v_qty numeric(14,3) := 0; v_avg numeric(14,4) := 0; v_cost numeric(14,4);
           v_valued jsonb := '{{}}';
           v_moves integer := 0; v_lines integer := 0; v_returns integer := 0;
           v_days date[] := '{{}}';
           v_origin uuid;
        BEGIN
           -- Le verrou de l'article, comme toute écriture de stock : deux validations
           -- simultanées passent l'une après l'autre, la seconde ne trouve plus rien.
           PERFORM 1 FROM product_stock
            WHERE company_id = p_company AND product_id = p_product FOR UPDATE;
           IF NOT EXISTS (SELECT 1 FROM inventory_movements
                           WHERE company_id = p_company AND product_id = p_product
                             AND cost_unknown) THEN
              RETURN QUERY SELECT 0, 0, 0, v_days;
              RETURN;
           END IF;

           PERFORM set_config('app.cost_valuation', 'on', true);
           FOR m IN
              SELECT * FROM inventory_movements
               WHERE company_id = p_company AND product_id = p_product
               ORDER BY occurred_at, id                    -- l'ordre du recalcul de nuit
           LOOP
              v_cost := m.unit_cost;
              IF m.cost_unknown THEN
                 IF m.reversal_of_movement_id IS NOT NULL THEN
                    -- l'inverse reprend le coût, rejoué, de ce qu'il annule
                    v_cost := COALESCE((v_valued ->> m.reversal_of_movement_id::text)::numeric,
                                       m.unit_cost);
                 ELSIF m.qty_delta < 0 THEN
                    v_cost := v_avg;                      -- sortie : CMP rejoué
                 ELSIF m.ref_type = 'sale_return_item' THEN
                    -- un retour rentre au coût de sa ligne de vente
                    SELECT o.id INTO v_origin
                      FROM sale_return_items ri
                      JOIN inventory_movements o
                        ON o.company_id = ri.company_id AND o.ref_type = 'sale_item'
                       AND o.ref_id = ri.sale_item_id AND o.reversal_of_movement_id IS NULL
                     WHERE ri.company_id = p_company AND ri.id = m.ref_id;
                    v_cost := COALESCE((v_valued ->> v_origin::text)::numeric, m.unit_cost);
                 ELSE
                    v_cost := p_cost;                     -- entrée sans prix : le prix donné
                 END IF;
                 v_valued := v_valued || jsonb_build_object(m.id::text, v_cost);
                 UPDATE inventory_movements SET unit_cost = v_cost, cost_unknown = false
                  WHERE company_id = p_company AND id = m.id;
                 v_moves := v_moves + 1;
              END IF;
              v_avg := cmp_next_avg(v_qty, v_avg, m.qty_delta, v_cost,
                                    m.reversal_of_movement_id IS NOT NULL);
              v_qty := v_qty + m.qty_delta;
           END LOOP;

           WITH valued AS (
              UPDATE sale_items si
                 SET unit_cost = o.unit_cost, cost_unknown = false
                FROM inventory_movements o
               WHERE si.company_id = p_company AND si.product_id = p_product
                 AND si.cost_unknown
                 AND o.company_id = p_company AND o.ref_type = 'sale_item'
                 AND o.ref_id = si.id AND o.reversal_of_movement_id IS NULL
              RETURNING si.sale_id
           )
           SELECT count(*),
                  COALESCE(array_agg(DISTINCT (s.sold_at AT TIME ZONE c.timezone)::date)
                              FILTER (WHERE s.sold_at IS NOT NULL), '{{}}')
             INTO v_lines, v_days
             FROM valued v
             JOIN sales s ON s.company_id = p_company AND s.id = v.sale_id
             JOIN companies c ON c.id = s.company_id;

           UPDATE sale_return_items ri
              SET unit_cost = si.unit_cost, cost_unknown = false
             FROM sale_items si
            WHERE ri.company_id = p_company AND ri.cost_unknown
              AND si.company_id = p_company AND si.id = ri.sale_item_id
              AND si.product_id = p_product;
           GET DIAGNOSTICS v_returns = ROW_COUNT;

           UPDATE product_stock
              SET avg_cost = v_avg, cost_pending = false
            WHERE company_id = p_company AND product_id = p_product;

           PERFORM set_config('app.cost_valuation', '', true);
           RETURN QUERY SELECT v_moves, v_lines, v_returns, v_days;
        END $$
"""


def _revision_0024() -> ModuleType:
    """Les fonctions telles que la révision 0024 les a laissées, pour le retour arrière."""
    path = Path(__file__).with_name("0024_review_findings.py")
    spec = importlib.util.spec_from_file_location("_coges_rev_0024", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _event_check(event_types: Sequence[str], *, validate: bool = True) -> None:
    values = ", ".join(f"'{event}'" for event in event_types)
    suffix = "" if validate else " NOT VALID"
    op.execute(f"ALTER TABLE business_events DROP CONSTRAINT IF EXISTS {EVENT_CHECK}")
    op.execute(
        f"ALTER TABLE business_events ADD CONSTRAINT {EVENT_CHECK} "
        f"CHECK (event_type IN ({values})){suffix}"
    )


def upgrade() -> None:
    for table in MARKED:
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN cost_unknown boolean NOT NULL DEFAULT false"
        )
    op.execute(
        "ALTER TABLE product_stock ADD COLUMN cost_pending boolean NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE daily_sales_facts "
        "ADD COLUMN unknown_cost_revenue numeric(14,2) NOT NULL DEFAULT 0"
    )
    # La liste « À compléter » : peu de lignes, lues souvent.
    op.execute(
        "CREATE INDEX inv_cost_unknown ON inventory_movements (company_id, product_id) "
        "WHERE cost_unknown"
    )
    op.execute(
        "CREATE INDEX sale_items_cost_unknown ON sale_items (company_id, product_id) "
        "WHERE cost_unknown"
    )

    op.execute(_IMMUTABLE)
    op.execute(_FROZEN.format(exception=_FROZEN_EXCEPTION))
    op.execute(_REVERSAL.format(marked="NEW.cost_unknown := o.cost_unknown;"))
    op.execute(_APPLY)
    op.execute(_REBUILD)
    op.execute(_VALUE)
    _event_check(EVENTS_AFTER)


def downgrade() -> None:
    _event_check(EVENTS_BEFORE, validate=False)
    op.execute("DROP FUNCTION IF EXISTS value_unknown_cost(uuid, uuid, numeric)")
    before = _revision_0024()
    op.execute(
        before._APPLY.format(
            cmp="cmp_next_avg(v_qty, v_avg, NEW.qty_delta, NEW.unit_cost,\n"
            "                                    NEW.reversal_of_movement_id IS NOT NULL)",
            guard=before._SUPERSEDED_GUARD,
        )
    )
    op.execute(
        before._REBUILD.format(
            cmp="cmp_next_avg(v_qty, v_avg, m.qty_delta, m.unit_cost,\n"
            "                                   m.reversal_of_movement_id IS NOT NULL)"
        )
    )
    op.execute(_REVERSAL.format(marked=""))
    op.execute(_FROZEN.format(exception=""))
    op.execute(_IMMUTABLE_BEFORE)
    op.execute("DROP INDEX IF EXISTS sale_items_cost_unknown")
    op.execute("DROP INDEX IF EXISTS inv_cost_unknown")
    op.execute("ALTER TABLE daily_sales_facts DROP COLUMN unknown_cost_revenue")
    op.execute("ALTER TABLE product_stock DROP COLUMN cost_pending")
    for table in MARKED:
        op.execute(f"ALTER TABLE {table} DROP COLUMN cost_unknown")
