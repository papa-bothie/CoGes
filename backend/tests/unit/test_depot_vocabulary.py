"""Mots du dépôt (prompt 49, amendement du 17 décembre) : côté serveur aussi.

Les messages d'erreur, les alertes et les notifications disent « en boutique » et « au
dépôt », jamais « réserve » ni « magasin ». Les docstrings et les commentaires gardent le
vocabulaire des ADR ; les codes internes (`store`, `reserve`) ne changent pas.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
OLD_WORDS = re.compile(r"(?<![\w])(réserve|Réserve|RÉSERVE|magasin|Magasin|MAGASIN)")

#: Chaînes permises, chacune pour une autre raison que le lieu du stock.
EXCEPTIONS = {
    # Les « réserves » qu'un client note sur un bon de livraison (ADR 0139).
    ("modules/deliveries/documents.py", "Réserves"),
    ("modules/deliveries/schemas.py", "Les réserves se notent au passage à « livré »."),
    # Le nom rangé en base à l'activation : jamais affiché, l'écran dit le lieu par son
    # code (`kind`). Les tables ne changent pas (amendement du 17 décembre).
    ("modules/inventory/service.py", "Réserve"),
    # Les écritures que l'import accepte dans la colonne « Lieu » (ADR 0149) : lues dans le
    # fichier du commerçant, jamais affichées.
    ("modules/importexport/importers.py", "magasin"),
    ("modules/importexport/importers.py", "au magasin"),
}


def _docstrings(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def test_no_server_text_says_reserve_or_store() -> None:
    wrong: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = _docstrings(tree)
        relative = path.relative_to(APP).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in skip or not OLD_WORDS.search(node.value):
                continue
            if (relative, node.value) in EXCEPTIONS:
                continue
            wrong.append(f"{relative}:{node.lineno}: {node.value!r}")
    assert wrong == []
