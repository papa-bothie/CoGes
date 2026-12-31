"""Archive complète d'une boutique, remise au client avant un effacement (ADR 0154).

Un zip : un CSV par table de la boutique, son logo, les photos de ses articles et un
`LISEZ-MOI.txt`. Lu en `coges_app`, dans le contexte de la boutique (RLS), sur un instant
figé. Toute table à `company_id` est **classée** ici : exportée sous un nom français, ou
écartée avec sa raison (`test_company_archive_registry` refuse une table oubliée).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text

from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.importexport.tabular import neutralise_formula

#: Table → nom du fichier remis au client.
EXPORTED_TABLES: dict[str, str] = {
    "users": "personnes",
    "roles": "roles",
    "user_roles": "roles-des-personnes",
    "categories": "categories",
    "products": "articles",
    "product_prices": "prix",
    "product_stock": "stock",
    "product_location_stock": "stock-par-lieu",
    "stock_locations": "lieux",
    "inventory_movements": "mouvements-de-stock",
    "stock_transfers": "transferts",
    "stock_transfer_lines": "transferts-lignes",
    "stock_counts": "inventaires",
    "stock_count_lines": "inventaires-lignes",
    "stock_count_entries": "inventaires-saisies",
    "customers": "clients",
    "suppliers": "fournisseurs",
    "quotes": "devis",
    "quote_lines": "devis-lignes",
    "sales": "ventes",
    "sale_items": "ventes-lignes",
    "sale_returns": "retours",
    "sale_return_items": "retours-lignes",
    "sale_return_refunds": "retours-remboursements",
    "delivery_notes": "bons-de-livraison",
    "delivery_note_lines": "bons-de-livraison-lignes",
    "payments": "paiements",
    "payment_allocations": "paiements-repartition",
    "settlements": "reglements",
    "settlement_lines": "reglements-lignes",
    "debts": "dettes",
    "expense_categories": "types-de-depense",
    "expenses": "depenses",
    "audit_logs": "historique",
}

#: Table → pourquoi elle n'est pas remise.
EXCLUDED_TABLES: dict[str, str] = {
    "auth_sessions": "secrets de connexion",
    "push_subscriptions": "secrets d'envoi vers un téléphone",
    "idempotency_keys": "technique, copies de réponses déjà données",
    "business_events": "technique, file d'événements",
    "processed_events": "technique, file d'événements",
    "job_runs": "technique, tâches de fond",
    "document_counters": "technique, prochains numéros",
    "export_files": "anciens exports, vides après 24 heures",
    "role_permissions": "réglage technique des rôles",
    "company_logos": "remis en image : logo.png",
    "daily_sales_facts": "recalculé depuis les ventes",
    "ml_feature_snapshots": "recalculé depuis les ventes",
    "forecasts": "prévisions, recalculées depuis les ventes",
    "insights": "conseils, recalculés depuis les ventes",
    "notifications": "alertes de CoGes, tirées des autres tables",
    "support_sessions": "journal de l'équipe CoGes",
    "subscriptions": "relation avec CoGes, pas une donnée de la boutique",
}

#: Colonnes jamais remises, où qu'elles soient.
EXCLUDED_COLUMNS = frozenset({"company_id", "password_hash"})

_README = """Données de la boutique « {name} » ({slug})
Archive faite par CoGes le {when} (UTC).

Un fichier CSV par sujet (séparateur « ; », UTF-8), à ouvrir avec Excel ou LibreOffice.
Les colonnes portent leur nom technique. Une colonne « …_id » renvoie à la colonne « id »
d'un autre fichier : par exemple « customer_id » de ventes.csv à « id » de clients.csv.
Les montants sont dans la devise de la boutique, les dates portent leur fuseau.
Une apostrophe devant =, +, - ou @ protège le tableur : elle ne fait pas partie du texte.
Les mots de passe ne sont pas remis : CoGes ne les connaît pas.

Lignes par fichier :
{files}
"""


@dataclass(frozen=True, slots=True)
class Photo:
    filename: str
    content: bytes


@dataclass(frozen=True, slots=True)
class Archive:
    path: Path
    sha256: str
    size: int
    #: Fichier → nombre de lignes.
    rows: dict[str, int]
    photos: int


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, str):
        return neutralise_formula(value)
    return str(value)


def _write_rows(archive: zipfile.ZipFile, filename: str, result: Any) -> int:
    """Une table, ligne à ligne : une grosse boutique ne tient pas toute en mémoire."""
    names = list(result.keys())
    kept = [index for index, name in enumerate(names) if name not in EXCLUDED_COLUMNS]
    count = 0
    with (
        archive.open(f"{filename}.csv", "w") as raw,
        io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as handle,
    ):
        writer = csv.writer(handle, delimiter=";")
        writer.writerow([names[index] for index in kept])
        for row in result.yield_per(1000):
            writer.writerow([_cell(row[index]) for index in kept])
            count += 1
    return count


def write_archive(
    company_id: UUID,
    path: Path,
    *,
    now: datetime,
    photos: Callable[[], list[Photo]],
) -> Archive:
    """Écrit l'archive dans `path` (jamais par-dessus un fichier, lisible par soi seul).

    `photos` est appelé après la lecture de la base ; une photo impossible à relire fait
    échouer toute l'archive, et le fichier entamé est retiré.
    """
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with (
            os.fdopen(descriptor, "wb") as output,
            zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive,
        ):
            rows: dict[str, int] = {}
            ctx = TenantContext.bootstrap(company_id)
            with tenant_transaction(ctx, snapshot=True) as session:
                params = {"company_id": company_id}
                company = session.execute(
                    text("SELECT * FROM companies WHERE id = :company_id"), params
                )
                rows["boutique"] = _write_rows(archive, "boutique", company)
                name, slug = session.execute(
                    text("SELECT name, slug::text FROM companies WHERE id = :company_id"), params
                ).one()
                for table, filename in EXPORTED_TABLES.items():
                    # Noms pris dans la constante ci-dessus, jamais d'une saisie.
                    statement = text(f"SELECT * FROM {table} WHERE company_id = :company_id")  # noqa: S608
                    rows[filename] = _write_rows(
                        archive, filename, session.execute(statement, params)
                    )
                logo = session.execute(
                    text("SELECT png FROM company_logos WHERE company_id = :company_id"), params
                ).scalar_one_or_none()
            if logo is not None:
                archive.writestr("logo.png", bytes(logo))
            pictures = photos()
            for picture in pictures:
                archive.writestr(f"photos/{picture.filename}", picture.content)
            listing = "\n".join(f"  {file}.csv : {count}" for file, count in rows.items())
            archive.writestr(
                "LISEZ-MOI.txt",
                _README.format(
                    name=name, slug=slug, when=now.strftime("%d/%m/%Y à %H:%M"), files=listing
                ),
            )
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    return Archive(
        path=path,
        sha256=digest,
        size=path.stat().st_size,
        rows=rows,
        photos=len(pictures),
    )
