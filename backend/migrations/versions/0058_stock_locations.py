"""Le dépôt-réserve : un Magasin, une Réserve, et le transfert entre les deux (prompt 49,
lot F1, ADR 0148 ; amende 0004/0012).

Ajouts seuls, rétrocompatibles (ADR 0083) : l'ancienne API n'écrit aucun lieu, et chacun de
ses mouvements va au Magasin, comme avant.

- **`stock_locations`** (RLS FORCE) : un Magasin (`store`) par entreprise, toujours actif,
  au plus une Réserve (`reserve`) active (index partiels). Le Magasin de chaque entreprise
  existante est créé ici ; celui d'une entreprise nouvelle naît avec elle, par le trigger
  `companies_create_store` (comme l'essai de l'ADR 0091) : un seul chemin, quelle que soit
  la porte (ligne de commande, inscription, tests).
- **`product_location_stock`** (RLS FORCE) : la quantité de chaque article dans chaque
  lieu, jamais négative. Remplie depuis `product_stock` (tout est au Magasin), puis tenue
  par `t20_inv_apply` sous le même verrou que le total. `product_stock` reste le **total** :
  quantité, coût moyen (un seul par article) et valeur.
- **`inventory_movements.location_id`** : le Magasin pour tout l'historique, puis `NOT NULL`.
  Un mouvement sans lieu (l'ancien code) reçoit le Magasin dans `t20_inv_apply`, qui passe
  avant la vérification `NOT NULL`. Un inverse reprend le lieu de son origine
  (`t10_inv_check_reversal`) : l'annulation d'une vente rend la marchandise là d'où elle
  est sortie.
- **Transfert** = une paire de mouvements `transfer_out` (−N au départ) et `transfer_in`
  (+N à l'arrivée), rattachés à une ligne de `stock_transfer_lines` (`ref_type =
  'transfer_line'`). Leur somme vaut zéro : ni le total, ni le coût moyen, ni la valeur, ni
  le stock du soir rejoué ne bougent. Le trigger les timbre au coût moyen du moment (et à
  sa marque « inconnu », ADR 0138), les date de l'instant, vérifie chacun contre sa ligne
  (`CG072`), et un contrôle au COMMIT exige la paire complète. Un lieu ne descend jamais
  sous zéro (`CG070`) ; un lieu inconnu, fermé ou absent refuse (`CG071`).
- `rebuild_product_stock` saute les transferts pour le coût moyen, recalcule chaque lieu et
  rend `location_ecart` ; `value_unknown_cost` timbre les transferts au coût rejoué.
- `products.store_reorder_point` : le seuil Magasin, facultatif.
- Droit `inventory:transfer` (verbe `transfer`), donné au gérant de chaque entreprise, avec
  une ligne d'audit critique par rôle.

Descente : les transferts sont retirés du journal (leur somme est nulle, les totaux ne
bougent pas), les valeurs de l'ENUM restent (comme la révision 0008).
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANALYTICS_ROLE = "coges_analytics"
NEW_TABLES = (
    "stock_locations",
    "product_location_stock",
    "stock_transfers",
    "stock_transfer_lines",
)

_REF_TYPES_BEFORE = (
    "sale_item",
    "sale_return_item",
    "manual",
    "import",
    "initial",
    "supplier_debt",
)
_REF_TYPES_AFTER = (*_REF_TYPES_BEFORE, "transfer_line")

#: Verbes de `permissions.action` après la révision 0056.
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
)
ACTIONS_AFTER = (*ACTIONS_BEFORE, "transfer")
TRANSFER_PERMISSION = "inventory:transfer"

#: `type::text` : la valeur nouvelle de l'ENUM ne peut pas servir de littéral dans la
#: transaction qui l'ajoute ; comparée en texte, elle n'est pas « utilisée ».
_SIGN_AFTER = """
    (type::text IN ('initial','purchase_in','customer_return_in','transfer_in') AND qty_delta > 0)
 OR (type::text IN ('sale_out','supplier_return_out','loss','transfer_out') AND qty_delta < 0)
 OR (type::text = 'adjustment')
