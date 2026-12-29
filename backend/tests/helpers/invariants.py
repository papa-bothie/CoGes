"""Contrôles croisés des chiffres d'une entreprise (lot C, C5 ; ADR 0086).

Appelés en fin des tests d'intégration critiques (échec au COMMIT, concurrence) et sur
le jeu de démonstration :

  uv run --directory backend python -m tests.helpers.invariants demo

Chaque contrôle rend la liste de ses violations (vide = cohérent) :

* stock projeté = somme des mouvements, jamais négatif ;
* total d'une vente = somme de ses lignes (sous-total, remises, taxes, total) ;
* vente confirmée : payé + reste de sa dette vivante = total ; payé ≤ total ;
* dette : 0 ≤ payé ≤ principal, « payée » ⇔ solde nul, « ouverte » ⇔ solde positif ;
* aucun paiement plus lettré que son montant.

Lu par le propriétaire **sous le contexte** de l'entreprise : la RLS (FORCE) s'applique,
une seule entreprise est lue, toutes ses tables sont visibles.
"""

from __future__ import annotations

import os
import sys
from uuid import UUID

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.sql import text

CHECKS: dict[str, str] = {
    "stock = somme des mouvements": """
        SELECT s.product_id::text FROM product_stock s
        LEFT JOIN (SELECT product_id, sum(qty_delta) AS total FROM inventory_movements
                   GROUP BY product_id) m ON m.product_id = s.product_id
        WHERE s.qty_on_hand <> coalesce(m.total, 0)
    """,
    "stock jamais négatif": "SELECT product_id::text FROM product_stock WHERE qty_on_hand < 0",
    # Le dépôt-réserve (ADR 0148) : la somme des lieux vaut le total, chaque lieu vaut la
    # somme de ses mouvements, aucun n'est négatif.
    "stock : somme des lieux = total": """
        SELECT s.product_id::text FROM product_stock s
        LEFT JOIN (SELECT product_id, sum(qty_on_hand) AS total FROM product_location_stock
                   GROUP BY product_id) l ON l.product_id = s.product_id
        WHERE s.qty_on_hand <> coalesce(l.total, 0)
    """,
    "stock par lieu = somme de ses mouvements": """
        SELECT coalesce(l.product_id, m.product_id)::text FROM product_location_stock l
        FULL JOIN (SELECT product_id, location_id, sum(qty_delta) AS total
                     FROM inventory_movements GROUP BY product_id, location_id) m
          ON m.product_id = l.product_id AND m.location_id = l.location_id
        WHERE coalesce(l.qty_on_hand, 0) <> coalesce(m.total, 0)
    """,
    "stock par lieu jamais négatif": (
        "SELECT product_id::text FROM product_location_stock WHERE qty_on_hand < 0"
    ),
    "transfert : chaque ligne a ses deux moitiés": """
        SELECT l.id::text FROM stock_transfer_lines l
        WHERE (SELECT count(*) FROM inventory_movements m
                WHERE m.ref_type = 'transfer_line' AND m.ref_id = l.id) <> 2
    """,
    # Structurel (`stock_value` est une colonne générée), gardé pour que le recoupement
    # échoue si la projection change de forme ; le CMP, lui, n'est jamais négatif (ADR 0087).
    "valeur du stock = quantité × CMP": """
        SELECT product_id::text FROM product_stock
        WHERE avg_cost < 0 OR stock_value <> round(qty_on_hand * avg_cost, 2)
    """,
    "total de la vente = ses lignes": """
        SELECT s.sale_no FROM sales s
        LEFT JOIN (SELECT sale_id, sum(round(qty * unit_price, 2)) AS sub,
                          sum(discount) AS disc, sum(tax_amount) AS tax, sum(line_total) AS lt
                   FROM sale_items GROUP BY sale_id) l ON l.sale_id = s.id
        WHERE s.status <> 'draft'
          AND (s.subtotal <> coalesce(l.sub, 0) OR s.discount_total <> coalesce(l.disc, 0)
               OR s.tax_total <> coalesce(l.tax, 0) OR s.total <> coalesce(l.lt, 0))
    """,
    # Une vente confirmée sort chaque ligne suivie, à sa quantité (ADR 0087). La vente
    # écrite directement en SQL par les harnais n'a aucune sortie : elle est écartée,
    # seules les ventes passées par `confirm_sale` sont recoupées.
    "vente confirmée : une sortie par ligne suivie": """
        SELECT s.sale_no FROM sales s
        JOIN sale_items i ON i.sale_id = s.id
        JOIN products p ON p.id = i.product_id
        WHERE s.status <> 'draft' AND p.is_stock_tracked
          AND EXISTS (SELECT 1 FROM inventory_movements m
                      JOIN sale_items o ON m.ref_type = 'sale_item' AND m.ref_id = o.id
                      WHERE o.sale_id = s.id AND m.type = 'sale_out')
          AND NOT EXISTS (SELECT 1 FROM inventory_movements m
                          WHERE m.ref_type = 'sale_item' AND m.ref_id = i.id
                            AND m.type = 'sale_out' AND m.qty_delta = -i.qty)
    """,
    "payé + reste dû = total": """
        SELECT s.sale_no FROM sales s
        LEFT JOIN debts d ON d.sale_id = s.id
        WHERE s.status = 'confirmed'
          AND (d.id IS NULL OR d.status IN ('open', 'partially_paid', 'paid'))
          AND NOT EXISTS (SELECT 1 FROM sale_returns r WHERE r.sale_id = s.id)
          AND s.paid_total + coalesce(d.balance, 0) <> s.total
    """,
    # Inventaire validé (ADR 0157) : chaque écart a sa correction, à sa quantité, dans son lieu.
    "inventaire validé : une correction par écart": """
        SELECT c.count_no FROM stock_counts c
        JOIN stock_count_lines l ON l.count_id = c.id
        LEFT JOIN inventory_movements m ON m.ref_type = 'stock_count_line' AND m.ref_id = l.id
        WHERE (c.status = 'validated' AND l.counted_qty IS NOT NULL
               AND coalesce(m.qty_delta, 0) <> l.counted_qty - l.expected_qty)
           OR (c.status <> 'validated' AND m.id IS NOT NULL)
           OR (m.id IS NOT NULL AND m.location_id <> l.location_id)
    """,
    "payé ≤ total": "SELECT sale_no FROM sales WHERE status = 'confirmed' AND paid_total > total",
    "dettes cohérentes": """
        SELECT id::text FROM debts
        WHERE amount_paid < 0 OR amount_paid > principal
           OR (status = 'paid' AND balance <> 0)
           OR (status IN ('open', 'partially_paid') AND balance <= 0)
    """,
    "lettrage ≤ paiement": """
        SELECT p.id::text FROM payments p
        JOIN (SELECT payment_id, sum(amount) AS lettered FROM payment_allocations
              GROUP BY payment_id) a ON a.payment_id = p.id
        WHERE a.lettered > p.amount
    """,
}


