"""Aucun test ne lit une vraie clé ni n'appelle un vrai service, quel que soit le `.env`."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.core.webpush import generate_vapid_keys
from tests import external_services
from tests.external_services import INTERNAL_SECRETS, NEUTRAL, real_settings, variable

BACKEND_ROOT = Path(__file__).resolve().parents[2]
_PUBLIC, _PRIVATE = generate_vapid_keys()

#: Ce qu'un poste bien configuré pourrait avoir : complet, donc accepté par `Settings`.
POSTE = {
    "COGES_CLOUDINARY_CLOUD_NAME": "boutique-reelle",
    "COGES_CLOUDINARY_API_KEY": "123456789012345",
    "COGES_CLOUDINARY_API_SECRET": "un-secret",
    "COGES_SMTP_HOST": "smtp-relay.brevo.com",
    "COGES_SMTP_USERNAME": "equipe",
    "COGES_SMTP_PASSWORD": "un-secret",
    "COGES_SMTP_STARTTLS": "false",
    "COGES_VAPID_PUBLIC_KEY": _PUBLIC,
    "COGES_VAPID_PRIVATE_KEY": _PRIVATE,
    "COGES_VAPID_SUBJECT": "mailto:equipe@coges.example",
    "COGES_SENTRY_DSN": "https://cle@o1.ingest.sentry.io/1",
}


@pytest.fixture
def poste_env(tmp_path: Path) -> Path:
    path = tmp_path / "poste.env"
    path.write_text("".join(f"{name}={value}\n" for name, value in POSTE.items()))
    return path


def test_no_real_key_is_read_from_this_machine() -> None:
    """Le vrai `.env` du poste, s'il existe : aucune de ses clés n'arrive jusqu'aux tests."""
    assert real_settings(get_settings()) == []
    assert real_settings(Settings()) == []
    assert not get_settings().photos_enabled
    assert not get_settings().push_enabled


def test_keys_in_the_env_file_are_ignored(poste_env: Path) -> None:
    assert real_settings(Settings(_env_file=poste_env)) == []  # type: ignore[call-arg]


def test_keys_exported_in_the_shell_are_ignored() -> None:
    """`make test` exporte le `.env` : la suite doit remplacer ces valeurs aussi."""
    code = (
        "import tests\n"
        "from app.core.config import Settings\n"
        "from tests.external_services import real_settings\n"
        "print(real_settings(Settings()))\n"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=BACKEND_ROOT,
        env={**os.environ, **POSTE},
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == "[]"


def test_the_guard_reports_a_key_read_from_an_env_file(
    poste_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preuve que le contrôle de la suite voit une vraie clé, sans jamais la citer."""
    for name in POSTE:
        monkeypatch.delenv(name)
    # Sa propre surveillance : celle de la suite ferait, à raison, échouer ce test.
    with external_services.watch_settings(_Unwatched) as seen:
        _Unwatched(_env_file=poste_env)
    assert set(seen) == set(POSTE)
    assert not any(value in " ".join(seen) for value in POSTE.values())


class _Unwatched(Settings):
    """Même lecture que `Settings`, sans l'enveloppe posée par la fixture de la suite."""

    def __init__(self, **values: Any) -> None:
        super(Settings, self).__init__(**values)


def test_the_network_barrier_refuses_the_outside_and_keeps_the_machine() -> None:
    with external_services.watch_network() as refused:
        with pytest.raises(httpx.ConnectError):
            # Adresse de documentation (RFC 5737) : même sans barrière, personne n'y répond.
            httpx.get("http://192.0.2.1/", timeout=1)
        with socket.create_server(("127.0.0.1", 0)) as server:
            socket.create_connection(server.getsockname(), timeout=1).close()
    assert refused == ["192.0.2.1:80"]


def test_every_secret_setting_is_classified() -> None:
    """Un secret ajouté à `Settings` se classe : service extérieur à vider, ou interne."""
    secrets = {
        name
        for name, field in Settings.model_fields.items()
        if SecretStr in (field.annotation, *getattr(field.annotation, "__args__", ()))
    }
    assert secrets - NEUTRAL.keys() == INTERNAL_SECRETS
    assert NEUTRAL.keys() <= Settings.model_fields.keys()
    assert all(variable(name) in os.environ for name in NEUTRAL)
