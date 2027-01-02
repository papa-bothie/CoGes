"""Consommation de la plateforme et alertes par e-mail (prompt 58, bloc C, ADR 0164).

Faux Cloudinary et faux mailer (ADR 0158). Les tâches de nuit sont posées dans `job_runs`.
"""

from __future__ import annotations

import json
from collections import namedtuple
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from alembic import command
from alembic.config import Config
from celery.exceptions import Retry
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.core import mailer
from app.core.config import get_settings
from app.main import app
from app.modules.products import service as products_service
from app.modules.system import consumption
from app.workers.beat import CHECK_REVENUE, JOB_FRESHNESS, REBUILD_STOCK, USAGE_DAILY
from app.workers.tasks import platform as tasks
from tests.conftest import BACKEND_ROOT, TEST_BASE_URL, DemoCompany, auth_headers
from tests.integration.ops_harness import add_run, clear_job_runs
from tests.integration.platform_harness import create_platform_account, platform_login

USAGE = "/api/v1/platform/system/usage"
TEAM = "equipe@example.com"
GB = 1024**3
Usage = namedtuple("Usage", "total used free")


class FakeCloudinary:
    def __init__(self) -> None:
        self.body: Any = {}
        self.status = 200
        self.down = False
        self.calls: list[httpx.Request] = []

    def meters(self, transformations: float, bandwidth: float, storage: float) -> None:
        """La forme de la documentation : aucun total en crédits."""
        self.body = {
            "plan": "Free",
            "last_updated": "2026-12-31",
            "transformations": {
                "usage": 10,
                "limit": 100,
                "used_percent": transformations,
            },
            "bandwidth": {"usage": 10, "limit": 100, "used_percent": bandwidth},
            "storage": {"usage": storage, "limit": 100},
            "objects": {"usage": 12},
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.down:
            raise httpx.ConnectError("injoignable")
        return httpx.Response(self.status, json=self.body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))


class Morning:
    """Une plateforme saine, que chaque test dérègle ; `run` joue le matin de 7 h."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, owner_engine: Engine) -> None:
        self.monkeypatch = monkeypatch
        self.owner = owner_engine
        self.sent: list[dict[str, Any]] = []
        self.cloud = FakeCloudinary()
        self.cloud.meters(10, 5, 1)
        self.disk = Usage(100 * GB, 40 * GB, 60 * GB)
        self.now = datetime.now(UTC)
        self.partitions: list[str] = []
        self.smtp_down = False

    def settings(self, **update: Any) -> None:
        patched = get_settings().model_copy(update=update)
        for module in (tasks, consumption, products_service, mailer):
            self.monkeypatch.setattr(module, "get_settings", lambda: patched)

    def send(self, **message: Any) -> bool:
        if self.smtp_down:
            raise OSError("SMTP injoignable")
        self.sent.append(message)
        return True

    def run(self, days: float = 0) -> list[dict[str, Any]]:
        """Les e-mails partis ce matin-là, `days` jours après le premier."""
        before = len(self.sent)
        moment = (self.now + timedelta(days=days)).isoformat()
        assert tasks.usage_daily(moment) is True
        tasks.usage_alerts.run(moment)
        return self.sent[before:]

    def rows(self, sql: str) -> list[Any]:
        with self.owner.connect() as connection:
            return list(connection.execute(text(sql)).all())


def _reset(owner_engine: Engine) -> None:
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM platform_alerts"))
        connection.execute(text("DELETE FROM platform_usage_daily"))
    clear_job_runs(owner_engine)


@pytest.fixture
def morning(
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: Engine,
    workers_bound_to_test_database: None,
    platform_bound_to_test_database: None,
) -> Iterator[Morning]:
    _reset(owner_engine)
    state = Morning(monkeypatch, owner_engine)
    state.settings(
        platform_alert_email=TEAM,
        smtp_host="smtp.test",
        sentry_dsn=SecretStr("https://cle@sentry.test/1"),
        cloudinary_cloud_name="coges-test",
        cloudinary_api_key="cle",
        cloudinary_api_secret=SecretStr("secret-de-test"),
    )
    monkeypatch.setattr(mailer, "send_email", state.send)
    monkeypatch.setattr(products_service, "http_client", state.cloud.client)
    monkeypatch.setattr(tasks.shutil, "disk_usage", lambda _path: state.disk)
    monkeypatch.setattr(tasks.platform_service, "is_on_site", lambda: False)
    monkeypatch.setattr(tasks.usage_alerts, "delay", lambda *args: None)
    monkeypatch.setattr(
        consumption.service, "partition_problems", lambda _repository, _now: state.partitions
    )
    # Les tâches ont tourné, y compris les jours simulés plus loin.
    for job in JOB_FRESHNESS:
        add_run(owner_engine, job, hours_ago=-24 * 30)
    yield state
    _reset(owner_engine)


def _stop(owner_engine: Engine, job: str, *, hours_ago: float, status: str = "ok") -> None:
    """`job` n'a plus tourné depuis `hours_ago` heures."""
    from tests.integration.ops_harness import as_ops

    as_ops(owner_engine, "DELETE FROM job_runs WHERE job = :job", {"job": job})
    add_run(owner_engine, job, hours_ago=hours_ago, status=status)