"""
_SIGN_BEFORE = """
    (type IN ('initial','purchase_in','customer_return_in') AND qty_delta > 0)
 OR (type IN ('sale_out','supplier_return_out','loss')      AND qty_delta < 0)
 OR (type = 'adjustment')
"""

_TRANSFER_TYPES = "('transfer_out','transfer_in')"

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

_PRICED_ENTRY = (
    "NEW.cost_unknown AND NEW.qty_delta > 0 AND NEW.reversal_of_movement_id IS NULL "
    "AND NEW.ref_type IS DISTINCT FROM 'sale_return_item'"
)

_APPLY = (
    """
        CREATE OR REPLACE FUNCTION inv_apply_movement() RETURNS trigger AS $$
        DECLARE
           v_tracked boolean;
           v_qty numeric(14,3); v_avg numeric(14,4); v_pending boolean;
           v_new_qty numeric(14,3); v_new_avg numeric(14,4);
           v_origin_created timestamptz; v_origin_occurred timestamptz;
           v_active boolean; v_loc_qty numeric(14,3);
           v_line_product uuid; v_line_qty numeric(14,3); v_from uuid; v_to uuid;
           v_transfer boolean := NEW.type::text IN """
    + _TRANSFER_TYPES
    + """;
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

           -- LIEU : sans lieu (l'ancien code), le Magasin (ADR 0148).
           IF NEW.location_id IS NULL THEN
              SELECT id INTO NEW.location_id FROM stock_locations
               WHERE company_id = NEW.company_id AND kind = 'store';
              IF NEW.location_id IS NULL THEN
                 RAISE EXCEPTION 'Aucun magasin pour l''entreprise %', NEW.company_id
                    USING ERRCODE = 'CG071';
              END IF;
           END IF;
           SELECT is_active INTO v_active FROM stock_locations
            WHERE company_id = NEW.company_id AND id = NEW.location_id;
           IF NOT FOUND THEN
              RAISE EXCEPTION 'Lieu % inconnu dans ce tenant', NEW.location_id
                 USING ERRCODE = 'CG071';
           END IF;
           IF NOT v_active AND NEW.qty_delta > 0 THEN
              RAISE EXCEPTION 'Lieu % fermé : rien n''y entre', NEW.location_id
                 USING ERRCODE = 'CG071';
           END IF;

           -- TRANSFERT : chaque moitié de la paire suit sa ligne, à l'instant.
           IF v_transfer THEN
              IF NEW.ref_type IS DISTINCT FROM 'transfer_line'
                 OR NEW.reversal_of_movement_id IS NOT NULL THEN
                 RAISE EXCEPTION 'Un transfert porte sa ligne de transfert'
                    USING ERRCODE = 'CG072';
              END IF;
              SELECT l.product_id, l.qty, t.from_location_id, t.to_location_id
                INTO v_line_product, v_line_qty, v_from, v_to
                FROM stock_transfer_lines l
                JOIN stock_transfers t ON t.company_id = l.company_id AND t.id = l.transfer_id
               WHERE l.company_id = NEW.company_id AND l.id = NEW.ref_id;
              IF NOT FOUND OR v_line_product <> NEW.product_id
                 OR (NEW.type::text = 'transfer_out'
                     AND (NEW.location_id <> v_from OR NEW.qty_delta <> -v_line_qty))
                 OR (NEW.type::text = 'transfer_in'
                     AND (NEW.location_id <> v_to OR NEW.qty_delta <> v_line_qty)) THEN
                 RAISE EXCEPTION 'Mouvement de transfert différent de sa ligne %', NEW.ref_id
                    USING ERRCODE = 'CG072';
              END IF;
              NEW.occurred_at := now();
           ELSIF NEW.ref_type = 'transfer_line' THEN
              RAISE EXCEPTION 'Seul un transfert porte une ligne de transfert'
                 USING ERRCODE = 'CG072';
           END IF;

           INSERT INTO product_stock (product_id, company_id, qty_on_hand, avg_cost)
           VALUES (NEW.product_id, NEW.company_id, 0, 0)
           ON CONFLICT (product_id) DO NOTHING;

           -- verrou de ligne : sérialise deux caisses sur le même article (T38) ; le
           -- verrou du lieu se prend ensuite, toujours dans cet ordre.
           SELECT qty_on_hand, avg_cost, cost_pending INTO v_qty, v_avg, v_pending
             FROM product_stock WHERE product_id = NEW.product_id FOR UPDATE;

           INSERT INTO product_location_stock (company_id, product_id, location_id, qty_on_hand)
           VALUES (NEW.company_id, NEW.product_id, NEW.location_id, 0)
           ON CONFLICT (product_id, location_id) DO NOTHING;
           SELECT qty_on_hand INTO v_loc_qty FROM product_location_stock
            WHERE product_id = NEW.product_id AND location_id = NEW.location_id FOR UPDATE;

           IF v_transfer THEN
              IF v_loc_qty + NEW.qty_delta < 0 THEN
                 RAISE EXCEPTION
                    'Stock du lieu insuffisant : produit %, lieu %, disponible %, demandé %',
                    NEW.product_id, NEW.location_id, v_loc_qty, abs(NEW.qty_delta)
                    USING ERRCODE = 'CG070';
              END IF;
              -- Un déplacement : ni le total, ni le coût moyen, ni la valeur ne bougent.
              NEW.unit_cost := v_avg;
              NEW.cost_unknown := v_pending;
              UPDATE product_location_stock
                 SET qty_on_hand = v_loc_qty + NEW.qty_delta, updated_at = now()
               WHERE product_id = NEW.product_id AND location_id = NEW.location_id;
              RETURN NEW;
           END IF;
"""
    + _SUPERSEDED_GUARD
    + """
           IF NEW.qty_delta < 0 AND NEW.reversal_of_movement_id IS NULL THEN
              -- SORTIE : le coût de sortie est le CMP applicable à cet instant ;
              -- provisoire, et marqué, tant que l'article attend un prix (ADR 0138).
              NEW.unit_cost := v_avg;
              NEW.cost_unknown := v_pending;
           END IF;
           IF """
    + _PRICED_ENTRY
    + """ THEN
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
           IF v_loc_qty + NEW.qty_delta < 0 THEN
              RAISE EXCEPTION
                 'Stock du lieu insuffisant : produit %, lieu %, disponible %, demandé %',
                 NEW.product_id, NEW.location_id, v_loc_qty, abs(NEW.qty_delta)
                 USING ERRCODE = 'CG070';
           END IF;
           IF NEW.qty_delta > 0 AND NEW.unit_cost IS NULL THEN
              RAISE EXCEPTION 'Entrée de stock sans coût unitaire : CMP indéfinissable';
           END IF;

           v_new_avg := cmp_next_avg(v_qty, v_avg, NEW.qty_delta, NEW.unit_cost,
                                     NEW.reversal_of_movement_id IS NOT NULL);

           UPDATE product_stock
              SET qty_on_hand      = v_new_qty,
                  avg_cost         = v_new_avg,
                  cost_pending     = CASE
                                        WHEN v_new_qty = 0 THEN false
                                        WHEN NEW.cost_unknown AND NEW.qty_delta > 0 THEN true
                                        ELSE cost_pending
                                     END,
                  last_movement_at = GREATEST(COALESCE(last_movement_at, NEW.occurred_at),
                                              NEW.occurred_at)
            WHERE product_id = NEW.product_id;
           UPDATE product_location_stock
              SET qty_on_hand = v_loc_qty + NEW.qty_delta, updated_at = now()
            WHERE product_id = NEW.product_id AND location_id = NEW.location_id;
           RETURN NEW;
        END $$ LANGUAGE plpgsql
"""
)

_REBUILD = (
    """
        CREATE FUNCTION rebuild_product_stock(p_company uuid)
        RETURNS TABLE (product_id uuid, qty_ecart numeric, avg_ecart numeric,
                       location_ecart numeric)
        LANGUAGE plpgsql AS $$
        #variable_conflict use_column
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
              -- Un transfert déplace : il ne compte ni pour le total ni pour le CMP.
              CONTINUE WHEN m.type::text IN """
    + _TRANSFER_TYPES
    + """;
              v_cost := m.unit_cost;
              IF m.cost_unknown AND m.qty_delta > 0 AND m.reversal_of_movement_id IS NULL
                 AND m.ref_type IS DISTINCT FROM 'sale_return_item' THEN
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

           -- Chaque lieu : la somme de ses mouvements, transferts compris (l'ordre n'y
           -- change rien).
           CREATE TEMP TABLE _rebuilt_loc ON COMMIT DROP AS
              SELECT im.product_id, im.location_id, sum(im.qty_delta) AS qty
                FROM inventory_movements im
               WHERE im.company_id = p_company
               GROUP BY im.product_id, im.location_id;

           RETURN QUERY
              WITH loc AS (
                 SELECT coalesce(r.product_id, s.product_id) AS pid,
                        sum(abs(coalesce(r.qty, 0) - coalesce(s.qty_on_hand, 0))) AS gap
                   FROM _rebuilt_loc r
                   FULL JOIN (SELECT pls.product_id, pls.location_id, pls.qty_on_hand
                                FROM product_location_stock pls
                               WHERE pls.company_id = p_company) s
                     ON s.product_id = r.product_id AND s.location_id = r.location_id
                  GROUP BY 1
              )
              SELECT s.product_id, r.qty - s.qty_on_hand, r.avg - s.avg_cost,
                     coalesce(l.gap, 0)::numeric
                FROM _rebuilt r
                JOIN product_stock s ON s.product_id = r.product_id
                LEFT JOIN loc l ON l.pid = r.product_id
               WHERE r.qty <> s.qty_on_hand OR r.avg <> s.avg_cost
                  OR coalesce(l.gap, 0) <> 0;

           UPDATE product_stock s
                 SET qty_on_hand = r.qty, avg_cost = r.avg, recomputed_at = now()
              FROM _rebuilt r
            WHERE s.product_id = r.product_id AND s.company_id = p_company;

           INSERT INTO product_location_stock AS pls
                  (company_id, product_id, location_id, qty_on_hand)
           SELECT p_company, r.product_id, r.location_id, r.qty FROM _rebuilt_loc r
           ON CONFLICT ON CONSTRAINT product_location_stock_pkey
           DO UPDATE SET
              qty_on_hand = EXCLUDED.qty_on_hand, updated_at = now()
            WHERE pls.qty_on_hand <> EXCLUDED.qty_on_hand;
           UPDATE product_location_stock pls SET qty_on_hand = 0, updated_at = now()
            WHERE pls.company_id = p_company AND pls.qty_on_hand <> 0
              AND NOT EXISTS (SELECT 1 FROM _rebuilt_loc r
                               WHERE r.product_id = pls.product_id
                                 AND r.location_id = pls.location_id);
        END $$
"""
)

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
           IF o.type::text IN ('transfer_out','transfer_in') THEN
              RAISE EXCEPTION 'Un transfert ne s''annule pas : faites le transfert inverse'
                 USING ERRCODE = 'CG072';
           END IF;
           IF o.product_id <> NEW.product_id THEN
              RAISE EXCEPTION 'Le mouvement inverse doit porter sur le même produit';
           END IF;
           IF NEW.qty_delta <> -o.qty_delta THEN
              RAISE EXCEPTION 'Quantité inverse attendue % , reçue %',
                 -o.qty_delta, NEW.qty_delta;
           END IF;
           NEW.unit_cost := o.unit_cost;   -- on rend la marchandise à son coût de sortie
           NEW.cost_unknown := o.cost_unknown;
           NEW.location_id := o.location_id;   -- et là d'où elle est partie (ADR 0148)
           NEW.ref_type  := o.ref_type;    -- traçabilité conservée vers l'objet métier
           NEW.ref_id    := o.ref_id;
           RETURN NEW;
        END $$ LANGUAGE plpgsql
"""

#: Le rejeu d'un coût inconnu (ADR 0138) : un transfert prend le coût moyen rejoué, sans
#: compter pour lui.
_VALUE_ANCHOR = "              v_cost := m.unit_cost;\n              IF m.cost_unknown THEN"
_VALUE_TRANSFER = (
    """              IF m.type::text IN """
    + _TRANSFER_TYPES
    + """ THEN
                 IF m.cost_unknown THEN
                    UPDATE inventory_movements SET unit_cost = v_avg, cost_unknown = false
                     WHERE company_id = p_company AND id = m.id;
                    v_moves := v_moves + 1;
                 END IF;
                 CONTINUE;
              END IF;
"""
)

_STORE_FOR_NEW_COMPANY = """
        CREATE FUNCTION companies_create_store() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
           INSERT INTO stock_locations (company_id, name, kind) VALUES (NEW.id, 'Magasin', 'store');
           RETURN NULL;
        END $$
"""

_LOCATION_GUARD = """
        CREATE FUNCTION stock_locations_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
           IF NEW.company_id <> OLD.company_id OR NEW.kind <> OLD.kind
              OR NEW.created_at <> OLD.created_at THEN
              RAISE EXCEPTION 'Un lieu ne change ni d''entreprise ni de nature'
                 USING ERRCODE = 'CG071';
           END IF;
           IF OLD.is_active AND NOT NEW.is_active AND EXISTS (
                 SELECT 1 FROM product_location_stock
                  WHERE company_id = OLD.company_id AND location_id = OLD.id
                    AND qty_on_hand > 0) THEN
              RAISE EXCEPTION 'Un lieu qui contient du stock ne se ferme pas'
                 USING ERRCODE = 'CG071';
           END IF;
           RETURN NEW;
        END $$
"""

_TRANSFER_FROZEN = """
        CREATE FUNCTION stock_transfers_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
           RAISE EXCEPTION '% est append-only : % interdit', TG_TABLE_NAME, TG_OP
              USING ERRCODE = 'restrict_violation';
        END $$
"""

#: Au COMMIT : chaque ligne de transfert a ses deux moitiés (chacune déjà vérifiée par
#: `t20_inv_apply`, et une seule de chaque type par l'index `inv_transfer_pair_uq`).
_TRANSFER_PAIR = """
        CREATE FUNCTION stock_transfer_lines_paired() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
           IF (SELECT count(*) FROM inventory_movements
                WHERE company_id = NEW.company_id AND ref_type = 'transfer_line'
                  AND ref_id = NEW.id AND reversal_of_movement_id IS NULL) <> 2 THEN
              RAISE EXCEPTION 'Transfert incomplet : ligne % sans ses deux mouvements', NEW.id
                 USING ERRCODE = 'CG072';
           END IF;
           RETURN NULL;
        END $$
"""

_FOR_EACH_COMPANY = """
DO $$
DECLARE
   v_company uuid;
   v_companies uuid[];
   v_role record;
BEGIN
   SELECT coalesce(array_agg(id), '{}') INTO v_companies FROM companies;
   FOREACH v_company IN ARRAY v_companies LOOP
      PERFORM set_config('app.company_id', v_company::text, true);
      BODY
   END LOOP;
END $$
"""

_GRANT_MANAGERS = f"""
      FOR v_role IN
         SELECT r.id FROM roles r
          WHERE r.company_id = v_company AND r.is_system AND r.name = 'gerant'
            AND NOT EXISTS (
               SELECT 1 FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id
                WHERE rp.company_id = v_company AND rp.role_id = r.id
                  AND p.code = '{TRANSFER_PERMISSION}')
      LOOP
         INSERT INTO role_permissions (company_id, role_id, permission_id)
         SELECT v_company, v_role.id, p.id FROM permissions p
          WHERE p.code = '{TRANSFER_PERMISSION}';
         INSERT INTO audit_logs
            (company_id, actor_user_id, action, entity_table, entity_id, diff)
         VALUES (v_company, NULL, 'update', 'roles', v_role.id,
                 jsonb_build_object(
                    'source', '0058',
                    'reason', 'ADR 0148 : transférer entre le magasin et la réserve',
                    'added', jsonb_build_array('{TRANSFER_PERMISSION}')));
      END LOOP;
"""

_REVOKE_TRANSFER = f"""
      DELETE FROM role_permissions rp
       USING permissions p
       WHERE rp.company_id = v_company AND p.id = rp.permission_id
         AND p.code = '{TRANSFER_PERMISSION}';
"""

#: Tables d'entreprise lues ou écrites par le remplissage, sous RLS FORCE (le propriétaire
#: n'a pas de contexte d'entreprise pendant la migration).
_BACKFILL_TABLES = (
    "companies",
    "inventory_movements",
    "product_stock",
    "stock_locations",
    "product_location_stock",
    "roles",
    "role_permissions",
)


def _revision(number: str, name: str) -> ModuleType:
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(f"_coges_rev_{number}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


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


def _no_force(tables: Sequence[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")


def _force(tables: Sequence[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _ref_type_check(values: Sequence[str]) -> None:
    op.execute("ALTER TABLE inventory_movements DROP CONSTRAINT inventory_movements_ref_type_check")
    op.execute(
        "ALTER TABLE inventory_movements ADD CONSTRAINT inventory_movements_ref_type_check "
        f"CHECK (ref_type IN ({_quoted(values)}))"
    )


def _action_check(actions: Sequence[str]) -> None:
    op.execute("ALTER TABLE permissions DROP CONSTRAINT IF EXISTS permissions_action_check")
    op.execute(
        "ALTER TABLE permissions ADD CONSTRAINT permissions_action_check "
        f"CHECK (action IN ({_quoted(actions)}))"
    )


def _idempotence_index(excluded: Sequence[str]) -> None:
    op.execute("DROP INDEX inv_ref_idempotence")
    op.execute(
        f"""
        CREATE UNIQUE INDEX inv_ref_idempotence
           ON inventory_movements (company_id, ref_type, ref_id)
         WHERE ref_id IS NOT NULL AND reversal_of_movement_id IS NULL
           AND ref_type NOT IN ({_quoted(excluded)})
        """
    )


def _tables() -> None:
    op.execute(
        """
        CREATE TABLE stock_locations (
           id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
           company_id  uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           name        text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 60),
           kind        text NOT NULL CHECK (kind IN ('store', 'reserve')),
           is_active   boolean NOT NULL DEFAULT true,
           created_at  timestamptz NOT NULL DEFAULT now(),
           CONSTRAINT stock_locations_tenant_uq UNIQUE (company_id, id),
           CONSTRAINT stock_locations_store_active CHECK (kind <> 'store' OR is_active)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX stock_locations_one_store ON stock_locations (company_id) "
        "WHERE kind = 'store'"
    )
    # Au plus une Réserve active dans cette version : retirer cet index suffira à en
    # ouvrir d'autres (ADR 0148).
    op.execute(
        "CREATE UNIQUE INDEX stock_locations_one_reserve ON stock_locations (company_id) "
        "WHERE kind = 'reserve' AND is_active"
    )
    op.execute(
        """
        CREATE TABLE product_location_stock (
           product_id   uuid NOT NULL,
           location_id  uuid NOT NULL,
           company_id   uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           qty_on_hand  numeric(14,3) NOT NULL DEFAULT 0 CHECK (qty_on_hand >= 0),
           updated_at   timestamptz NOT NULL DEFAULT now(),
           CONSTRAINT product_location_stock_pkey PRIMARY KEY (product_id, location_id),
           CONSTRAINT product_location_stock_stock_fk FOREIGN KEY (company_id, product_id)
             REFERENCES product_stock (company_id, product_id) ON DELETE RESTRICT,
           CONSTRAINT product_location_stock_location_fk FOREIGN KEY (company_id, location_id)
             REFERENCES stock_locations (company_id, id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX product_location_stock_location "
        "ON product_location_stock (company_id, location_id)"
    )
    op.execute(
        """
        CREATE TABLE stock_transfers (
           id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
           company_id        uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           from_location_id  uuid NOT NULL,
           to_location_id    uuid NOT NULL,
           note              text CHECK (char_length(note) <= 500),
           created_by        uuid,
           created_at        timestamptz NOT NULL DEFAULT now(),
           CONSTRAINT stock_transfers_tenant_uq UNIQUE (company_id, id),
           CONSTRAINT stock_transfers_two_places CHECK (from_location_id <> to_location_id),
           CONSTRAINT stock_transfers_from_fk FOREIGN KEY (company_id, from_location_id)
             REFERENCES stock_locations (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_transfers_to_fk FOREIGN KEY (company_id, to_location_id)
             REFERENCES stock_locations (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_transfers_creator_fk FOREIGN KEY (company_id, created_by)
             REFERENCES users (company_id, id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX stock_transfers_recent ON stock_transfers (company_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TABLE stock_transfer_lines (
           id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
           company_id   uuid NOT NULL REFERENCES companies (id) ON DELETE RESTRICT,
           transfer_id  uuid NOT NULL,
           product_id   uuid NOT NULL,
           qty          numeric(14,3) NOT NULL CHECK (qty > 0),
           CONSTRAINT stock_transfer_lines_tenant_uq UNIQUE (company_id, id),
           CONSTRAINT stock_transfer_lines_product_uq UNIQUE (company_id, transfer_id, product_id),
           CONSTRAINT stock_transfer_lines_transfer_fk FOREIGN KEY (company_id, transfer_id)
             REFERENCES stock_transfers (company_id, id) ON DELETE RESTRICT,
           CONSTRAINT stock_transfer_lines_product_fk FOREIGN KEY (company_id, product_id)
             REFERENCES products (company_id, id) ON DELETE RESTRICT
        )
        """
    )
    for table in NEW_TABLES:
        _rls(table)
        op.execute(f"REVOKE ALL ON {table} FROM {ANALYTICS_ROLE}")

    op.execute(_LOCATION_GUARD)
    op.execute(
        "CREATE TRIGGER stock_locations_guard BEFORE UPDATE ON stock_locations "
        "FOR EACH ROW EXECUTE FUNCTION stock_locations_guard()"
    )
    op.execute(_TRANSFER_FROZEN)
    for table in ("stock_transfers", "stock_transfer_lines"):
        op.execute(
            f"CREATE TRIGGER {table}_frozen BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION stock_transfers_frozen()"
        )
    op.execute(_TRANSFER_PAIR)
    op.execute(
        "CREATE CONSTRAINT TRIGGER stock_transfer_lines_paired "
        "AFTER INSERT ON stock_transfer_lines DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION stock_transfer_lines_paired()"
    )
    op.execute(_STORE_FOR_NEW_COMPANY)
    op.execute(
        "CREATE TRIGGER companies_create_store AFTER INSERT ON companies "
        "FOR EACH ROW EXECUTE FUNCTION companies_create_store()"
    )


def upgrade() -> None:
    op.execute("ALTER TYPE movement_type ADD VALUE IF NOT EXISTS 'transfer_out'")
    op.execute("ALTER TYPE movement_type ADD VALUE IF NOT EXISTS 'transfer_in'")
    _tables()

    op.execute("ALTER TABLE inventory_movements ADD COLUMN location_id uuid")
    op.execute(
        "ALTER TABLE products ADD COLUMN store_reorder_point numeric(14,3), "
        "ADD CONSTRAINT products_store_reorder_point_check "
        "CHECK (store_reorder_point IS NULL OR store_reorder_point >= 0)"
    )

    # ------------------------------------------------- un Magasin par entreprise
    _no_force(_BACKFILL_TABLES)
    op.execute(
        "INSERT INTO stock_locations (company_id, name, kind) "
        "SELECT id, 'Magasin', 'store' FROM companies"
    )
    op.execute("ALTER TABLE inventory_movements DISABLE TRIGGER inv_no_update")
    op.execute(
        """
        UPDATE inventory_movements m SET location_id = l.id
          FROM stock_locations l
         WHERE l.company_id = m.company_id AND l.kind = 'store'
        """
    )
    op.execute("ALTER TABLE inventory_movements ENABLE TRIGGER inv_no_update")
    op.execute(
        """
        INSERT INTO product_location_stock (company_id, product_id, location_id, qty_on_hand)
        SELECT s.company_id, s.product_id, l.id, s.qty_on_hand
          FROM product_stock s
          JOIN stock_locations l ON l.company_id = s.company_id AND l.kind = 'store'
        """
    )
    op.execute("ALTER TABLE inventory_movements ALTER COLUMN location_id SET NOT NULL")
    op.execute(
        "ALTER TABLE inventory_movements ADD CONSTRAINT inv_location_fk "
        "FOREIGN KEY (company_id, location_id) REFERENCES stock_locations (company_id, id) "
        "ON DELETE RESTRICT"
    )

    op.execute("ALTER TABLE inventory_movements DROP CONSTRAINT inv_sign_coherent")
    op.execute(
        f"ALTER TABLE inventory_movements ADD CONSTRAINT inv_sign_coherent CHECK ({_SIGN_AFTER})"
    )
    _ref_type_check(_REF_TYPES_AFTER)
    _idempotence_index(("supplier_debt", "transfer_line"))
    op.execute(
        """
        CREATE UNIQUE INDEX inv_transfer_pair_uq
           ON inventory_movements (company_id, ref_id, type)
         WHERE ref_type = 'transfer_line' AND reversal_of_movement_id IS NULL
        """
    )

    op.execute(_REVERSAL)
    op.execute(_APPLY)
    op.execute("DROP FUNCTION rebuild_product_stock(uuid)")
    op.execute(_REBUILD)
    before = _revision("0050", "0050_unknown_purchase_cost.py")
    assert _VALUE_ANCHOR in before._VALUE
    op.execute(
        before._VALUE.replace(
            "CREATE FUNCTION value_unknown_cost", "CREATE OR REPLACE FUNCTION value_unknown_cost"
        ).replace(_VALUE_ANCHOR, _VALUE_TRANSFER + _VALUE_ANCHOR)
    )

    # -------------------------------------------------------------------- droit
    _action_check(ACTIONS_AFTER)
    op.execute(
        "INSERT INTO permissions (code, resource, action) "
        f"VALUES ('{TRANSFER_PERMISSION}', 'inventory', 'transfer')"
    )
    op.execute(_FOR_EACH_COMPANY.replace("BODY", _GRANT_MANAGERS))
    _force(_BACKFILL_TABLES)


def downgrade() -> None:
    before = _revision("0050", "0050_unknown_purchase_cost.py")
    _no_force(_BACKFILL_TABLES)
    op.execute(_FOR_EACH_COMPANY.replace("BODY", _REVOKE_TRANSFER))
    op.execute(f"DELETE FROM permissions WHERE code = '{TRANSFER_PERMISSION}'")
    _action_check(ACTIONS_BEFORE)

    # Les transferts quittent le journal : leur somme est nulle, les totaux restent.
    op.execute("ALTER TABLE inventory_movements DISABLE TRIGGER inv_no_delete")
    op.execute("DELETE FROM inventory_movements WHERE type::text IN ('transfer_out','transfer_in')")
    op.execute("ALTER TABLE inventory_movements ENABLE TRIGGER inv_no_delete")
    _force(_BACKFILL_TABLES)

    op.execute(
        before._VALUE.replace(
            "CREATE FUNCTION value_unknown_cost", "CREATE OR REPLACE FUNCTION value_unknown_cost"
        )
    )
    op.execute("DROP FUNCTION rebuild_product_stock(uuid)")
    op.execute(before._REBUILD)
    op.execute(before._APPLY)
    op.execute(before._REVERSAL.format(marked="NEW.cost_unknown := o.cost_unknown;"))

    op.execute("DROP INDEX inv_transfer_pair_uq")
    _idempotence_index(("supplier_debt",))
    _ref_type_check(_REF_TYPES_BEFORE)
    op.execute("ALTER TABLE inventory_movements DROP CONSTRAINT inv_sign_coherent")
    op.execute(
        f"ALTER TABLE inventory_movements ADD CONSTRAINT inv_sign_coherent CHECK ({_SIGN_BEFORE})"
    )
    op.execute("ALTER TABLE inventory_movements DROP CONSTRAINT inv_location_fk")
    op.execute("ALTER TABLE inventory_movements DROP COLUMN location_id")
    op.execute(
        "ALTER TABLE products DROP CONSTRAINT products_store_reorder_point_check, "
        "DROP COLUMN store_reorder_point"
    )

    op.execute("DROP TRIGGER companies_create_store ON companies")
    op.execute("DROP FUNCTION companies_create_store()")
    op.execute("DROP TABLE stock_transfer_lines")
    op.execute("DROP TABLE stock_transfers")
    op.execute("DROP FUNCTION stock_transfer_lines_paired()")
    op.execute("DROP FUNCTION stock_transfers_frozen()")
    op.execute("DROP TABLE product_location_stock")
    op.execute("DROP TABLE stock_locations")
    op.execute("DROP FUNCTION stock_locations_guard()")
