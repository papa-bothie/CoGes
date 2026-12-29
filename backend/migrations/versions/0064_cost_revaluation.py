"""Changer le prix d'achat recompte tout de suite le stock (prompt 57, ADR 0156).

Ajouts seuls, rétrocompatibles (ADR 0083) : l'ancienne API n'écrit jamais ce mouvement.

- **`cost_revaluation`** : un mouvement de quantité 0 qui fixe le coût moyen de l'article à
  `unit_cost`. Écrit sous le verrou de l'article, il porte l'ancien coût moyen
  (`previous_unit_cost`, posé par le trigger) et un motif facultatif (`cost_reason`). Lui
  seul peut avoir une quantité nulle. Refusé (`CG076`) sans stock, ou sur un article dont
  le prix d'achat est inconnu : ce chemin reste celui de l'ADR 0138.
- Il est daté **après** tout mouvement déjà écrit de l'article (l'horloge, pas le début de
  la transaction) : `rebuild_product_stock` le rejoue à la place où il a été appliqué.
- Une entrée datée d'avant lui, mais arrivée après, change la quantité et laisse le coût
  moyen : le recalcul, qui la range avant, retrouve le même chiffre.
- Il ne s'annule pas (`CG076`) : on change de nouveau le prix.
- `value_unknown_cost` le rejoue aussi. Douzième événement `cost.revalued`.

Retour arrière : ces mouvements et leurs événements partent, donc le recalcul de nuit revient au
coût moyen d'avant.

Revision ID: 0064
Revises: 0063
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from alembic import op

revision: str = "0064"
down_revision: str | None = "0063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT = "cost.revalued"

#: `previous_unit_cost` n'existe que sur ce mouvement (`inv_revaluation_coherent`) : il sert
#: de repère, car la valeur nouvelle de l'ENUM ne peut pas être un littéral dans la
#: transaction qui l'ajoute.
_IS_REVALUATION = "previous_unit_cost IS NOT NULL"

_APPLY_ANCHOR = "           IF v_transfer THEN\n              IF v_loc_qty + NEW.qty_delta < 0 THEN"
_APPLY_REVALUATION = """
           IF NEW.type::text = 'cost_revaluation' THEN
              IF v_qty <= 0 OR v_pending THEN
                 RAISE EXCEPTION 'Rien à recompter : produit %, stock %, prix en attente %',
                    NEW.product_id, v_qty, v_pending USING ERRCODE = 'CG076';
              END IF;
              NEW.previous_unit_cost := v_avg;
              NEW.cost_unknown := false;
              -- Après tout ce qui est déjà écrit : le recalcul suit le même ordre.
              SELECT GREATEST(clock_timestamp(), max(m.occurred_at) + interval '1 microsecond')
                INTO NEW.occurred_at
                FROM inventory_movements m
               WHERE m.company_id = NEW.company_id AND m.product_id = NEW.product_id;
              UPDATE product_stock SET avg_cost = NEW.unit_cost
               WHERE product_id = NEW.product_id;
              RETURN NEW;
           END IF;
"""

_AVG_ANCHOR = """                                     NEW.reversal_of_movement_id IS NOT NULL);
"""
_AVG_KEPT = f"""           IF EXISTS (SELECT 1 FROM inventory_movements m
                       WHERE m.company_id = NEW.company_id AND m.product_id = NEW.product_id
                         AND m.{_IS_REVALUATION}
                         AND m.occurred_at >= NEW.occurred_at) THEN
              -- Daté d'avant un changement de prix d'achat : le coût fixé depuis tient.
              v_new_avg := v_avg;
           END IF;
"""

_REPLAY_ANCHOR = "              v_cost := m.unit_cost;\n"
_REPLAY = f"""              IF m.{_IS_REVALUATION} THEN
                 v_avg := m.unit_cost;      -- prix d'achat changé (ADR 0156)
                 CONTINUE;
              END IF;
"""

_REVERSAL_ANCHOR = "           IF o.product_id <> NEW.product_id THEN"
_REVERSAL_REFUSED = """           IF o.type::text = 'cost_revaluation' THEN
              RAISE EXCEPTION 'Un prix d''achat changé ne s''annule pas : changez-le de nouveau'
                 USING ERRCODE = 'CG076';
           END IF;
"""


def _revision(number: str, name: str) -> ModuleType:
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(f"_coges_rev_{number}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _insert(source: str, anchor: str, extra: str, *, after: bool = False) -> str:
    """Le texte d'une fonction avec `extra` avant (ou après) un repère unique."""
    assert source.count(anchor) == 1, f"repère introuvable ou multiple : {anchor!r}"
    return source.replace(anchor, anchor + extra if after else extra + anchor)


def _replace_function(source: str) -> str:
    return source.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")


