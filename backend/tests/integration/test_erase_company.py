"""Effacement d'une boutique sur demande (ADR 0154).

Deux boutiques semées pareil : l'une est exportée puis effacée, l'autre ne doit pas
bouger d'un octet. Les refus sont éprouvés **contre la fonction de la base** : la
commande ne fait que les traduire.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app import cli
from app.core.config import REPO_ROOT, Settings
from app.core.errors import sqlstate
from app.main import app
from app.modules.importexport.company_archive import (
    EXCLUDED_COLUMNS,
    EXCLUDED_TABLES,
    EXPORTED_TABLES,
)
from app.modules.platform import service as platform_service
from app.modules.products import service as products_service
from app.seed import seed
from tests.conftest import (
    TEST_BASE_URL,
    TEST_PASSWORD,
    _create_demo_company,
    auth_headers,
    write_headers,
)
from tests.integration import facts_harness as facts
from tests.integration.billing_harness import set_subscription
from tests.integration.test_product_photos import FakeCloudinary, _settings
from tests.integration.test_quotes import _confirm, _convert, _quote, _status
from tests.integration.test_sales_api import _make_product
from tests.integration.test_settlement_receipts import _credit_sale, _customer, _settle
from tests.integration.test_stock_locations import _activate, _locations, _transfer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("cli_bound_to_test_database"),
]

_TENANT_TABLES = text(
    """
    SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
     WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
       AND NOT c.relispartition AND a.attname = 'company_id' AND NOT a.attisdropped
     ORDER BY 1
    """
)


@dataclass(frozen=True)
class Shop:
    company_id: UUID
    slug: str


def _tenant_tables(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        return list(connection.execute(_TENANT_TABLES).scalars())


def _snapshot(engine: Engine, company_id: UUID) -> dict[str, tuple[int, str]]:
    """Table → (lignes, empreinte de leur contenu), dans le contexte de la boutique."""
    found: dict[str, tuple[int, str]] = {}
    tables = _tenant_tables(engine)
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :id, true)"), {"id": str(company_id)}
        )
        for table in [*tables, "companies"]:
            key = "id" if table == "companies" else "company_id"
            row = connection.execute(
                text(
                    f"SELECT count(*), coalesce(md5(string_agg(t::text, '|' ORDER BY t::text)), '')"
                    f" FROM {table} t WHERE t.{key} = :id"
                ),
                {"id": company_id},
            ).one()
            found[table] = (int(row[0]), str(row[1]))
    return found


def _platform(factory: sessionmaker[Any], sql: str, **params: Any) -> list[Any]:
    with factory.begin() as session:
        result = session.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


def _journal(factory: sessionmaker[Any], company_id: UUID) -> list[Any]:
    return _platform(
        factory,
        "SELECT * FROM platform_audit_logs WHERE target_company_id = :id ORDER BY id",
        id=company_id,
    )


def _pause(factory: sessionmaker[Any], shop: Shop) -> None:
    set_subscription(factory, shop.company_id, status="suspended")
    _platform(
        factory, "UPDATE companies SET status = 'suspended' WHERE id = :id", id=shop.company_id
    )
    _platform(
        factory,
        "INSERT INTO platform_audit_logs (action, entity_table, entity_id, target_company_id, "
        "diff, ip_address) VALUES ('update', 'companies', :id, :id, CAST(:diff AS jsonb), "
        "'41.82.0.1')",
        id=shop.company_id,
        diff=json.dumps(
            {
                "before": {"status": "active"},
                "after": {"status": "suspended"},
                "reason": "Demande de Mme Exemple",
            }
        ),
    )


def _new_shop() -> Shop:
    company = _create_demo_company(f"efface-{uuid4().hex[:8]}")
    return Shop(company.company_id, company.slug)


def _export(shop: Shop, folder: Path) -> Path:
    path = folder / f"{shop.slug}.zip"
    assert cli.main(["export-company", "--slug", shop.slug, "--output", str(path)]) == 0
    return path


def _refusal(factory: sessionmaker[Any], company_id: UUID) -> str | None:
    """SQLSTATE rendu par la fonction de la base elle-même, transaction annulée."""
    session = factory()
    try:
        session.execute(text("SELECT erase_company(:id)"), {"id": company_id})
    except DBAPIError as exc:
        return sqlstate(exc)
    finally:
        session.rollback()
        session.close()
    return None


#: Ce que ni la démo ni l'API ne remplissent ici, posé en SQL : au moins une ligne par
#: table, pour que « tout est effacé » porte sur toutes.
_FILL = (
    "INSERT INTO company_logos (company_id, png, sha256, width, height, byte_size, updated_by) "
    "SELECT company_id, decode('89504e470d0a1a0a', 'hex'), repeat('a', 64), 1, 1, 8, id "
    "FROM users WHERE company_id = :id LIMIT 1",
    "INSERT INTO push_subscriptions (company_id, user_id, endpoint, p256dh, auth, device_label) "
    "SELECT company_id, id, 'https://fcm.googleapis.com/' || id, repeat('p', 87), "
    "repeat('a', 22), 'Téléphone' FROM users WHERE company_id = :id LIMIT 1",
    "INSERT INTO notifications (company_id, user_id, type, title) "
    "SELECT company_id, id, 'stock_low', 'Alerte' FROM users WHERE company_id = :id LIMIT 1",
    "INSERT INTO processed_events (company_id, consumer, event_id) "
    "SELECT company_id, 'test', id FROM business_events WHERE company_id = :id LIMIT 1",
    "INSERT INTO job_runs (job, company_id, started_at, status) "
    "VALUES ('test', :id, now(), 'running')",
    "INSERT INTO ml_feature_snapshots (company_id, product_id, as_of, features) "
    "SELECT company_id, id, current_date, '{}' FROM products WHERE company_id = :id LIMIT 1",
    "INSERT INTO forecasts (company_id, product_id, forecast_type, as_of, horizon_date, yhat, "
    "model_name, model_version) SELECT company_id, id, 'demand_qty', current_date, current_date, "
    "1, 'test', '1' FROM products WHERE company_id = :id LIMIT 1",
    "INSERT INTO insights (company_id, insight_type, severity, title, body, dedupe_key) "
    "VALUES (:id, 'stockout_risk', 'info', 'Conseil', 'Texte', 'test')",
    "INSERT INTO export_files (company_id, kind, format, status, requested_by) "
    "SELECT company_id, 'sales', 'csv', 'pending', id FROM users WHERE company_id = :id LIMIT 1",
)


def _fill(
    client: TestClient,
    owner_engine: Engine,
    platform_session_factory: sessionmaker[Any],
    shop: Shop,
) -> None:
    """Devis transformé, bon de livraison, dépôt et transfert, dette encaissée par l'API ;
    le reste en SQL."""
    set_subscription(platform_session_factory, shop.company_id, plan="business")
    login = client.post(
        "/api/v1/auth/login",
        json={
            "company_slug": shop.slug,
            "email": f"gerant@{shop.slug}.example.com",
            "password": TEST_PASSWORD,
        },
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    product = _make_product(client, token, stock="20")
    quote = _quote(client, token, [{"product_id": product, "qty": "2", "unit_price": "1500"}])
    assert _status(client, token, quote["id"], "sent").status_code == 200
    sale = _convert(client, token, quote["id"])
    assert sale.status_code in (200, 201), sale.text
    sale_id = sale.json()["sale_id"]
    confirmed = _confirm(client, token, sale_id)
    assert confirmed.status_code == 200, confirmed.text
    note = client.post(
        "/api/v1/delivery-notes", headers=auth_headers(token), json={"sale_id": sale_id}
    )
    assert note.status_code == 201, note.text
    _activate(client, token)
    places = _locations(client, token)
    moved = _transfer(client, token, places["store"], places["reserve"], product, "5")
    assert moved.status_code == 201, moved.text
    count = client.post("/api/v1/stock-counts", headers=auth_headers(token), json={})
    assert count.status_code == 201, count.text
    counting = f"/api/v1/stock-counts/{count.json()['id']}"
    counted = client.post(
        f"{counting}/entries", headers=auth_headers(token), json={"product_id": product, "qty": "9"}
    )
    assert counted.status_code == 201, counted.text
    validated = client.post(f"{counting}/validate", headers=write_headers(token), json={})
    assert validated.status_code == 200, validated.text
    debt = _credit_sale(client, token, product, _customer(client, token), "2")["debt_id"]
    settled = _settle(client, token, [("cash", "1000")], [(debt, "1000")])
    assert settled.status_code == 201, settled.text
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :id, true)"), {"id": str(shop.company_id)}
        )
        for statement in _FILL:
            connection.execute(text(statement), {"id": shop.company_id})


@pytest.fixture(scope="module")
def shops(
    platform_bound_to_test_database: None,
    owner_engine: Engine,
    session_factory: sessionmaker[Any],
    analytics_session_factory: sessionmaker[Any],
    platform_session_factory: sessionmaker[Any],
) -> tuple[Shop, Shop]:
    made = []
    for name in ("a", "b"):
        slug = f"efface-{name}-{uuid4().hex[:6]}"
        shop = Shop(seed(slug, password=TEST_PASSWORD, days=6, scale=0.4), slug)
        with TestClient(app, base_url=TEST_BASE_URL) as client:
            _fill(client, owner_engine, platform_session_factory, shop)
        today = facts.today_in_company(session_factory, shop.company_id)
        facts.rebuild(analytics_session_factory, shop.company_id, [today])
        made.append(shop)
    return made[0], made[1]


def _platform_traces(
    owner_engine: Engine, platform_session_factory: sessionmaker[Any], shop: Shop
) -> None:
    """Ce que la plateforme garde d'une boutique : paiement avec note, demande
    d'inscription avec son jeton, accès support."""
    member = uuid4()
    _platform(
        platform_session_factory,
        "INSERT INTO platform_users (id, email, password_hash, display_name, role) "
        "VALUES (:id, :email, 'x', 'Équipe', 'administrator')",
        id=member,
        email=f"{member.hex[:10]}@example.com",
    )
    _platform(
        platform_session_factory,
        "INSERT INTO subscription_payments (subscription_id, amount_fcfa, paid_at, method, note, "
        "recorded_by, idempotency_key) SELECT id, 4900, now(), 'wave', 'Versé par Mme Exemple', "
        ":member, :key FROM subscriptions WHERE company_id = :id",
        member=member,
        key=uuid4().hex,
        id=shop.company_id,
    )
    _platform(
        platform_session_factory,
        "INSERT INTO support_sessions (company_id, platform_user_id, justification, expires_at, "
        "ended_at) VALUES (:id, :member, 'Appel de Mme Exemple', now() + interval '1 hour', now())",
        id=shop.company_id,
        member=member,
    )
    with owner_engine.begin() as connection:
        request = connection.execute(
            text(
                "INSERT INTO signup_requests (shop_name, full_name, phone, email, password_hash, "
                "legal_version, legal_accepted_at, path, status, decided_at, decided_via, "
                "activated_company_id) VALUES ('Chez Exemple', 'Mme Exemple', :phone, :email, 'x', "
                "'2026-12-27', now(), 'email', 'activated', now(), 'email_link', :id) RETURNING id"
            ),
            {
                "id": shop.company_id,
                "phone": f"+22177{uuid4().int % 10**7:07d}",
                "email": f"contact@{shop.slug}.example.com",
            },
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO signup_email_tokens (request_id, token_hash, expires_at) "
                "VALUES (:request, :hash, now() + interval '1 day')"
            ),
            {"request": request, "hash": uuid4().hex * 2},
        )