# ------------------------------------------------------------------ le relevé


def test_a_healthy_morning_is_recorded_and_says_nothing(morning: Morning) -> None:
    assert morning.run() == []
    [row] = morning.rows("SELECT * FROM platform_usage_daily")
    assert row.day == morning.now.astimezone(ZoneInfo("Africa/Dakar")).date()
    assert (row.cloudinary_state, str(row.cloudinary_percent), row.cloudinary_basis) == (
        "ok",
        "10.00",
        "transformations",
    )
    assert row.cloudinary_as_of == date(2026, 12, 31)
    assert row.database_bytes > 0
    assert (row.disk_percent, row.disk_free_bytes) == (40, 60 * GB)
    sizes = [item["size_bytes"] for item in row.largest_tables]
    assert len(sizes) == 10 and sizes == sorted(sizes, reverse=True)
    [request] = morning.cloud.calls
    assert request.url.path == "/v1_1/coges-test/usage"
    assert request.headers["authorization"].startswith("Basic ")


def test_partitions_count_with_their_table(morning: Morning) -> None:
    with morning.owner.connect() as connection:
        names = connection.execute(
            text("SELECT relname FROM pg_class WHERE relispartition AND relkind = 'r'")
        ).scalars()
        partitions = set(names)
    morning.run()
    [row] = morning.rows("SELECT largest_tables FROM platform_usage_daily")
    shown = {item["name"] for item in row.largest_tables}
    assert partitions and not shown & partitions


def test_run_again_the_same_day_it_rewrites_the_line(morning: Morning) -> None:
    morning.run()
    morning.disk = Usage(100 * GB, 50 * GB, 50 * GB)
    morning.run()
    [row] = morning.rows("SELECT disk_percent FROM platform_usage_daily")
    assert row.disk_percent == 50


def test_the_credits_total_wins_when_it_exists(morning: Morning) -> None:
    morning.cloud.meters(95, 5, 1)
    morning.cloud.body["credits"] = {"usage": 5.5, "limit": 25, "used_percent": 22.0}
    assert morning.run() == []
    [row] = morning.rows("SELECT * FROM platform_usage_daily")
    assert (row.cloudinary_basis, str(row.cloudinary_used)) == ("credits", "5.50")


# ------------------------------------------------------------------ les seuils


@pytest.mark.parametrize(("percent", "alerts"), [(79.99, 0), (80, 1), (104.2, 1)])
def test_cloudinary_threshold(morning: Morning, percent: float, alerts: int) -> None:
    morning.cloud.meters(1, percent, 1)
    sent = morning.run()
    assert len(sent) == alerts
    if sent:
        assert sent[0]["to"] == [TEAM]
        assert f"{int(percent)} % de la limite (trafic)" in sent[0]["body"]


@pytest.mark.parametrize(
    ("used", "alerts"), [(84, 0), (84.01, 1), (85, 1)], ids=["84", "arrondi", "85"]
)
def test_disk_threshold(morning: Morning, used: float, alerts: int) -> None:
    """Arrondi au-dessus, comme `df` et `check.sh`."""
    morning.disk = Usage(100 * GB, int(used * GB), int((100 - used) * GB))
    sent = morning.run()
    assert len(sent) == alerts
    if sent:
        assert "plein à 85 %" in sent[0]["body"]


def test_a_missing_partition_is_told(morning: Morning) -> None:
    morning.partitions = ["audit_partition_missing:2027-03", "audit_default_not_empty"]
    [message] = morning.run()
    assert "partition manquante (03/2027)" in message["body"]
    assert "partition par défaut" in message["body"]


# ------------------------------------------------------------------ le rythme


def test_one_mail_then_one_a_week_then_back_to_normal(morning: Morning) -> None:
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    [first] = morning.run()
    assert first["subject"] == "CoGes — une alerte à regarder"
    assert "il reste 10,0 Go" in first["body"]
    assert morning.run() == [], "relancée le même jour"
    for day in range(1, 7):
        assert morning.run(day) == [], f"jour {day}"
    [reminder] = morning.run(7)
    assert "Toujours en cours" in reminder["body"] and "Depuis le" in reminder["body"]
    assert morning.run(8) == []
    morning.disk = Usage(100 * GB, 40 * GB, 60 * GB)
    [end] = morning.run(9)
    assert end["subject"] == "CoGes — revenu à la normale"
    assert "Terminé le" in end["body"]
    assert morning.run(10) == []
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    assert len(morning.run(11)) == 1, "une rechute est une nouvelle alerte"


