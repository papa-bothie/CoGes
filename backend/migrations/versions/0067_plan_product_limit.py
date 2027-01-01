"""Limite d'articles par offre (prompt 58, bloc L ; ADR 0162).

Ajouts seuls, rétrocompatibles (ADR 0083) : l'ancienne API lit `current_plan()` colonne par
colonne et ignore les nouvelles.

- **`plans.max_products`** (NULL = sans limite) : **NULL pour toutes les offres**. La limite
  de Pro (500) entre en vigueur avec les CGU 1.2, par une révision à part (bloc T).
- **`subscriptions.max_products_override`** : l'exception d'une boutique. Elle remplace la
  limite de l'offre ; une offre sans limite reste sans limite.
- **`products_plan_limit`** (`coges_billing`, sous la RLS de l'entreprise, comme
  `users_plan_limit`) refuse (`CG080`) l'article actif de trop, à la création et au retour
  d'un article inactif ou supprimé. Modifier un article déjà actif ne vérifie rien : une
  boutique au-dessus de sa limite garde tout.
- **`current_plan()`** rend aussi la limite et le nombre d'articles actifs.

Revision ID: 0067
Revises: 0066
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0067"
down_revision: str | None = "0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "coges_app"
BILLING_ROLE = "coges_billing"
COUNTED_COLUMNS = "id, company_id, is_active, deleted_at"

_LIMIT = """
        CREATE FUNCTION products_plan_limit() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public AS $fn$
        DECLARE
          v_max integer;
          v_plan text;
          v_active integer;
        BEGIN
          IF NOT (NEW.is_active AND NEW.deleted_at IS NULL) THEN
            RETURN NEW;
          END IF;
          IF TG_OP = 'UPDATE' AND OLD.is_active AND OLD.deleted_at IS NULL THEN
            RETURN NEW;
          END IF;
          SELECT COALESCE(s.max_products_override, p.max_products), p.name INTO v_max, v_plan
            FROM public.subscriptions s JOIN public.plans p ON p.id = s.plan_id
           WHERE s.company_id = NEW.company_id AND p.max_products IS NOT NULL
             FOR UPDATE OF s;
          IF NOT FOUND THEN
            RETURN NEW;
          END IF;
          SELECT count(*) INTO v_active
            FROM public.products a
           WHERE a.company_id = NEW.company_id AND a.is_active AND a.deleted_at IS NULL
             AND a.id <> NEW.id;
          IF v_active >= v_max THEN
            RAISE EXCEPTION 'limite d''articles de l''offre atteinte'
              USING ERRCODE = 'CG080',
                    DETAIL = json_build_object(
                      'plan', v_plan, 'max_products', v_max, 'active_products', v_active
                    )::text;
          END IF;
          RETURN NEW;
        END
        $fn$
"""

_CURRENT_PLAN = """
        CREATE FUNCTION current_plan()
        RETURNS TABLE (
          plan_code          text,
          plan_name          text,
          status             text,
          trial_ends_at      timestamptz,
          current_period_end timestamptz,
          is_license         boolean,
          max_users          integer,
          active_users       integer,
          max_products       integer,
          active_products    integer,
          features           jsonb,
          extra_features     jsonb
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public AS $fn$
          SELECT p.code, p.name, s.status::text, s.trial_ends_at, s.current_period_end,
                 s.is_license,
                 COALESCE(s.max_users_override::integer, p.max_users),
                 (SELECT count(*)::integer FROM public.users u
                   WHERE u.company_id = s.company_id AND u.is_active AND u.deleted_at IS NULL),
                 CASE WHEN p.max_products IS NULL THEN NULL
                      ELSE COALESCE(s.max_products_override, p.max_products) END,
                 (SELECT count(*)::integer FROM public.products a
                   WHERE a.company_id = s.company_id AND a.is_active AND a.deleted_at IS NULL),
                 (SELECT COALESCE(jsonb_agg(DISTINCT f.code ORDER BY f.code), '[]'::jsonb)
                    FROM jsonb_array_elements_text(p.features || s.extra_features) AS f(code)),
                 s.extra_features
            FROM public.subscriptions s JOIN public.plans p ON p.id = s.plan_id
           WHERE s.company_id = NULLIF(current_setting('app.company_id', true), '')::uuid
        $fn$
"""

#: Celle de la révision 0043.
_CURRENT_PLAN_BEFORE = """
        CREATE FUNCTION current_plan()
        RETURNS TABLE (
          plan_code          text,
          plan_name          text,
          status             text,
          trial_ends_at      timestamptz,
          current_period_end timestamptz,
          is_license         boolean,
          max_users          integer,
          active_users       integer,
          features           jsonb,
          extra_features     jsonb
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public AS $fn$
          SELECT p.code, p.name, s.status::text, s.trial_ends_at, s.current_period_end,
                 s.is_license,
                 COALESCE(s.max_users_override::integer, p.max_users),
                 (SELECT count(*)::integer FROM public.users u
                   WHERE u.company_id = s.company_id AND u.is_active AND u.deleted_at IS NULL),
                 (SELECT COALESCE(jsonb_agg(DISTINCT f.code ORDER BY f.code), '[]'::jsonb)
                    FROM jsonb_array_elements_text(p.features || s.extra_features) AS f(code)),
                 s.extra_features
            FROM public.subscriptions s JOIN public.plans p ON p.id = s.plan_id
           WHERE s.company_id = NULLIF(current_setting('app.company_id', true), '')::uuid
        $fn$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE plans ADD COLUMN max_products integer CHECK (max_products > 0)")
    op.execute(
        "ALTER TABLE subscriptions "
        "ADD COLUMN max_products_override integer CHECK (max_products_override > 0)"
    )
    op.execute(f"GRANT SELECT ({COUNTED_COLUMNS}) ON products TO {BILLING_ROLE}")
    op.execute(_LIMIT)
    op.execute(
        """
        CREATE TRIGGER products_plan_limit
          BEFORE INSERT OR UPDATE OF is_active, deleted_at ON products
          FOR EACH ROW EXECUTE FUNCTION products_plan_limit()
        """
    )
    op.execute("REVOKE ALL ON FUNCTION products_plan_limit() FROM PUBLIC")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {BILLING_ROLE}")
    op.execute(f"ALTER FUNCTION products_plan_limit() OWNER TO {BILLING_ROLE}")
    _replace_current_plan(_CURRENT_PLAN)
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {BILLING_ROLE}")


def downgrade() -> None:
    op.execute("DROP TRIGGER products_plan_limit ON products")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {BILLING_ROLE}")
    _replace_current_plan(_CURRENT_PLAN_BEFORE, also="DROP FUNCTION products_plan_limit()")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {BILLING_ROLE}")
    op.execute(f"REVOKE SELECT ({COUNTED_COLUMNS}) ON products FROM {BILLING_ROLE}")
    op.execute("ALTER TABLE subscriptions DROP COLUMN max_products_override")
    op.execute("ALTER TABLE plans DROP COLUMN max_products")


def _replace_current_plan(definition: str, *, also: str | None = None) -> None:
    """Le type rendu change : la fonction est recréée, au nom de son propriétaire."""
    op.execute(f"SET LOCAL ROLE {BILLING_ROLE}")
    op.execute("DROP FUNCTION current_plan()")
    op.execute(definition)
    op.execute("REVOKE ALL ON FUNCTION current_plan() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION current_plan() TO {APP_ROLE}")
    if also is not None:
        op.execute(also)
    op.execute("RESET ROLE")
