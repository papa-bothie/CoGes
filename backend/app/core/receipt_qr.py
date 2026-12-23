"""QR code du ticket (prompt 51, bloc Q, ADR 0151). Fonctions pures.

Le réglage vit dans `companies.settings["receipt_qr"]` (JSON, aucune révision) :

    {"kind": "none" | "whatsapp" | "google_review" | "link",
     "number": "221771234567",          # WhatsApp seulement, chiffres seuls
     "url": "https://g.page/r/…",        # Avis Google et autre lien seulement
     "caption": "Écrivez-nous sur WhatsApp"}

Rien n'est appelé sur Internet : le lien WhatsApp est fabriqué ici (`https://wa.me/…`) et
le QR code est dessiné par l'encodeur de ReportLab (correction d'erreur M, marge blanche
de quatre modules) en PNG noir et blanc, à modules entiers : net à l'impression.
"""

from __future__ import annotations

import io
import re
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from PIL import Image
from reportlab.graphics.barcode import qrencoder

SETTING: Final = "receipt_qr"
KINDS: Final = ("none", "whatsapp", "google_review", "link")
QrKind = Literal["none", "whatsapp", "google_review", "link"]

URL_MAX: Final = 300
CAPTION_MAX: Final = 40
#: Numéro international sans « + » : indicatif compris, de 8 à 15 chiffres (E.164).
NUMBER = re.compile(r"^[1-9]\d{7,14}$")
#: Marge blanche autour du code, en modules (la norme en demande quatre).
QUIET_ZONE: Final = 4

_CONTROL = re.compile(r"[\x00-\x20\x7f]")


class QrSettingError(ValueError):
    """Réglage refusé ; le message est affiché tel quel."""


def _url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QrSettingError("Collez le lien, qui commence par https://.")
    url = value.strip()
    if len(url) > URL_MAX:
        raise QrSettingError(f"Le lien ne peut pas dépasser {URL_MAX} caractères.")
    if _CONTROL.search(url):
        raise QrSettingError("Le lien ne doit contenir ni espace ni caractère invisible.")
    parts = urlsplit(url)
    # `https:` seulement : ni http, ni javascript:, ni data:, ni rien d'autre.
    if parts.scheme != "https" or not parts.netloc or parts.username or parts.password:
        raise QrSettingError("Le lien doit commencer par https:// (une adresse de site).")
    host = parts.hostname or ""
    if "." not in host:
        raise QrSettingError("Le lien doit mener à un site : par exemple https://exemple.sn.")
    return url


def _number(value: Any) -> str:
    digits = re.sub(r"[\s.\-()]", "", value) if isinstance(value, str) else ""
    digits = digits.removeprefix("+").removeprefix("00")
    if not NUMBER.match(digits):
        raise QrSettingError(
            "Numéro WhatsApp invalide : l'indicatif puis le numéro, par exemple 221 77 123 45 67."
        )
    return digits


def check_setting(value: Any) -> dict[str, str]:
    """Le réglage vérifié et nettoyé, ou `QrSettingError`. `None` = pas de QR code."""
    if value is None:
        return {"kind": "none"}
    if not isinstance(value, dict):
        raise QrSettingError("Réglage du QR code invalide.")
    unknown = set(value) - {"kind", "number", "url", "caption"}
    if unknown:
        raise QrSettingError("Réglage du QR code invalide.")
    kind = value.get("kind", "none")
    if kind not in KINDS:
        raise QrSettingError("Où mène le QR code ? WhatsApp, Avis Google, autre lien ou aucun.")
    if kind == "none":
        return {"kind": "none"}
    caption = value.get("caption")
    if caption is not None and not isinstance(caption, str):
        raise QrSettingError("Phrase sous le QR code invalide.")
    caption = (caption or "").strip()
    if len(caption) > CAPTION_MAX:
        raise QrSettingError(f"La phrase ne peut pas dépasser {CAPTION_MAX} caractères.")
    checked = {"kind": kind}
    if kind == "whatsapp":
        checked["number"] = _number(value.get("number"))
    else:
        checked["url"] = _url(value.get("url"))
    if caption:
        checked["caption"] = caption
    return checked


def target_url(setting: Any) -> str | None:
    """Le lien que porte le QR code, ou `None` quand il n'y en a pas (ou illisible)."""
    try:
        checked = check_setting(setting)
    except QrSettingError:
        return None
    if checked["kind"] == "none":
        return None
    if checked["kind"] == "whatsapp":
        return f"https://wa.me/{checked['number']}"
    return checked["url"]


def caption(setting: Any) -> str | None:
    try:
        return check_setting(setting).get("caption")
    except QrSettingError:
        return None


def _matrix(url: str) -> list[list[bool]]:
    """Les modules du QR code de `url` (correction d'erreur M), ligne par ligne."""
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(url)
    code.make()
    count: int = code.getModuleCount()  # type: ignore[no-untyped-call]
    return [
        [bool(code.isDark(row, col)) for col in range(count)]  # type: ignore[no-untyped-call]
        for row in range(count)
    ]


def png(url: str, *, module_px: int = 8) -> bytes:
    """Le QR code de `url` en PNG noir et blanc, à modules entiers, marge comprise."""
    matrix = _matrix(url)
    side = len(matrix) + 2 * QUIET_ZONE
    image = Image.new("1", (side, side), 1)
    pixels = image.load()
    assert pixels is not None
    for row, cells in enumerate(matrix):
        for col, dark in enumerate(cells):
            if dark:
                pixels[col + QUIET_ZONE, row + QUIET_ZONE] = 0
    image = image.resize((side * module_px, side * module_px), Image.Resampling.NEAREST)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def ticket_png(url: str, *, side_mm: float = 25, dpi: int = 203) -> tuple[bytes, int]:
    """Le QR code pour le ticket : un nombre **entier** de points d'imprimante par module,
    pour environ `side_mm` de côté. Rend le PNG et son côté en points d'imprimante, à
    dessiner tel quel (un module flou ne se lit plus)."""
    side = len(_matrix(url)) + 2 * QUIET_ZONE
    dots = max(1, int(side_mm / 25.4 * dpi) // side)
    return png(url, module_px=dots), side * dots