def _mentions(engine: Engine, needle: str) -> list[str]:
    """Tables hors RLS (plateforme) dont une ligne contient encore ce texte."""
    with engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
                "AND relkind = 'r' AND NOT relrowsecurity"
            )
        ).scalars()
        return [
            table
            for table in tables
            if connection.execute(
                text(f"SELECT EXISTS (SELECT 1 FROM {table} t WHERE t::text ILIKE :needle)"),
                {"needle": f"%{needle}%"},
            ).scalar_one()
        ]


def test_everything_goes_and_the_neighbour_does_not_move(
    shops: tuple[Shop, Shop],
    owner_engine: Engine,
    platform_session_factory: sessionmaker[Any],
    cli_session_factory: sessionmaker[Any],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gone, neighbour = shops
    for shop in shops:
        _platform_traces(owner_engine, platform_session_factory, shop)
    before = _snapshot(owner_engine, gone.company_id)
    empty = sorted(table for table, (count, _) in before.items() if count == 0)
    assert empty == [], f"tables que ce test n'éprouve pas : {empty}"
    kept = _snapshot(owner_engine, neighbour.company_id)
    with platform_session_factory.begin() as session:
        overview = platform_service.stats_overview(session)
    revenue_sql = "SELECT sum(amount_fcfa) FROM subscription_payments"
    revenue = _platform(platform_session_factory, revenue_sql)

    _pause(platform_session_factory, gone)
    archive = _export(gone, tmp_path)
    capsys.readouterr()

    # Sans --confirm : le compte rendu, et rien d'effacé.
    paused = _snapshot(owner_engine, gone.company_id)
    assert cli.main(["erase-company", "--slug", gone.slug]) == 0
    assert "ESSAI À BLANC" in capsys.readouterr().out
    assert _snapshot(owner_engine, gone.company_id) == paused

    assert cli.main(["erase-company", "--slug", gone.slug, "--confirm"]) == 0
    report = capsys.readouterr().out
    assert "EFFACÉE le" in report

    after = _snapshot(owner_engine, gone.company_id)
    left = {table: count for table, (count, _) in after.items() if count}
    assert left == {"companies": 1, "subscriptions": 1}
    assert _snapshot(owner_engine, neighbour.company_id) == kept, "la voisine a changé"

    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :id, true)"), {"id": str(gone.company_id)}
        )
        company = connection.execute(
            text("SELECT * FROM companies WHERE id = :id"), {"id": gone.company_id}
        ).one()
    assert company.name == "Boutique effacée"
    assert company.slug.startswith("effacee-")
    assert company.deleted_at is not None
    assert company.settings == {}
    personal = ("address", "phone", "wave_number", "ninea", "rc", "receipt_footer", "email")
    assert [getattr(company, column) for column in personal] == [None] * len(personal)

    # Le journal : la preuve, et plus un nom, un motif ni une adresse IP.
    journal = _journal(platform_session_factory, gone.company_id)
    assert [row.action for row in journal][-2:] == ["export", "erase"]
    proof = journal[-1].diff
    assert proof["export"]["sha256"] == journal[-2].diff["after"]["sha256"]
    assert proof["deleted"]["sales"] == before["sales"][0]
    assert proof["deleted"]["audit_logs"] == before["audit_logs"][0]
    assert all(row.ip_address is None for row in journal)
    assert journal[-3].diff == {"before": {"status": "active"}, "after": {"status": "suspended"}}
    # La recette reste, sans sa note ; la voisine garde la sienne.
    notes = dict(
        _platform(
            platform_session_factory,
            "SELECT s.company_id, p.note FROM subscription_payments p "
            "JOIN subscriptions s ON s.id = p.subscription_id WHERE s.company_id IN (:a, :b)",
            a=gone.company_id,
            b=neighbour.company_id,
        )
    )
    assert notes == {gone.company_id: None, neighbour.company_id: "Versé par Mme Exemple"}
    assert _platform(platform_session_factory, revenue_sql) == revenue
    assert _mentions(owner_engine, gone.slug) == []
    assert _mentions(owner_engine, neighbour.slug) == ["signup_requests"]

    # Elle quitte les comptes de l'administration, et l'identifiant ne désigne plus rien.
    with platform_session_factory.begin() as session:
        assert platform_service.stats_overview(session).companies.total == (
            overview.companies.total - 1
        )
    assert (
        cli.main(["erase-company", "--slug", gone.slug, "--confirm"]) == cli.EXIT_COMPANY_NOT_FOUND
    )
    assert _refusal(cli_session_factory, gone.company_id) is None

    with zipfile.ZipFile(archive) as content:
        names = set(content.namelist())
        assert {f"{name}.csv" for name in EXPORTED_TABLES.values()} <= names
        assert {"boutique.csv", "logo.png", "LISEZ-MOI.txt"} <= names
        sales = list(
            csv.DictReader(
                io.StringIO(content.read("ventes.csv").decode("utf-8-sig")), delimiter=";"
            )
        )
        everything = b"".join(content.read(name) for name in names)
    assert len(sales) == before["sales"][0]
    assert b"$argon2" not in everything
    assert neighbour.slug.encode() not in everything
    assert archive.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("status", ["trial", "active", "past_due"])
