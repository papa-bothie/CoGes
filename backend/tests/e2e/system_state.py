"""État du système pour les parcours de l'administration (ADR 0090).

    deploy/scripts/e2e.sh system healthy            # tout va bien
    deploy/scripts/e2e.sh system missing-heartbeat  # le worker ne bat plus
    deploy/scripts/e2e.sh system usage              # trois mois de consommation, une alerte
    deploy/scripts/e2e.sh system build-exports      # produit les exports en attente
    deploy/scripts/e2e.sh system legal-stale <e-mail> [version]  # ancienne acceptation
    deploy/scripts/e2e.sh system signup-link <e-mail>   # le lien qu'aurait envoyé le worker
    deploy/scripts/e2e.sh system renewal <code> <jour>  # fin d'essai à J-<jour>, puis la nuit
    deploy/scripts/e2e.sh system plan <code> <offre>    # change l'offre (dépôt-réserve, ADR 0148)
    deploy/scripts/e2e.sh system reserve-off <code>     # réserve vidée au magasin puis fermée

L'API des parcours tourne sans worker, sans beat ni relais : laissée telle quelle, elle
est toujours en panne. `healthy` écrit ce que ces processus écriraient (battements, tic
de beat, une exécution réussie par tâche, plus un échec ancien pour l'historique) et
marque publiés les événements que le relais aurait publiés. `missing-heartbeat` retire
le battement du worker. Jamais ailleurs que sur `coges_e2e` et un Redis local :
`e2e.sh` l'a vérifié avant de lancer ce module, et on le revérifie ici.
"""

from __future__ import annotations

import json
import sys

from sqlalchemy import create_engine, text

from app.core import heartbeat
from app.core.config import get_settings
from app.workers.beat import JOB_FRESHNESS, REBUILD_STOCK

HOST = "parcours-e2e"
E2E_DB = "/coges_e2e"


def _engine_url() -> str:
    url = get_settings().database_url_owner or ""
    local = "@localhost" in url or "@127.0.0.1" in url
    if not (url.endswith(E2E_DB) and local):
        sys.exit("system_state : seulement sur coges_e2e, en local")
    return url


def healthy() -> None:
    from app.workers.tasks.reconcile import ensure_audit_partitions

    url = _engine_url()
    # Les mois d'avance du journal d'audit : sans la tâche de nuit, ceux de la migration ne
    # suffisent plus dès que le mois change.
    ensure_audit_partitions()
    client = heartbeat.redis_client()
    for component in heartbeat.COMPONENTS:
        heartbeat.beat(client, component, HOST)
    heartbeat.record_beat_tick(client)
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL ROLE coges_ops"))
            connection.execute(text("DELETE FROM job_runs"))
            # Un échec il y a trois heures, rattrapé depuis : l'historique en montre un.
            connection.execute(
                text(
                    "INSERT INTO job_runs (job, status, started_at, finished_at, error) "
                    "VALUES (:job, 'failed', now() - interval '3 hours', "
                    "now() - interval '3 hours', 'OperationalError (08006)')"
                ),
                {"job": REBUILD_STOCK},
            )
            for job in JOB_FRESHNESS:
                connection.execute(
                    text(
                        "INSERT INTO job_runs (job, status, started_at, finished_at) "
                        "VALUES (:job, 'ok', now() - interval '1 hour', now() - interval '1 hour')"
                    ),
                    {"job": job},
                )
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL ROLE coges_bus"))
            connection.execute(
                text("UPDATE business_events SET published_at = now() WHERE published_at IS NULL")
            )
    finally:
        engine.dispose()


def missing_heartbeat() -> None:
    _engine_url()
    heartbeat.redis_client().delete(heartbeat.heartbeat_key("worker", HOST))


def usage() -> None:
    """Trois mois de consommation relevée et une alerte en cours (ADR 0164)."""
    engine = create_engine(_engine_url())
    tables = [
        {"name": name, "size_bytes": size * 1024**2}
        for name, size in (("audit_logs", 210), ("inventory_movements", 120), ("sale_items", 64))
    ]
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM platform_alerts"))
            connection.execute(text("DELETE FROM platform_usage_daily"))
            connection.execute(
                text(
                    "INSERT INTO platform_usage_daily (day, measured_at, cloudinary_state, "
                    "cloudinary_percent, cloudinary_basis, cloudinary_used, cloudinary_limit, "
                    "cloudinary_as_of, database_bytes, largest_tables, disk_total_bytes, "
                    "disk_free_bytes, disk_percent) "
                    "SELECT day, day + time '07:00', 'ok', 82.4, 'transformations', 20600, "
                    "25000, day - 1, size * 1048576, CAST(:tables AS jsonb), "
                    "40 * 1073741824::bigint, 24 * 1073741824::bigint, 40 "
                    "FROM (VALUES (date_trunc('month', now())::date - interval '2 months', 300), "
                    "(date_trunc('month', now())::date - interval '1 month', 380), "
                    "(date_trunc('month', now())::date, 470)) v (moment, size), "
                    "LATERAL (SELECT v.moment::date AS day) d"
                ),
                {"tables": json.dumps(tables)},
            )
            connection.execute(
                text(
                    "INSERT INTO platform_alerts (key, detail, opened_at, last_notified_at) "
                    "VALUES ('cloudinary', 'Photos (Cloudinary) : 82 % de la limite "
                    "(transformations d''images).', now(), now())"
                )
            )
    finally:
        engine.dispose()