def test_several_alerts_make_a_single_mail(morning: Morning) -> None:
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    morning.cloud.meters(1, 1, 85)
    [message] = morning.run()
    assert message["subject"] == "CoGes — 2 alertes à regarder"
    morning.cloud.meters(1, 1, 10)
    [second] = morning.run(1)
    assert second["subject"] == "CoGes — revenu à la normale"
    assert "Cloudinary" in second["body"] and "Disque" not in second["body"]


@pytest.mark.parametrize("failure", ["down", "refused", "unreadable"])
def test_an_impossible_measure_changes_nothing(morning: Morning, failure: str) -> None:
    morning.cloud.meters(1, 90, 1)
    assert len(morning.run()) == 1
    if failure == "down":
        morning.cloud.down = True
    elif failure == "refused":
        morning.cloud.status = 420
    else:
        morning.cloud.body = {"plan": "Free", "bandwidth": "beaucoup"}
    assert morning.run(1) == []
    states = morning.rows("SELECT cloudinary_state FROM platform_usage_daily ORDER BY day")
    assert [row.cloudinary_state for row in states] == ["ok", "unavailable"]
    assert len(morning.rows("SELECT 1 FROM platform_alerts WHERE resolved_at IS NULL")) == 1
    assert morning.rows("SELECT database_bytes FROM platform_usage_daily")[1].database_bytes > 0


def test_an_unreadable_disk_is_said_and_raises_nothing(morning: Morning) -> None:
    def refuse(_path: Any) -> Any:
        raise OSError("illisible")

    morning.monkeypatch.setattr(tasks.shutil, "disk_usage", refuse)
    assert morning.run() == []
    [row] = morning.rows("SELECT disk_percent FROM platform_usage_daily")
    assert row.disk_percent is None


def test_without_cloudinary_nothing_fails(morning: Morning) -> None:
    morning.settings(platform_alert_email=TEAM, smtp_host="smtp.test", cloudinary_cloud_name=None)
    assert morning.run() == []
    assert morning.cloud.calls == []
    [row] = morning.rows("SELECT cloudinary_state FROM platform_usage_daily")
    assert row.cloudinary_state == "not_configured"


# ------------------------------------------------------------------ l'envoi


def test_without_an_address_the_alert_waits(morning: Morning) -> None:
    morning.settings(platform_alert_email=None, smtp_host="smtp.test")
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    assert morning.run() == []
    [alert] = morning.rows("SELECT last_notified_at FROM platform_alerts")
    assert alert.last_notified_at is None
    morning.settings(platform_alert_email=TEAM, smtp_host="smtp.test")
    assert len(morning.run(1)) == 1


def test_a_failed_send_is_retried_and_never_marked(morning: Morning) -> None:
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    morning.smtp_down = True
    with pytest.raises((Retry, OSError)):
        morning.run()
    assert morning.rows("SELECT last_notified_at FROM platform_alerts")[0][0] is None
    morning.smtp_down = False
    assert len(morning.run()) == 1


def test_an_alert_that_ends_before_its_mail_is_never_told(morning: Morning) -> None:
    morning.settings(platform_alert_email=None)
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    morning.run()
    morning.disk = Usage(100 * GB, 40 * GB, 60 * GB)
    morning.settings(platform_alert_email=TEAM, smtp_host="smtp.test")
    assert morning.run(1) == []


# ------------------------------------------------------------ les tâches de nuit


def test_a_task_that_did_not_run_is_told(morning: Morning) -> None:
    _stop(morning.owner, REBUILD_STOCK, hours_ago=30)
    [message] = morning.run()
    assert f"« {REBUILD_STOCK} » : pas exécutée depuis le" in message["body"]
    _stop(morning.owner, REBUILD_STOCK, hours_ago=-24)
    [end] = morning.run(1)
    assert "Revenu à la normale" in end["body"]


def test_a_crash_is_left_to_sentry(morning: Morning) -> None:
    _stop(morning.owner, REBUILD_STOCK, hours_ago=5, status="failed")
    assert morning.run() == []


def test_without_sentry_a_crash_is_told_too(morning: Morning) -> None:
    morning.settings(platform_alert_email=TEAM, smtp_host="smtp.test", sentry_dsn=None)
    _stop(morning.owner, REBUILD_STOCK, hours_ago=5, status="failed")
    [message] = morning.run()
    assert f"« {REBUILD_STOCK} » : en échec." in message["body"]


def test_a_stopped_task_that_now_crashes_is_not_back_to_normal(morning: Morning) -> None:
    _stop(morning.owner, REBUILD_STOCK, hours_ago=30)
    assert len(morning.run()) == 1
    _stop(morning.owner, REBUILD_STOCK, hours_ago=-20, status="failed")
    assert morning.run(1) == []


