"""Réglages des services extérieurs, neutralisés pendant toute la suite.

Un poste de développement peut avoir de vraies clés dans son `.env` (photos, e-mails,
notifications). Sans cette barrière, un test les lisait : le balayage des photos a ainsi
interrogé le vrai compte Cloudinary. Trois protections, de la première à la dernière :

1. `neutralize_environment()`, appelée par `tests/__init__.py` avant la première lecture des
   réglages : l'environnement l'emporte sur le `.env`, donc une valeur vide le masque ;
2. `watch_settings()` : retient toute valeur extérieure venue quand même d'un `.env` ;
3. `watch_network()` : refuse et retient toute connexion qui sort du poste.

Les deux dernières font échouer le test fautif (fixture `_no_real_external_service`) : le
code de production avale certaines erreurs réseau, l'exception seule ne suffirait pas.
Un test qui a besoin d'un service pose ses propres réglages et son propre faux.

Ce module n'importe rien de `app` : il est lu avant lui.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

#: Champ de `Settings` -> valeur imposée. Vide : service non configuré, comme en CI.
NEUTRAL: dict[str, str] = {
    # Photos des articles (ADR 0121)
    "cloudinary_cloud_name": "",
    "cloudinary_api_key": "",
    "cloudinary_api_secret": "",
    "cloudinary_api_base": "https://api.cloudinary.com",
    # E-mails, Brevo compris : il n'est joint que par SMTP (ADR 0089)
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_username": "",
    "smtp_password": "",
    "smtp_from": "",
    "smtp_starttls": "true",
    "platform_alert_email": "",
    # Notifications sur le téléphone (ADR 0120)
    "vapid_public_key": "",
    "vapid_private_key": "",
    "vapid_subject": "",
    # Surveillance et accès (ADR 0042, 0077, 0104)
    "sentry_dsn": "",
    "job_ping_urls": "",
    "access_team_domain": "",
    "access_aud": "",
    "access_certs_url": "",
}

#: Réglages secrets qui n'ouvrent aucun service extérieur : à classer ici ou au-dessus.
INTERNAL_SECRETS = frozenset(
    {"jwt_secret", "mfa_encryption_key", "signup_ip_hash_key", "ops_token"}
)


def variable(field: str) -> str:
    return f"COGES_{field.upper()}"


def neutralize_environment() -> None:
    """Affectation forcée : le Makefile exporte le `.env` dans l'environnement."""
    for field, value in NEUTRAL.items():
        os.environ[variable(field)] = value


def is_neutral(field: str, value: Any) -> bool:
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    # Absent, vide (`job_ping_urls` est un dictionnaire), ou la valeur imposée. `False`
    # n'est pas « vide » : `smtp_starttls=false` vient du poste.
    return value in (None, "", {}) or str(value).lower() == NEUTRAL[field]


def real_settings(settings: Any) -> list[str]:
    """Variables extérieures posées. Leurs noms seulement, jamais une valeur."""
    return [variable(name) for name in NEUTRAL if not is_neutral(name, getattr(settings, name))]


@contextmanager
def watch_settings(settings_class: Any) -> Iterator[list[str]]:
    """Retient les valeurs extérieures qu'un `Settings()` a lues dans un `.env`.

    Une valeur passée en argument, ou posée dans l'environnement par le test, est un faux
    explicite. Tout le reste ne peut venir que du fichier du poste.
    """
    seen: list[str] = []
    original = settings_class.__init__

    def watched(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        seen.extend(
            variable(name)
            for name in NEUTRAL
            if name not in kwargs
            and not os.environ.get(variable(name))
            and not is_neutral(name, getattr(self, name))
        )

    settings_class.__init__ = watched
    try:
        yield seen
    finally:
        settings_class.__init__ = original


def _is_local(sock: socket.socket, address: Any) -> bool:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return True
    host = str(address[0])
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


@contextmanager
def watch_network() -> Iterator[list[str]]:
    """Refuse toute connexion hors du poste, et la retient.

    PostgreSQL n'est pas concerné (libpq ouvre ses propres connexions) ; Redis est local.
    """
    refused: list[str] = []
    original = {name: getattr(socket.socket, name) for name in ("connect", "connect_ex")}

    def guarded(name: str) -> Any:
        def call(self: socket.socket, address: Any) -> Any:
            if not _is_local(self, address):
                refused.append(f"{address[0]}:{address[1]}")
                raise ConnectionRefusedError("connexion extérieure interdite pendant les tests")
            return original[name](self, address)

        return call

    for name in original:
        setattr(socket.socket, name, guarded(name))
    try:
        yield refused
    finally:
        for name, method in original.items():
            setattr(socket.socket, name, method)