def test_the_database_refuses_a_running_subscription(
    platform_session_factory: sessionmaker[Any],
    cli_session_factory: sessionmaker[Any],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    status: str,
) -> None:
    shop = _new_shop()
    _pause(platform_session_factory, shop)
    _export(shop, tmp_path)
    assert _refusal(cli_session_factory, shop.company_id) is None  # effaçable : témoin
    # L'accès reste coupé : c'est bien l'abonnement qui refuse.
    set_subscription(platform_session_factory, shop.company_id, status=status)
    assert _refusal(cli_session_factory, shop.company_id) == "CG074"
    arguments = ["erase-company", "--slug", shop.slug, "--confirm"]
    assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED
    assert "n'est pas en pause" in capsys.readouterr().err


def test_a_paying_shop_is_stopped_at_the_clients_request_then_erasable(
    platform_session_factory: sessionmaker[Any],
    cli_session_factory: sessionmaker[Any],
    tmp_path: Path,
) -> None:
    shop = _new_shop()
    set_subscription(platform_session_factory, shop.company_id, status="active")
    arguments = ["suspend-subscription", "--slug", shop.slug, "--reason", "Demande du client"]
    assert cli.main(arguments) == 0
    journal = _journal(platform_session_factory, shop.company_id)
    assert [(row.entity_table, row.diff["after"]["status"]) for row in journal] == [
        ("subscriptions", "suspended"),
        ("companies", "suspended"),
    ]
    assert cli.main(arguments) == 0  # relancée : rien de plus
    assert len(_journal(platform_session_factory, shop.company_id)) == len(journal)
    _export(shop, tmp_path)
    assert _refusal(cli_session_factory, shop.company_id) is None

    set_subscription(platform_session_factory, shop.company_id, is_license=True)
    assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED


