"""Codes lisibles : tiers (`CLI-0001`) et documents numérotés (`V-000123`).

Deux mécaniques, pour deux exigences différentes.

Numérotation **par entreprise**, ce qu'une séquence PostgreSQL ne sait pas faire :
une séquence est un objet global, elle donnerait `CLI-0001` au premier client de la
première entreprise et `CLI-0002` au premier client de la deuxième. Le numéro suivant
est donc calculé à partir des codes existants du tenant, et l'unicité réelle reste
garantie par les index `customers_code_uq` / `suppliers_code_uq` : en cas de
collision, PostgreSQL refuse et l'appelant recommence (ADR 0013).

Le code reste **modifiable** : ces fonctions ne servent qu'à proposer une valeur de
départ à qui n'en fournit pas.

Un **document** — une vente, un retour, une dépense — se numérote autrement. Son
numéro engage : un gérant qui présente ses ventes doit pouvoir montrer une suite
continue, et un trou est une question à laquelle il devra répondre. Il vient donc
d'un compteur dédié, `document_counters`, verrouillé le temps de la transaction.
Un `ROLLBACK` rend le numéro, ce qu'une séquence PostgreSQL ne fait pas (ADR 0021).

`core/` ne dépend jamais de `modules/` : ces fonctions ne connaissent que la session
et le contexte tenant.
"""

from __future__ import annotations

from sqlalchemy import text as sql
from sqlalchemy.orm import Session

from app.core.tenancy import TenantContext

#: Nombre de tentatives avant d'abandonner. Chaque collision suppose une création
#: concurrente dans la même entreprise à la même seconde ; deux de suite est déjà
#: improbable, cinq relève de la panne.
CODE_ATTEMPTS = 5

#: Largeur du compteur. `CLI-0001` reste lisible jusqu'à 9 999, puis s'allonge
#: naturellement sans rien casser (`CLI-10000`).
CODE_WIDTH = 4


def format_code(prefix: str, number: int) -> str:
    """`('CLI', 7)` → `CLI-0007`."""
    return f"{prefix}-{number:0{CODE_WIDTH}d}"


def number_pattern(prefix: str) -> str:
    """Expression régulière POSIX qui extrait le compteur d'un code du tenant.

    Les codes saisis à la main qui ne suivent pas la convention ne matchent pas :
    ils n'entrent donc pas dans le calcul du numéro suivant.
    """
    return f"^{prefix}-([0-9]+)$"


#: Préfixe GS1 des codes à usage interne au magasin (plage 20 à 29) : un EAN-13 qui
#: commence par 2 ne désigne jamais un produit d'un fabricant (ADR 0066).
INTERNAL_EAN_PREFIX = "2"
#: Chiffres du compteur dans l'EAN-13 interne : 1 préfixe + 11 + 1 clé.
INTERNAL_EAN_WIDTH = 11


def ean13_check_digit(body: str) -> str:
    """Clé de contrôle GS1 des douze premiers chiffres : poids 1 et 3 en alternance."""
    total = sum(int(digit) * (3 if index % 2 else 1) for index, digit in enumerate(body))
    return str((10 - total % 10) % 10)


def internal_ean13(number: int) -> str:
    """`7` → `2000000000077` : préfixe interne, compteur sur 11 chiffres, clé."""
    body = f"{INTERNAL_EAN_PREFIX}{number:0{INTERNAL_EAN_WIDTH}d}"
    return body + ean13_check_digit(body)


#: Compteur d'un EAN-13 interne, pour retrouver le plus grand déjà attribué.
INTERNAL_EAN_PATTERN = f"^{INTERNAL_EAN_PREFIX}([0-9]{{{INTERNAL_EAN_WIDTH}}})[0-9]$"


#: Largeur du compteur d'un document. `V-000123` reste lisible et trié
#: alphabétiquement jusqu'à 999 999 ventes, bien au-delà d'une PME.
DOCUMENT_WIDTH = 6

#: Préfixes d'affichage, par type de document.
DOCUMENT_PREFIXES: dict[str, str] = {
    "sale": "V",
    "sale_return": "R",
    "expense": "D",
    "quote": "DEV",
    "delivery_note": "BL",
    "settlement_receipt": "RG",
    "supplier_payment": "PF",
    "stock_count": "INV",
    "supplier_delivery": "LF",
}

_ENSURE_COUNTER = sql(
    """
    INSERT INTO document_counters (company_id, document_type, next_value)
    VALUES (:company_id, :document_type, 1)
    ON CONFLICT (company_id, document_type) DO NOTHING
    """
)

