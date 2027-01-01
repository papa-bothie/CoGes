"""Chiffres d'usage par boutique pour l'administration (prompt 58, bloc B ; ADR 0163).

Ajouts seuls (ADR 0083). `company_usage(uuid[])` rend, pour chaque boutique demandée, le
nombre d'articles actifs, le nombre de photos et la date de la dernière vente **confirmée** :
ni nombre de ventes, ni montant, ni ligne.

Elle appartient à `coges_billing` (NOLOGIN, sans BYPASSRLS) et passe d'une boutique à l'autre
en posant `app.company_id` : la RLS reste la barrière. Elle rend à l'appelant son propre
contexte à la sortie (une erreur annule de toute façon sa transaction). Seul `coges_app_platform` peut l'appeler ; il ne
lit toujours aucune table commerciale.

Revision ID: 0068
Revises: 0067
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0068"
down_revision: str | None = "0067"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BILLING_ROLE = "coges_billing"
PLATFORM_ROLE = "coges_app_platform"
GRANTS = (("products", "photo_public_id"), ("sales", "company_id, status, sold_at"))

_USAGE = """
CREATE FUNCTION company_usage(p_companies uuid[])
RETURNS TABLE (
  company_id      uuid,
  active_products integer,
  photo_count     integer,
  last_sale_at    timestamptz
)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $fn$
DECLARE
  v_before text := COALESCE(current_setting('app.company_id', true), '');
  v_company uuid;
BEGIN
  FOREACH v_company IN ARRAY p_companies LOOP
    PERFORM set_config('app.company_id', v_company::text, true);
    company_id := v_company;
    SELECT count(*) FILTER (WHERE a.is_active), count(a.photo_public_id)
      INTO active_products, photo_count
      FROM public.products a
     WHERE a.company_id = v_company AND a.deleted_at IS NULL;
    SELECT max(s.sold_at) INTO last_sale_at
      FROM public.sales s
     WHERE s.company_id = v_company AND s.status = 'confirmed';
    RETURN NEXT;
  END LOOP;
  PERFORM set_config('app.company_id', v_before, true);
END
$fn$
"""


def upgrade() -> None:
    for table, columns in GRANTS:
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO {BILLING_ROLE}")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {BILLING_ROLE}")
    op.execute(f"SET LOCAL ROLE {BILLING_ROLE}")
    op.execute(_USAGE)
    op.execute("REVOKE ALL ON FUNCTION company_usage(uuid[]) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION company_usage(uuid[]) TO {PLATFORM_ROLE}")
    op.execute("RESET ROLE")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {BILLING_ROLE}")


def downgrade() -> None:
    op.execute(f"SET LOCAL ROLE {BILLING_ROLE}")
    op.execute("DROP FUNCTION company_usage(uuid[])")
    op.execute("RESET ROLE")
    for table, columns in GRANTS:
        op.execute(f"REVOKE SELECT ({columns}) ON {table} FROM {BILLING_ROLE}")