def build_exports() -> None:
    """Produit les exports en attente, comme le worker (ADR 0114) : les parcours tournent
    sans worker, et l'export PDF des ventes doit arriver dans Réglages → Fichiers."""
    from app.core.tenancy import TenantContext, tenant_transaction
    from app.modules.importexport import service as importexport_service
    from app.workers.tasks import exports as export_tasks
    from app.workers.tenants import each_company

    _engine_url()
    for company_id in each_company():
        ctx = TenantContext.bootstrap(company_id)
        with tenant_transaction(ctx) as session:
            pending = importexport_service.pending_export_ids(session, ctx)
            requested_by = importexport_service.requesters(session, ctx, pending)
        for export_id in pending:
            export_tasks.build_sales(
                company_id=str(company_id),
                user_id=str(requested_by[export_id]),
                export_id=str(export_id),
            )


def legal_stale(email: str, version: str = "2000-01-01") -> None:
    """Le compte `email` n'a accepté qu'une **ancienne** version des textes légaux (ADR
    0117) : ce que voit un gérant le jour où une version est à accepter de nouveau. La
    constante ne se change pas sous une API qui tourne ; la version acceptée, si."""
    engine = create_engine(_engine_url())
    try:
        with engine.begin() as connection:
            # Le propriétaire est soumis à la RLS FORCE : levée le temps de cette ligne.
            connection.execute(text("ALTER TABLE users NO FORCE ROW LEVEL SECURITY"))
            updated = connection.execute(
                text(
                    "UPDATE users SET legal_accepted_version = :version, "
                    "legal_accepted_at = now() WHERE email = :email AND deleted_at IS NULL"
                ),
                {"email": email, "version": version},
            ).rowcount
            connection.execute(text("ALTER TABLE users FORCE ROW LEVEL SECURITY"))
    finally:
        engine.dispose()
    if updated != 1:
        sys.exit(f"system_state : aucun compte unique pour {email}")


def signup_link(email: str) -> None:
    """Tire le jeton d'une demande en attente comme le worker (ADR 0118) et imprime le
    lien : les parcours tournent sans worker ni SMTP."""
    from uuid import UUID

    from app.core.tenancy import TenantContext, tenant_transaction
    from app.modules.signup import repository, service

    _engine_url()
    with tenant_transaction(TenantContext.bootstrap(UUID(int=0))) as session:
        request_id = repository.resend_target(session, email)
    if request_id is None:
        sys.exit(f"system_state : aucune demande en attente pour {email}")
    issued = service.issue_verification(request_id)
    if issued is None:
        sys.exit(f"system_state : aucun lien possible pour {email}")
    print(service.verification_link(issued[0]))


def renewal(slug: str, day: int) -> None:
    """Relances (ADR 0133) : l'essai de la boutique `slug` s'est terminé il y a `day` jours
    (-1 : il finit demain), les relances repartent de zéro, puis la tâche de nuit tourne
    pour de vrai. À partir de J+3, le dernier rappel est posé la veille : la nuit met la
    boutique en pause. Les autres boutiques des parcours finissent dans 30 jours : la nuit
    ne leur fait rien."""
    from app.modules.platform import service as platform_service

    engine = create_engine(_engine_url())
    tables = ("subscriptions", "companies")
    try:
        with engine.begin() as connection:
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            ends = "date_trunc('day', now()) + interval '12 hours' - make_interval(days => :day)"
            paused = day >= 3
            updated = connection.execute(
                text(
                    f"""
                    UPDATE subscriptions s
                       SET status = CAST(:status AS subscription_status),
                           trial_ends_at = {ends}, current_period_end = NULL,
                           is_license = false,
                           reminder_stage = CASE WHEN :paused THEN 'last' END,
                           reminder_for_end = CASE WHEN :paused THEN {ends} END,
                           reminder_at = CASE WHEN :paused THEN now() - interval '1 day' END
                      FROM companies c
                     WHERE c.id = s.company_id AND c.slug = :slug AND c.deleted_at IS NULL
                    """
                ),
                {
                    "slug": slug,
                    "day": day,
                    "paused": paused,
                    "status": "past_due" if paused else "trial",
                },
            ).rowcount
            connection.execute(
                text("UPDATE companies SET status = 'trial' WHERE slug = :slug"), {"slug": slug}
            )
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    finally:
        engine.dispose()
    if updated != 1:
        sys.exit(f"system_state : aucune boutique {slug}")
    for notice in platform_service.run_subscription_day():
        print(f"{notice.company_name} : {notice.stage}")