def test_the_database_refuses_a_licence_and_an_open_shop(
    platform_session_factory: sessionmaker[Any],
    cli_session_factory: sessionmaker[Any],
    tmp_path: Path,
) -> None:
    shop = _new_shop()
    _pause(platform_session_factory, shop)
    _export(shop, tmp_path)
    set_subscription(platform_session_factory, shop.company_id, is_license=True)
    assert _refusal(cli_session_factory, shop.company_id) == "CG074"
    set_subscription(platform_session_factory, shop.company_id, is_license=False)
    _platform(
        platform_session_factory,
        "UPDATE companies SET status = 'active' WHERE id = :id",
        id=shop.company_id,
    )
    assert _refusal(cli_session_factory, shop.company_id) == "CG074"


def test_the_export_is_required_recent_and_made_during_this_pause(
    platform_session_factory: sessionmaker[Any],
    cli_session_factory: sessionmaker[Any],
    owner_engine: Engine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shop = _new_shop()
    # Une boutique qui travaille ne s'exporte pas ainsi : ses données bougeraient encore.
    output = tmp_path / "trop-tot.zip"
    arguments = ["export-company", "--slug", shop.slug, "--output", str(output)]
    assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED
    assert not output.exists()

    _pause(platform_session_factory, shop)
    assert _refusal(cli_session_factory, shop.company_id) == "CG075"
    capsys.readouterr()
    arguments = ["erase-company", "--slug", shop.slug, "--confirm"]
    assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED
    assert "export-company" in capsys.readouterr().err

    path = _export(shop, tmp_path)
    assert _refusal(cli_session_factory, shop.company_id) is None
    # Jamais par-dessus une archive déjà faite.
    arguments = ["export-company", "--slug", shop.slug, "--output", str(path)]
    assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED

    # Rouverte puis remise en pause : elle a pu vendre entre-temps, l'export ne vaut plus.
    _pause(platform_session_factory, shop)
    assert _refusal(cli_session_factory, shop.company_id) == "CG075"
    path.unlink()
    _export(shop, tmp_path)
    assert _refusal(cli_session_factory, shop.company_id) is None
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE platform_audit_logs SET occurred_at = now() - interval '31 days' "
                "WHERE target_company_id = :id AND action = 'export'"
            ),
            {"id": shop.company_id},
        )
    assert _refusal(cli_session_factory, shop.company_id) == "CG075"


