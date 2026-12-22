"""Aucun calcul d'image par `PIL.ImageMath` dans l'application.

L'exception de `security/audit-exceptions.toml` pour GHSA-rr9w-vmjp-9cg9 (Pillow 13.0.0 :
division ou modulo d'ImageMath qui plante sur `INT32_MIN / -1`) repose sur ce fait. Le jour
où quelqu'un s'en sert, ce test échoue : corriger Pillow d'abord, ou retirer l'exception.
"""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
IMAGEMATH = re.compile(r"\bImageMath\b|_imagingmath")


def test_the_application_never_uses_imagemath() -> None:
    found = [
        f"{path.relative_to(APP.parent)}:{number}"
        for path in sorted(APP.rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if IMAGEMATH.search(line)
    ]
    assert found == []
