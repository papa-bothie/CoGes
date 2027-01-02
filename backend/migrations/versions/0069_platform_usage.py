"""Consommation relevée chaque jour et alertes de l'équipe (prompt 58, bloc C ; ADR 0164).

Ajouts seuls (ADR 0083). Deux tables de la plateforme, sans entreprise ni RLS :

* `platform_usage_daily` : une ligne par jour (Cloudinary, taille de la base et de ses plus
  grosses tables, disque du serveur) ;
* `platform_alerts` : une alerte ouverte au plus par clé, avec la date du dernier e-mail.

Seul `coges_app_platform` y lit et y écrit, sans rien supprimer.

Revision ID: 0069
Revises: 0068
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0069"
down_revision: str | None = "0068"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PLATFORM_ROLE = "coges_app_platform"
TABLES = ("platform_usage_daily", "platform_alerts")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE platform_usage_daily (
          day                 date PRIMARY KEY,
          measured_at         timestamptz NOT NULL,
          cloudinary_state    text NOT NULL,
          cloudinary_percent  numeric(9,2),
          cloudinary_basis    text,
          cloudinary_used     numeric(20,2),
          cloudinary_limit    numeric(20,2),
          cloudinary_as_of    date,
          database_bytes      bigint NOT NULL,
          largest_tables      jsonb NOT NULL,
          disk_total_bytes    bigint,
          disk_free_bytes     bigint,
          disk_percent        smallint,
          CONSTRAINT platform_usage_cloudinary CHECK (
            cloudinary_state IN ('ok', 'not_configured', 'unavailable')
            AND (cloudinary_state = 'ok') = (cloudinary_percent IS NOT NULL)
            AND (cloudinary_percent IS NULL) = (cloudinary_basis IS NULL)
          ),
          CONSTRAINT platform_usage_disk CHECK (
            num_nulls(disk_total_bytes, disk_free_bytes, disk_percent) IN (0, 3)
            AND (disk_percent IS NULL OR disk_percent BETWEEN 0 AND 100)
          ),
          CONSTRAINT platform_usage_database CHECK (
            database_bytes >= 0 AND jsonb_typeof(largest_tables) = 'array'
          )
        )
        """
    )
    op.execute(
        """
        CREATE TABLE platform_alerts (
          id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          key                     text NOT NULL,
          detail                  text NOT NULL,
          opened_at               timestamptz NOT NULL,
          last_notified_at        timestamptz,
          resolved_at             timestamptz,
          resolution_notified_at  timestamptz,
          CONSTRAINT platform_alerts_resolution CHECK (
            resolution_notified_at IS NULL OR resolved_at IS NOT NULL
          )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX platform_alerts_open ON platform_alerts (key) "
        "WHERE resolved_at IS NULL"
    )
    for table in TABLES:
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC, coges_app, coges_analytics")
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO {PLATFORM_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE platform_alerts")
    op.execute("DROP TABLE platform_usage_daily")