def test_photos_are_handed_over_then_erased_or_nothing_is(
    platform_session_factory: sessionmaker[Any],
    owner_engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shop, other = _new_shop(), _new_shop()
    folder = products_service.photo_folder(shop.company_id)
    neighbour_photo = f"{products_service.photo_folder(other.company_id)}/voisine"
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.company_id', :id, true)"), {"id": str(shop.company_id)}
        )
        connection.execute(
            text(
                "INSERT INTO products (company_id, sku, name, photo_public_id, photo_version, "
                "photo_width, photo_height) VALUES (:id, 'A-1', '=1+1', :photo, 7, 10, 10)"
            ),
            {"id": shop.company_id, "photo": f"{folder}/article"},
        )
    _pause(platform_session_factory, shop)

    # Sans compte Cloudinary (conteneur de l'API d'un autre poste…) : refus, rien n'est touché.
    _settings(
        monkeypatch,
        cloudinary_cloud_name=None,
        cloudinary_api_key=None,
        cloudinary_api_secret=None,
    )
    refused = ["export-company", "--slug", shop.slug, "--output", str(tmp_path / "x.zip")]
    assert cli.main(refused) == cli.EXIT_ERASURE_REFUSED
    assert not (tmp_path / "x.zip").exists()

    cloud = FakeCloudinary()
    now = datetime.now(UTC)
    for public_id in (f"{folder}/article", f"{folder}/orpheline", neighbour_photo):
        cloud.images[public_id] = {"created_at": now}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "res.cloudinary.com":
            assert request.url.path.endswith(f"/v7/{folder}/article.jpg")
            return httpx.Response(200, content=b"jpeg-de-l-article")
        return cloud.handle(request)

    _settings(monkeypatch)
    monkeypatch.setattr(
        products_service,
        "http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handle)),
    )
    with zipfile.ZipFile(_export(shop, tmp_path)) as content:
        assert content.read("photos/article.jpg") == b"jpeg-de-l-article"
        # Aucune formule dans un export (ADR 0045).
        assert "'=1+1" in content.read("articles.csv").decode("utf-8-sig")

    # Cloudinary en panne : la transaction est annulée, la commande se relance.
    paused = _snapshot(owner_engine, shop.company_id)
    cloud.down = True
    arguments = ["erase-company", "--slug", shop.slug, "--confirm"]
    assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED
    assert "rien n'est effacé" in capsys.readouterr().err
    assert _snapshot(owner_engine, shop.company_id) == paused
    cloud.down = False
    assert cli.main(arguments) == 0
    assert list(cloud.images) == [neighbour_photo]
    assert "2 supprimée(s)" in capsys.readouterr().out