_TAKE_NUMBER = sql(
    """
    UPDATE document_counters SET next_value = next_value + 1
     WHERE company_id = :company_id AND document_type = :document_type
    RETURNING next_value - 1
    """
)


def next_document_number(session: Session, ctx: TenantContext, document_type: str) -> str:
    """Numéro suivant du type demandé, réservé pour cette transaction.

    L'`UPDATE … RETURNING` pose de lui-même un verrou exclusif sur la ligne du
    compteur : deux caisses qui numérotent en même temps sont sérialisées, et la
    seconde lit la valeur déjà incrémentée par la première. Il n'y a donc ni
    doublon, ni trou — sauf `ROLLBACK`, qui rend le numéro comme il rend la vente.

    La ligne du compteur est créée à la volée : une entreprise existante n'a pas
    besoin d'être reprise pour vendre.
    """
    prefix = DOCUMENT_PREFIXES.get(document_type)
    if prefix is None:  # pragma: no cover - garde-fou de programmation
        raise ValueError(f"Type de document inconnu : {document_type!r}")

    parameters = {"company_id": ctx.company_id, "document_type": document_type}
    session.execute(_ENSURE_COUNTER, parameters)
    number = session.execute(_TAKE_NUMBER, parameters).scalar_one()
    return f"{prefix}-{number:0{DOCUMENT_WIDTH}d}"


#: Longueur maximale d'un code-barres (`products.barcode`, ADR 0066).
SCANNED_CODE_MAX_LENGTH = 64


def _gtin_is_valid(digits: str) -> bool:
    """Clé GS1 d'un EAN-8, UPC-A, EAN-13 ou GTIN-14 : poids 3 et 1 depuis la droite."""
    body, check = digits[:-1], digits[-1]
    total = sum(int(digit) * (3 if index % 2 == 0 else 1) for index, digit in enumerate(body[::-1]))
    return str((10 - total % 10) % 10) == check


def _upc_e_to_upc_a(digits: str) -> str | None:
    """UPC-E (8 chiffres, système 0 ou 1) → UPC-A, ou `None` si ce n'en est pas un."""
    system, d, check = digits[0], digits[1:7], digits[7]
    if system not in "01":
        return None
    last = d[5]
    if last in "012":
        middle = f"{d[0]}{d[1]}{last}0000{d[2]}{d[3]}{d[4]}"
    elif last == "3":
        middle = f"{d[0]}{d[1]}{d[2]}00000{d[3]}{d[4]}"
    elif last == "4":
        middle = f"{d[0]}{d[1]}{d[2]}{d[3]}00000{d[4]}"
    else:
        middle = f"{d[0]}{d[1]}{d[2]}{d[3]}{d[4]}0000{last}"
    upc_a = f"{system}{middle}{check}"
    return upc_a if _gtin_is_valid(upc_a) else None


def scanned_code_candidates(raw: str) -> tuple[str, ...] | None:
    """Formes sous lesquelles un code lu peut être enregistré, la forme lue en tête.

    Espaces retirés partout. Un EAN/UPC (8, 12, 13 ou 14 chiffres) doit avoir sa clé de
    contrôle juste, sinon `None` : mieux vaut « code invalide » qu'un mauvais article.
    Un UPC-A et l'EAN-13 qui le précède d'un 0 sont le même code (de même un GTIN-14 à
    zéros de tête, cherché sous ses formes courtes) ; un UPC-E se cherche aussi sous son
    UPC-A. Tout autre code (Code 128, référence `ART-0001`) se cherche tel quel, et en
    majuscules pour la référence.
    """
    code = "".join(raw.split())
    if not code or len(code) > SCANNED_CODE_MAX_LENGTH:
        return None
    if not code.isdigit():
        upper = code.upper()
        return (code,) if upper == code else (code, upper)
    if len(code) == 8:
        if _gtin_is_valid(code):
            return (code,)
        upc_a = _upc_e_to_upc_a(code)
        return None if upc_a is None else (code, upc_a, f"0{upc_a}")
    if len(code) not in (12, 13, 14):
        return (code,)
    if not _gtin_is_valid(code):
        return None
    padded = code.zfill(14)
    others = tuple(
        padded[14 - width :]
        for width in (13, 12)
        if width != len(code) and set(padded[: 14 - width]) <= {"0"}
    )
    return (code, *others)