def plan(slug: str, code: str) -> None:
    """Dépôt-réserve (ADR 0148) : la boutique `slug` passe à l'offre `code` (`starter` =
    Pro, `business`), comme l'équipe le ferait ; une boutique repassée sur Pro garde sa
    Réserve et ne peut plus que la vider."""
    engine = create_engine(_engine_url())
    try:
        with engine.begin() as connection:
            for table in ("subscriptions", "companies"):
                connection.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            updated = connection.execute(
                text(
                    """
                    UPDATE subscriptions s
                       SET plan_id = (SELECT id FROM plans WHERE code = :code)
                      FROM companies c
                     WHERE c.id = s.company_id AND c.slug = :slug AND c.deleted_at IS NULL
                    """
                ),
                {"slug": slug, "code": code},
            ).rowcount
            for table in ("subscriptions", "companies"):
                connection.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    finally:
        engine.dispose()
    if updated != 1:
        sys.exit(f"system_state : aucune boutique {slug}")


def reserve_off(slug: str) -> None:
    """Dépôt-réserve (ADR 0148) : remet la boutique `slug` « sans réserve », pour que le
    parcours d'activation se rejoue sur une base déjà servie. Ce qui reste en Réserve
    revient au Magasin par un vrai transfert (le service, ses triggers, son audit), puis
    la Réserve vide est fermée : le trigger refuse toujours une Réserve garnie (`CG071`).
    Aucune ligne du journal n'est effacée. Sans Réserve active : rien à faire."""
    from uuid import UUID

    from app.core.tenancy import TenantContext, tenant_transaction
    from app.modules.inventory import service as inventory_service
    from app.modules.inventory.schemas import TransferCreate, TransferLineCreate

    engine = create_engine(_engine_url())
    tables = ("companies", "users", "user_roles", "roles")
    try:
        with engine.begin() as connection:
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            row = connection.execute(
                text(
                    """
                    SELECT c.id AS company_id, u.id AS user_id
                      FROM companies c
                      JOIN users u ON u.company_id = c.id AND u.deleted_at IS NULL
                      JOIN user_roles ur ON ur.user_id = u.id
                      JOIN roles r ON r.id = ur.role_id AND r.is_system AND r.name = 'gerant'
                     WHERE c.slug = :slug AND c.deleted_at IS NULL
                     ORDER BY u.created_at
                     LIMIT 1
                    """
                ),
                {"slug": slug},
            ).one_or_none()
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    finally:
        engine.dispose()
    if row is None:
        sys.exit(f"system_state : aucune boutique {slug}")
    ctx = TenantContext(user_id=UUID(str(row.user_id)), company_id=UUID(str(row.company_id)))
    with tenant_transaction(ctx) as session:
        places = {
            kind: place_id
            for kind, place_id in session.execute(
                text("SELECT kind, id FROM stock_locations WHERE is_active")
            ).all()
        }
        reserve = places.get("reserve")
        if reserve is None:
            return
        left = session.execute(
            text(
                "SELECT product_id, qty_on_hand FROM product_location_stock "
                "WHERE location_id = :reserve AND qty_on_hand > 0 ORDER BY product_id"
            ),
            {"reserve": reserve},
        ).all()
        if left:
            inventory_service.transfer_stock(
                session,
                ctx,
                TransferCreate(
                    from_location_id=reserve,
                    to_location_id=places["store"],
                    lines=[
                        TransferLineCreate(product_id=product_id, qty=qty)
                        for product_id, qty in left
                    ],
                    note="Parcours e2e : réserve remise à zéro",
                ),
            )
    with tenant_transaction(ctx) as session:
        session.execute(
            text("UPDATE stock_locations SET is_active = false WHERE id = :reserve"),
            {"reserve": reserve},
        )


if __name__ == "__main__":
    actions = {
        "usage": usage,
        "healthy": healthy,
        "missing-heartbeat": missing_heartbeat,
        "build-exports": build_exports,
    }
    if len(sys.argv) in (3, 4) and sys.argv[1] == "legal-stale":
        legal_stale(*sys.argv[2:])
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "signup-link":
        signup_link(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) == 4 and sys.argv[1] == "renewal":
        renewal(sys.argv[2], int(sys.argv[3]))
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "reserve-off":
        reserve_off(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) == 4 and sys.argv[1] == "plan":
        plan(sys.argv[2], sys.argv[3])
        sys.exit(0)
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit(f"usage : system_state {'|'.join(actions)}|legal-stale <e-mail>")
    actions[sys.argv[1]]()
