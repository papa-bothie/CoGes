"""Effacer une boutique n'est atteignable que par la ligne de commande (ADR 0154).

Deux preuves sur le code source de `app/` : seule `cli.py` nomme les trois gestes, et rien
de ce qui sert une route HTTP ou une tâche n'ouvre la session `coges_cli`.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
APP = BACKEND / "app"
SERVICE = APP / "modules" / "platform" / "service.py"
REPOSITORY = APP / "modules" / "platform" / "repository.py"
CLI = APP / "cli.py"
#: Les gestes, et tout ce qui mène à `erase_company()` : session, dépôt, fonction SQL.
COMMANDS = {
    "erase_company",
    "paused_company",
    "record_company_export",
    "suspend_subscription",
}
MEANS = {"get_cli_session_factory", "_cli_transaction", "EraserRepository", "_erasable"}


def _named(tree: ast.AST) -> set[str]:
    """Noms, attributs, imports et chaînes (getattr, SQL) qui désignent l'effacement."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found |= {name for name in COMMANDS | MEANS if f"{name}(" in node.value}
            found.add(node.value)
    return found & (COMMANDS | MEANS)


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def test_no_route_no_task_and_no_other_module_names_the_erasure() -> None:
    allowed = {SERVICE, REPOSITORY, CLI, APP / "core" / "database.py"}
    users = {
        str(path.relative_to(APP)): names
        for path in sorted(APP.rglob("*.py"))
        if path not in allowed and (names := _named(_tree(path)))
    }
    assert users == {}, f"l'effacement est nommé hors de la commande : {users}"


def test_nothing_else_in_the_platform_service_reaches_it() -> None:
    """`service.py` sert aussi les routes : aucune de ses autres fonctions n'y mène."""
    functions = COMMANDS | {"_cli_transaction", "_erasable", "_paused_company"}
    leaks = {
        node.name: names
        for node in _tree(SERVICE).body
        if isinstance(node, ast.FunctionDef | ast.ClassDef)
        and node.name not in functions
        and (names := _named(node))
    }
    assert leaks == {}
    assert _named(_tree(CLI)) == COMMANDS


def test_serving_the_api_never_loads_the_command_line() -> None:
    """`app.main` n'importe pas `app.cli`, même indirectement."""
    code = "import sys, app.main; sys.exit('app.cli' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, check=False)
    assert done.returncode == 0