def test_every_table_of_a_shop_is_exported_or_named_as_left_out(owner_engine: Engine) -> None:
    """Une table neuve à `company_id` se classe dans `company_archive.py`."""
    tables = set(_tenant_tables(owner_engine))
    assert set(EXPORTED_TABLES) & set(EXCLUDED_TABLES) == set()
    assert set(EXPORTED_TABLES) | set(EXCLUDED_TABLES) == tables
    assert "password_hash" in EXCLUDED_COLUMNS


def test_the_eraser_reaches_every_table_of_a_shop_and_nothing_can_become_it(
    owner_engine: Engine,
) -> None:
    """T36 — `coges_eraser` : NOLOGIN, sans BYPASSRLS, DELETE sur les tables d'une boutique
    et sur les demandes d'inscription, jamais ailleurs. Une table neuve doit lui accorder
    `SELECT, DELETE` dans sa migration (si le rôle existe : il est absent du sur-site)."""
    with owner_engine.connect() as connection:
        role = connection.execute(
            text(
                "SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles "
                "WHERE rolname = 'coges_eraser'"
            )
        ).one()
        deletable = set(
            connection.execute(
                text(
                    "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
                    "AND relkind IN ('r', 'p') AND NOT relispartition "
                    "AND has_table_privilege('coges_eraser', oid, 'DELETE')"
                )
            ).scalars()
        )
        members = connection.execute(
            text(
                "SELECT m.member::regrole::text, m.inherit_option FROM pg_auth_members m "
                "WHERE m.roleid = 'coges_eraser'::regrole"
            )
        ).all()
        callers = set(
            connection.execute(
                text(
                    "SELECT rolname FROM pg_roles WHERE rolname LIKE 'coges%' AND NOT rolsuper "
                    "AND has_function_privilege(oid, 'erase_company(uuid)', 'EXECUTE')"
                )
            ).scalars()
        )
        function = connection.execute(
            text(
                "SELECT pg_get_userbyid(proowner) AS owner, prosecdef, proconfig FROM pg_proc "
                "WHERE proname = 'erase_company'"
            )
        ).one()
    assert (role.rolcanlogin, role.rolbypassrls, role.rolsuper) == (False, False, False)
    expected = set(_tenant_tables(owner_engine)) - {"subscriptions"}
    assert deletable == expected | {"signup_requests", "signup_email_tokens"}
    assert [tuple(row) for row in members] == [("coges_owner", False)]
    assert callers == {"coges_eraser", "coges_cli"}
    assert (function.owner, function.prosecdef) == ("coges_eraser", True)
    assert function.proconfig == ["search_path=pg_catalog, public"]


def test_neither_the_api_nor_the_administration_can_erase(
    session_factory: sessionmaker[Any],
    platform_session_factory: sessionmaker[Any],
    cli_session_factory: sessionmaker[Any],
    tmp_path: Path,
) -> None:
    """L'administration peut suspendre et écrire une fausse trace d'export : elle franchirait
    les refus. C'est le droit d'appeler la fonction qui lui manque, même boutique prête."""
    shop = _new_shop()
    _pause(platform_session_factory, shop)
    _export(shop, tmp_path)
    assert _refusal(cli_session_factory, shop.company_id) is None  # effaçable : témoin
    for factory in (session_factory, platform_session_factory):
        assert _refusal(factory, shop.company_id) == "42501"
        with factory() as session, pytest.raises(DBAPIError) as refused:
            session.execute(text("SET ROLE coges_cli"))
        assert sqlstate(refused.value) == "42501"