def test_a_task_still_waiting_for_its_first_night_is_not_an_alert(morning: Morning) -> None:
    from tests.integration.ops_harness import as_ops

    as_ops(morning.owner, "DELETE FROM job_runs WHERE job = :job", {"job": CHECK_REVENUE})
    assert morning.run() == []
    assert morning.run(7) == []
    [message] = morning.run(10)
    assert f"« {CHECK_REVENUE} » : jamais exécutée" in message["body"]


def test_the_daily_reading_never_judges_itself(morning: Morning) -> None:
    from tests.integration.ops_harness import as_ops

    as_ops(morning.owner, "DELETE FROM job_runs WHERE job = :job", {"job": USAGE_DAILY})
    assert morning.run() == []


def test_on_site_nothing_is_read_or_kept(morning: Morning) -> None:
    morning.monkeypatch.setattr(tasks.platform_service, "is_on_site", lambda: True)
    assert tasks.usage_daily() is False
    assert morning.cloud.calls == []
    assert morning.rows("SELECT 1 FROM platform_usage_daily") == []


# ------------------------------------------------------------------ la page


@pytest.fixture
def client(platform_bound_to_test_database: None) -> Iterator[TestClient]:
    with TestClient(app, base_url=TEST_BASE_URL) as test_client:
        yield test_client


def _read(client: TestClient, role: str = "support") -> Any:
    headers = auth_headers(platform_login(client, create_platform_account(role)))
    response = client.get(USAGE, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_before_the_first_morning_the_page_is_empty(morning: Morning, client: TestClient) -> None:
    body = _read(client)
    assert (body["latest"], body["months"], body["alerts"]) == (None, [], [])
    assert body["email_missing"] is None


def test_the_page_shows_the_reading_the_alerts_and_no_shop(
    morning: Morning, client: TestClient, company_alpha: DemoCompany
) -> None:
    morning.disk = Usage(100 * GB, 90 * GB, 10 * GB)
    morning.run()
    body = _read(client, "administrator")
    assert body["latest"]["disk"] == {
        "total_bytes": 100 * GB,
        "free_bytes": 10 * GB,
        "percent": 90,
    }
    assert body["latest"]["cloudinary"]["percent"] == "10.00"
    [alert] = body["alerts"]
    assert alert["key"] == "disk" and alert["last_notified_at"] is not None
    assert (body["cloudinary_threshold"], body["disk_threshold"]) == (80, 85)
    raw = json.dumps(body)
    assert str(company_alpha.company_id) not in raw and company_alpha.slug not in raw


@pytest.mark.parametrize(
    ("settings", "missing"),
    [
        ({"platform_alert_email": " ", "smtp_host": "smtp.test"}, "address"),
        ({"platform_alert_email": TEAM, "smtp_host": ""}, "smtp"),
    ],
)
def test_the_page_says_when_no_mail_can_leave(
    morning: Morning, client: TestClient, settings: dict[str, str], missing: str
) -> None:
    morning.settings(**settings)
    assert _read(client)["email_missing"] == missing


def test_the_curve_keeps_the_first_reading_of_each_month(
    morning: Morning, client: TestClient
) -> None:
    with morning.owner.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO platform_usage_daily (day, measured_at, cloudinary_state, "
                "database_bytes, largest_tables) SELECT day, day, 'not_configured', size, '[]' "
                "FROM (VALUES (date '2026-10-09', 100), (date '2026-10-20', 150), "
                "(date '2026-11-01', 200), (date '2026-11-02', 210)) v (day, size)"
            )
        )
    assert _read(client)["months"] == [
        {"day": "2026-10-09", "database_bytes": 100},
        {"day": "2026-11-01", "database_bytes": 200},
    ]


# ------------------------------------------------------------------ la base


def test_the_database_refuses_two_open_alerts_for_one_cause(owner_engine: Engine) -> None:
    insert = text(
        "INSERT INTO platform_alerts (key, detail, opened_at) VALUES ('double', 'x', now())"
    )
    with pytest.raises(IntegrityError), owner_engine.begin() as connection:
        connection.execute(insert)
        connection.execute(insert)


def test_the_revision_goes_down_and_up(owner_engine: Engine, migrated_database: str) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migrated_database)
    exists = text(
        "SELECT to_regclass('platform_usage_daily') IS NOT NULL, "
        "to_regclass('platform_alerts') IS NOT NULL"
    )
    command.downgrade(config, "0068")
    try:
        with owner_engine.connect() as connection:
            assert tuple(connection.execute(exists).one()) == (False, False)
    finally:
        command.upgrade(config, "head")
    with owner_engine.connect() as connection:
        assert tuple(connection.execute(exists).one()) == (True, True)