def _value_0058(before: ModuleType, origin: ModuleType) -> str:
    """`value_unknown_cost` telle que la révision 0058 l'a laissée."""
    source: str = origin._VALUE
    return _insert(source, before._VALUE_ANCHOR, before._VALUE_TRANSFER)


def _event_check(events: Sequence[str]) -> None:
    values = ", ".join(f"'{event}'" for event in events)
    name = "business_events_event_type_check"
    op.execute(f"ALTER TABLE business_events DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        f"ALTER TABLE business_events ADD CONSTRAINT {name} CHECK (event_type IN ({values}))"
    )


def upgrade() -> None:
    before = _revision("0058", "0058_stock_locations.py")
    origin = _revision("0050", "0050_unknown_purchase_cost.py")

    op.execute("ALTER TYPE movement_type ADD VALUE IF NOT EXISTS 'cost_revaluation'")
    op.execute(
        "ALTER TABLE inventory_movements "
        "ADD COLUMN previous_unit_cost numeric(14,4) CHECK (previous_unit_cost >= 0), "
        "ADD COLUMN cost_reason text "
        "CHECK (cost_reason IN ('typing_error', 'supplier_price', 'other'))"
    )
    op.execute(
        "ALTER TABLE inventory_movements "
        "DROP CONSTRAINT inventory_movements_qty_delta_check, "
        "DROP CONSTRAINT inv_sign_coherent, "
        "ADD CONSTRAINT inventory_movements_qty_delta_check "
        "CHECK ((qty_delta = 0) = (type::text = 'cost_revaluation')), "
        f"ADD CONSTRAINT inv_sign_coherent CHECK ({before._SIGN_AFTER}"
        " OR (type::text = 'cost_revaluation')), "
        "ADD CONSTRAINT inv_revaluation_coherent CHECK ("
        "   (type::text = 'cost_revaluation') = (previous_unit_cost IS NOT NULL)"
        "   AND (type::text = 'cost_revaluation' OR cost_reason IS NULL)"
        "   AND (type::text <> 'cost_revaluation' OR (ref_type IS NULL"
        "        AND reversal_of_movement_id IS NULL AND NOT cost_unknown)))"
    )
    op.execute(
        "CREATE INDEX inv_cost_revaluation ON inventory_movements "
        f"(company_id, product_id, occurred_at) WHERE {_IS_REVALUATION}"
    )

    apply = _insert(before._APPLY, _APPLY_ANCHOR, _APPLY_REVALUATION)
    op.execute(_insert(apply, _AVG_ANCHOR, _AVG_KEPT, after=True))
    op.execute(_replace_function(_insert(before._REBUILD, _REPLAY_ANCHOR, _REPLAY)))
    op.execute(_insert(before._REVERSAL, _REVERSAL_ANCHOR, _REVERSAL_REFUSED))
    value = _value_0058(before, origin)
    op.execute(_replace_function(_insert(value, before._VALUE_TRANSFER, _REPLAY)))
    _event_check((*origin.EVENTS_AFTER, EVENT))


def downgrade() -> None:
    before = _revision("0058", "0058_stock_locations.py")
    origin = _revision("0050", "0050_unknown_purchase_cost.py")
    # Un type que les versions d'avant ne connaissent pas : ni le relais, ni la remontée par
    # une révision qui revalide la liste (0050) ne sauraient quoi en faire.
    op.execute("ALTER TABLE business_events NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM business_events WHERE event_type = '{EVENT}'")
    op.execute("ALTER TABLE business_events FORCE ROW LEVEL SECURITY")
    _event_check(origin.EVENTS_AFTER)

    op.execute(_replace_function(_value_0058(before, origin)))
    op.execute(before._REVERSAL)
    op.execute(_replace_function(before._REBUILD))
    op.execute(before._APPLY)

    op.execute("ALTER TABLE inventory_movements NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE inventory_movements DISABLE TRIGGER inv_no_delete")
    op.execute(f"DELETE FROM inventory_movements WHERE {_IS_REVALUATION}")
    op.execute("ALTER TABLE inventory_movements ENABLE TRIGGER inv_no_delete")
    op.execute("ALTER TABLE inventory_movements FORCE ROW LEVEL SECURITY")

    op.execute("DROP INDEX inv_cost_revaluation")
    op.execute(
        "ALTER TABLE inventory_movements "
        "DROP CONSTRAINT inv_revaluation_coherent, "
        "DROP CONSTRAINT inv_sign_coherent, "
        "DROP CONSTRAINT inventory_movements_qty_delta_check, "
        "DROP COLUMN cost_reason, "
        "DROP COLUMN previous_unit_cost, "
        "ADD CONSTRAINT inventory_movements_qty_delta_check CHECK (qty_delta <> 0), "
        f"ADD CONSTRAINT inv_sign_coherent CHECK ({before._SIGN_AFTER})"
    )