def test_the_command_role_has_exactly_what_the_commands_need(owner_engine: Engine) -> None:
    """T36 — `coges_cli` : aucune table commerciale, aucun DELETE, une seule fonction."""
    privileges = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
    with owner_engine.connect() as connection:
        role = connection.execute(
            text(
                "SELECT rolcanlogin, rolbypassrls, rolsuper, rolcreaterole FROM pg_roles "
                "WHERE rolname = 'coges_cli'"
            )
        ).one()
        links = connection.execute(
            text(
                "SELECT count(*) FROM pg_auth_members "
                "WHERE 'coges_cli'::regrole IN (roleid, member) AND member <> 10"
            )
        ).scalar_one()
        granted: dict[tuple[str, str], set[str]] = {}
        for table, privilege, column in connection.execute(
            text(
                "SELECT c.relname, p, a.attname FROM pg_class c JOIN pg_attribute a "
                "ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
                "CROSS JOIN unnest(CAST(:privileges AS text[])) p "
                "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p', 'v') "
                "AND has_column_privilege('coges_cli', c.oid, a.attnum, p)"
            ),
            {"privileges": list(privileges)},
        ):
            granted.setdefault((table, privilege), set()).add(column)
        deletable = connection.execute(
            text(
                "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace "
                "AND relkind IN ('r', 'p') "
                "AND has_table_privilege('coges_cli', oid, 'DELETE, TRUNCATE, TRIGGER')"
            )
        ).scalar_one()
        definer = connection.execute(
            text(
                "SELECT array_agg(proname::text) FROM pg_proc WHERE prosecdef "
                "AND pronamespace = 'public'::regnamespace "
                "AND has_function_privilege('coges_cli', oid, 'EXECUTE')"
            )
        ).scalar_one()
    assert tuple(role) == (True, False, False, False)
    assert links == 0, "coges_cli ne prend aucun rôle, et aucun rôle ne le prend"
    assert set(granted) == {
        ("companies", "SELECT"),
        ("companies", "UPDATE"),
        ("subscriptions", "SELECT"),
        ("subscriptions", "UPDATE"),
        ("platform_audit_logs", "SELECT"),
        ("platform_audit_logs", "INSERT"),
    }
    assert granted["companies", "SELECT"] == {"id", "name", "slug", "status", "deleted_at"}
    assert granted["companies", "UPDATE"] == {"status"}
    assert granted["subscriptions", "UPDATE"] == {"status", "updated_at"}
    assert granted["platform_audit_logs", "SELECT"] == {"id", "occurred_at"}
    assert deletable == 0
    assert definer == ["erase_company"]


def test_the_journal_still_refuses_any_other_deletion(
    shops: tuple[Shop, Shop], owner_engine: Engine
) -> None:
    """Les triggers ne cèdent qu'à `coges_eraser` : le propriétaire lui-même est refusé."""
    neighbour = shops[1]
    for table in ("inventory_movements", "stock_transfers", "sale_items"):
        with owner_engine.connect() as connection, connection.begin() as transaction:
            connection.execute(
                text("SELECT set_config('app.company_id', :id, true)"),
                {"id": str(neighbour.company_id)},
            )
            with pytest.raises(DBAPIError) as refused:
                connection.execute(text(f"DELETE FROM {table}"))
            # Refusé par le trigger (`RAISE`), pas par une clé étrangère.
            assert "at RAISE" in str(refused.value), table
            transaction.rollback()


@pytest.fixture
def alembic_config(migrated_database: str) -> Config:
    config = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "backend" / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    return config


def test_the_revision_goes_down_and_up_again(alembic_config: Config, owner_engine: Engine) -> None:
    triggers = text(
        "SELECT tgname, pg_get_triggerdef(oid) FROM pg_trigger "
        "WHERE NOT tgisinternal AND (tgtype & 8) <> 0 AND tgparentid = 0 ORDER BY 1"
    )
    with owner_engine.connect() as connection:
        before = connection.execute(triggers).all()
    assert all("coges_eraser" in row[1] for row in before), "un trigger bloquerait l'effacement"
    command.downgrade(alembic_config, "0062")
    try:
        with owner_engine.connect() as connection:
            assert not any("coges_eraser" in row[1] for row in connection.execute(triggers))
            exists = "SELECT to_regprocedure('erase_company(uuid)') IS NOT NULL"
            assert connection.execute(text(exists)).scalar_one() is False
    finally:
        command.upgrade(alembic_config, "head")
    with owner_engine.connect() as connection:
        assert connection.execute(triggers).all() == before