def violations(owner_engine: Engine, company_id: UUID) -> dict[str, list[str]]:
    """Violations par contrôle, pour une entreprise ; un dictionnaire vide = tout tient."""
    found: dict[str, list[str]] = {}
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)}
        )
        for name, sql in CHECKS.items():
            rows = [str(value) for value in connection.execute(text(sql)).scalars()]
            if rows:
                found[name] = rows[:10]
    return found


def assert_consistent(owner_engine: Engine, company_id: UUID) -> None:
    found = violations(owner_engine, company_id)
    assert found == {}, f"Chiffres incohérents : {found}"


def main(argv: list[str]) -> int:
    """Contrôle une entreprise de la base locale (`make seed-demo` puis `make invariants`).

    `companies` est protégée contre l'énumération (T37) : l'entreprise se retrouve comme à
    la connexion, par son slug et l'e-mail de son gérant (`auth_lookup`).
    """
    if len(argv) not in (1, 2):
        print(
            "usage : python -m tests.helpers.invariants <slug> [e-mail du gérant]", file=sys.stderr
        )
        return 2
    slug = argv[0]
    email = argv[1] if len(argv) == 2 else f"gerant@{slug}.example.com"
    engine = create_engine(os.environ["COGES_DATABASE_URL_OWNER"])
    # `auth_lookup` n'est ouverte qu'au rôle applicatif (ADR 0005).
    with create_engine(os.environ["COGES_DATABASE_URL_APP"]).connect() as connection:
        row = connection.execute(
            text("SELECT company_id FROM auth_lookup(CAST(:s AS citext), CAST(:e AS citext))"),
            {"s": slug, "e": email},
        ).first()
    if row is None:
        print(f"entreprise « {slug} » ou gérant « {email} » introuvable", file=sys.stderr)
        return 2
    found = violations(engine, UUID(str(row[0])))
    for name in CHECKS:
        print(f"  {'ÉCHEC' if name in found else 'OK   '} {name} {found.get(name, '')}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
