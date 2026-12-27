"""`LEGAL_VERSION` suit les textes du front (prompt 36, ADR 0117).

Republier un texte, c'est changer sa ligne `<!-- version: AAAA-MM-JJ -->` **et** la
constante : sans quoi personne ne serait invité à relire. Ce test refuse l'oubli.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from app.core.legal import LEGAL_VERSION
from app.core.renewal import GRACE_DAYS

LEGAL_DIR = Path(__file__).resolve().parents[3] / "frontend" / "content" / "legal"
TEXTS = ("conditions.md", "confidentialite.md")
VERSION_LINE = re.compile(r"\A<!-- version: (\d{4}-\d{2}-\d{2}) -->\n")


def _version(name: str) -> str:
    content = (LEGAL_DIR / name).read_text(encoding="utf-8")
    match = VERSION_LINE.match(content)
    assert match, f"{name} doit commencer par <!-- version: AAAA-MM-JJ -->"
    date.fromisoformat(match.group(1))
    return match.group(1)


def test_legal_version_is_the_latest_of_both_texts() -> None:
    assert max(_version(name) for name in TEXTS) == LEGAL_VERSION


def test_no_placeholder_is_left_in_the_texts() -> None:
    for name in TEXTS:
        content = (LEGAL_DIR / name).read_text(encoding="utf-8")
        assert not re.search(r"\[(à définir|à confirmer|date)[^\]]*\]", content, re.I), name


def _table(content: str, first_header: str) -> list[list[str]]:
    """Lignes (sans l'en-tête) du tableau Markdown dont la première colonne porte ce nom."""
    lines = content.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first_header} |"))
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def _fcfa(amount: int | None) -> str:
    return "sur devis" if amount is None else f"{amount:,}".replace(",", " ") + " F CFA"


def test_the_price_table_is_the_one_of_offres_json() -> None:
    """CGU, page Tarifs et « Mon abonnement » : les mêmes prix (ADR 0153). `offres.json` est
    lui-même comparé à la table `plans` (`test_plan_features.py`)."""
    offers = json.loads((LEGAL_DIR.parent / "offres.json").read_text(encoding="utf-8"))
    content = (LEGAL_DIR / "conditions.md").read_text(encoding="utf-8")
    expected = [
        [
            plan["name"],
            _fcfa(plan["monthly"]),
            _fcfa(plan["semiannual"]),
            _fcfa(plan["annual"]),
            # Premium, sur devis : « jusqu'à » son nombre de comptes.
            str(plan["maxUsers"]) if plan["monthly"] else f"jusqu'à {plan['maxUsers']}",
        ]
        for plan in offers["plans"]
    ]
    assert _table(content, "Offre") == expected

    # Aucun autre prix dans le texte, et les mêmes essai et remise.
    shown = {cell for row in expected for cell in row if cell.endswith("F CFA")}
    assert set(re.findall(r"\d[\d ]*F CFA", content)) == shown
    trial = next(plan["name"] for plan in offers["plans"] if plan["code"] == offers["trialPlan"])
    assert f"**essai gratuit de {offers['trialDays']} jours** de l'offre **{trial}**" in content
    assert f"remise de {offers['annualDiscountPercent']} %" in content


def test_the_texts_promise_nothing_to_come() -> None:
    for name in TEXTS:
        content = (LEGAL_DIR / name).read_text(encoding="utf-8")
        assert not re.search(r"bientôt|prochainement|à venir", content, re.I), name


def test_the_grace_period_is_the_one_of_the_reminders() -> None:
    """Article 8 : la suspension au troisième jour, comme `core/renewal.py` (ADR 0133)."""
    assert GRACE_DAYS == 3
    content = (LEGAL_DIR / "conditions.md").read_text(encoding="utf-8")
    assert "à partir du **troisième jour après l'échéance**" in content