@pytest.mark.parametrize(
    ("environment", "roles", "outcome"),
    [
        ("production", {"coges_eraser", "coges_cli", "neondb_owner"}, True),
        ("production", {"coges_eraser", "neondb_owner"}, "refus"),  # script d'avant coges_cli
        ("production", {"neondb_owner"}, "refus"),  # Neon : le script a été oublié
        ("production", set(), False),  # PC sur site : ni rôle, ni commande
        ("ci", set(), "refus"),
    ],
)
def test_the_revision_wants_the_role_except_on_site(
    monkeypatch: pytest.MonkeyPatch, environment: str, roles: set[str], outcome: bool | str
) -> None:
    path = REPO_ROOT / "backend" / "migrations" / "versions" / "0063_erase_company.py"
    spec = importlib.util.spec_from_file_location("revision_0063", path)
    assert spec is not None and spec.loader is not None
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    monkeypatch.setenv("COGES_ENV", environment)
    monkeypatch.setattr(revision, "_role_exists", lambda role: role in roles)
    if outcome == "refus":
        with pytest.raises(RuntimeError, match=r"create_eraser_role\.sql"):
            revision._eraser_is_available()
    else:
        assert revision._eraser_is_available() is outcome


def test_without_its_own_address_the_command_refuses_in_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Jamais de repli sur l'adresse de l'administration."""

    def missing() -> Any:
        return Settings(env="ci", database_url_cli=None).require_cli_url()

    monkeypatch.setattr("app.modules.platform.service.get_cli_session_factory", missing)
    for arguments in (
        ["suspend-subscription", "--slug", "x-x", "--reason", "Demande du client"],
        ["export-company", "--slug", "x-x", "--output", "/nulle/part.zip"],
        ["erase-company", "--slug", "x-x", "--confirm"],
    ):
        assert cli.main(arguments) == cli.EXIT_ERASURE_REFUSED
        assert "COGES_DATABASE_URL_CLI est absent" in capsys.readouterr().err


def _schema_rights(engine: Engine) -> dict[str, bool]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT rolname::text, has_schema_privilege(oid, 'public', 'USAGE') FROM pg_roles "
                "WHERE rolname IN ('coges_eraser', 'coges_cli')"
            )
        ).all()
        rights = {str(name): bool(usage) for name, usage in rows}
        rights["PUBLIC"] = bool(
            connection.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_namespace n, "
                    "LATERAL aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) a "
                    "WHERE n.nspname = 'public' AND a.grantee = 0 AND a.privilege_type = 'USAGE')"
                )
            ).scalar_one()
        )
    return rights


def test_the_migration_alone_opens_the_schema_as_on_neon(
    owner_engine: Engine, migrated_database: str, tmp_path: Path
) -> None:
    """Production : PUBLIC n'a pas USAGE sur `public`, et le script des rôles tourne dans
    `neondb`, donc sans effet sur les droits de cette base. Tout doit venir de la 0063."""
    config = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "backend" / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    command.downgrade(config, "0062")
    try:
        after_downgrade = _schema_rights(owner_engine)
        # Même si le volume local a reçu ces droits d'un ancien script : la base de Neon.
        with owner_engine.begin() as connection:
            connection.execute(
                text("REVOKE ALL ON SCHEMA public FROM PUBLIC, coges_eraser, coges_cli")
            )
        bare = {"PUBLIC": False, "coges_cli": False, "coges_eraser": False}
        assert _schema_rights(owner_engine) == bare
    finally:
        command.upgrade(config, "head")
    assert _schema_rights(owner_engine) == {**bare, "coges_cli": True, "coges_eraser": True}
    assert after_downgrade == bare, "le retour arrière rend les droits de schéma"

    shop = _new_shop()
    reason = ["--reason", "Effacement demandé par le client"]
    assert cli.main(["suspend-subscription", "--slug", shop.slug, *reason]) == 0
    _export(shop, tmp_path)
    assert cli.main(["erase-company", "--slug", shop.slug, "--confirm"]) == 0
    assert cli.main(["erase-company", "--slug", shop.slug]) == cli.EXIT_COMPANY_NOT_FOUND
