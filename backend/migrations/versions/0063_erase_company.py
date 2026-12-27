"""Effacement d'une boutique sur demande (ADR 0154).

* `coges_eraser` (NOLOGIN, NOBYPASSRLS, `deploy/sql/create_eraser_role.sql`, à lancer
  **avant** cette révision) possède `erase_company(uuid)`, `SECURITY DEFINER`, exécutable
  par `coges_cli` seul. La RLS s'applique à lui : la fonction pose le contexte de
  la boutique visée et ne voit qu'elle.
* `coges_cli` (même script) est le rôle de connexion des trois commandes de la procédure :
  lire une boutique, arrêter son abonnement, inscrire l'export, effacer. L'administration
  (`coges_app_platform`) peut suspendre et écrire au journal : elle franchirait seule les
  refus, elle n'a donc **pas** EXECUTE.
* La fonction refuse (`CG074`) une boutique qui n'est pas en pause, (`CG075`) sans export
  de moins de 30 jours fait pendant cette pause ; elle supprime toutes les lignes de toute
  table portant `company_id` sauf l'abonnement, vide la fiche de l'entreprise, et écrit la
  trace au journal de la plateforme, dans la même transaction.
* Les dix triggers qui protègent les journaux ou recalculent des totaux à la suppression
  ne se déclenchent plus **pour ce seul rôle** (`WHEN current_user <> 'coges_eraser'`) :
  aucun réglage de session ne les lève, et `coges_app` reste tenu par eux.
* `platform_audit_logs.action` accepte `export` et `erase`.

Sur site (ADR 0124), ces rôles n'existent pas et ne peuvent pas être créés par une mise à jour :
la fonction n'y est pas posée. Une boutique sur site s'efface en désinstallant.
Une migration qui ajoute une table à `company_id` y accorde `SELECT, DELETE` à
`coges_eraser`, **si le rôle existe** (`test_erase_company` le vérifie).
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0063"
down_revision: str | None = "0062"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ERASER_ROLE = "coges_eraser"
CLI_ROLE = "coges_cli"
FUNCTION = "erase_company(uuid)"

#: (trigger, moment et événements, table, fonction) : ceux que déclenche un DELETE.
TRIGGERS = (
    ("inv_no_delete", "BEFORE DELETE", "inventory_movements", "inv_immutable"),
    ("pa_rollup", "AFTER INSERT OR DELETE OR UPDATE", "payment_allocations", "debt_rollup"),
    (
        "pa_sale_rollup",
        "AFTER INSERT OR DELETE OR UPDATE",
        "payment_allocations",
        "allocation_sale_rollup",
    ),
    ("payments_sale_rollup", "AFTER INSERT OR DELETE OR UPDATE", "payments", "sale_paid_rollup"),
    ("sale_items_no_change", "BEFORE INSERT OR DELETE OR UPDATE", "sale_items", "sale_items_frozen"),
    (
        "sale_items_totals",
        "AFTER INSERT OR DELETE OR UPDATE",
        "sale_items",
        "sale_recompute_totals",
    ),
    ("sri_totals", "AFTER INSERT OR DELETE OR UPDATE", "sale_return_items", "return_recompute"),
    ("srr_rollup", "AFTER INSERT OR DELETE OR UPDATE", "sale_return_refunds", "refund_rollup"),
    (
        "stock_transfer_lines_frozen",
        "BEFORE DELETE OR UPDATE",
        "stock_transfer_lines",
        "stock_transfers_frozen",
    ),
    (
        "stock_transfers_frozen",
        "BEFORE DELETE OR UPDATE",
        "stock_transfers",
        "stock_transfers_frozen",
    ),
)

#: Tables à `company_id`, hors partitions ; l'abonnement reste (recettes de la plateforme).
_TENANT_TABLES = """
    SELECT c.relname::text
      FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
     WHERE c.relnamespace = 'public'::regnamespace
       AND c.relkind IN ('r', 'p') AND NOT c.relispartition
       AND a.attname = 'company_id' AND a.attnum > 0 AND NOT a.attisdropped
       AND c.relname <> 'subscriptions'
     ORDER BY 1
"""

_ERASE_COMPANY = f"""
CREATE FUNCTION erase_company(p_company_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $fn$
DECLARE
  access     text;
  billing    text;
  licensed   boolean;
  export     record;
  statement  text;
  deleted    jsonb;
  requests   uuid[];
  trace      record;
BEGIN
  IF p_company_id IS NULL THEN
    RETURN NULL;
  END IF;
  -- La RLS vaut aussi pour ce rôle : une seule boutique est visible, la sienne.
  PERFORM set_config('app.company_id', p_company_id::text, true);

  -- Entreprise puis abonnement : l'ordre des verrous de l'administration.
  SELECT c.status::text INTO access FROM public.companies c
   WHERE c.id = p_company_id AND c.deleted_at IS NULL FOR UPDATE;
  IF NOT FOUND THEN
    PERFORM set_config('app.company_id', '', true);
    RETURN NULL;
  END IF;
  SELECT s.status::text, s.is_license INTO billing, licensed FROM public.subscriptions s
   WHERE s.company_id = p_company_id FOR UPDATE;
  IF access <> 'suspended' OR coalesce(billing, 'suspended') <> 'suspended'
     OR coalesce(licensed, false) THEN
    RAISE EXCEPTION 'Cette boutique n''est pas en pause : son essai, son abonnement ou sa '
                    'licence est en cours.' USING ERRCODE = 'CG074';
  END IF;

  -- L'export vaut 30 jours, et tombe si l'accès a changé depuis (boutique rouverte).
  SELECT l.id, l.occurred_at, l.diff INTO export FROM public.platform_audit_logs l
   WHERE l.target_company_id = p_company_id AND l.action = 'export'
     AND l.occurred_at > now() - interval '30 days'
   ORDER BY l.id DESC LIMIT 1;
  IF NOT FOUND OR EXISTS (
       SELECT 1 FROM public.platform_audit_logs l
        WHERE l.target_company_id = p_company_id AND l.entity_table = 'companies'
          AND l.action = 'update' AND l.id > export.id) THEN
    RAISE EXCEPTION 'Aucun export de cette boutique depuis sa mise en pause (30 jours au '
                    'plus) : lancer export-company d''abord.' USING ERRCODE = 'CG075';
  END IF;

  -- Une seule instruction pour toutes les tables : les clés étrangères se vérifient à sa
  -- fin, quand tout est parti. Aucun ordre à tenir, même entre ventes et devis.
  SELECT 'WITH ' || string_agg(
           format('%I AS (DELETE FROM public.%I WHERE company_id = $1 RETURNING 1)',
                  'd_' || t.name, t.name), ', ')
         || ' SELECT jsonb_object_agg(x.name, x.n) FROM ('
         || string_agg(format('SELECT %L AS name, count(*) AS n FROM %I', t.name,
                              'd_' || t.name), ' UNION ALL ')
         || ') x WHERE x.n > 0'
    INTO statement
    FROM ({_TENANT_TABLES}) AS t(name);
  EXECUTE statement INTO deleted USING p_company_id;

  -- La demande d'inscription et ses jetons (hors RLS) : nom, téléphone, e-mail.
  SELECT coalesce(array_agg(r.id), '{{}}') INTO requests FROM public.signup_requests r
   WHERE r.activated_company_id = p_company_id;
  DELETE FROM public.signup_email_tokens WHERE request_id = ANY (requests);
  DELETE FROM public.signup_requests WHERE id = ANY (requests);

  -- Les recettes restent, sans leurs notes (texte libre).
  UPDATE public.subscription_payments p SET note = NULL
    FROM public.subscriptions s
   WHERE s.id = p.subscription_id AND s.company_id = p_company_id AND p.note IS NOT NULL;

  -- Le journal garde qui, quand et quoi ; ni nom, ni motif, ni adresse IP.
  UPDATE public.platform_audit_logs l
     SET ip_address = NULL,
         diff = jsonb_strip_nulls(jsonb_build_object(
           'before', jsonb_build_object('status', l.diff #> '{{before,status}}',
                                        'plan', l.diff #> '{{before,plan}}'),
           'after', jsonb_build_object('status', l.diff #> '{{after,status}}',
                                       'plan', l.diff #> '{{after,plan}}',
                                       'ended_at', l.diff #> '{{after,ended_at}}',
                                       'amount_fcfa', l.diff #> '{{after,amount_fcfa}}',
                                       'method', l.diff #> '{{after,method}}',
                                       'period_months', l.diff #> '{{after,period_months}}')))
   WHERE (l.target_company_id = p_company_id OR l.entity_id = ANY (requests))
     AND l.action <> 'export';

  UPDATE public.companies
     SET name = 'Boutique effacée',
         slug = 'effacee-' || left(replace(p_company_id::text, '-', ''), 24),
         settings = '{{}}', address = NULL, phone = NULL, wave_number = NULL, ninea = NULL,
         rc = NULL, receipt_footer = NULL, email = NULL, deleted_at = now()
   WHERE id = p_company_id;

  INSERT INTO public.platform_audit_logs
    (action, entity_table, entity_id, target_company_id, diff)
  VALUES ('erase', 'companies', p_company_id, p_company_id,
          jsonb_build_object('export', jsonb_build_object(
                               'log_id', export.id, 'at', export.occurred_at,
                               'sha256', export.diff #> '{{after,sha256}}'),
                             'deleted', coalesce(deleted, '{{}}')))
  RETURNING id, occurred_at INTO trace;

  PERFORM set_config('app.company_id', '', true);
  RETURN jsonb_build_object('log_id', trace.id, 'erased_at', trace.occurred_at,
                            'export_sha256', export.diff #> '{{after,sha256}}',
                            'deleted', coalesce(deleted, '{{}}'));
END
$fn$
"""

_ACTIONS = ("login", "update", "insert", "cancel")


def _role_exists(role: str) -> bool:
    found = op.get_bind().execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
    )
    return found.scalar() is not None


def _eraser_is_available() -> bool:
    """Vrai si les deux rôles existent. Absents : refus, sauf sur site, sans la commande."""
    missing = [role for role in (ERASER_ROLE, CLI_ROLE) if not _role_exists(role)]
    if not missing:
        return True
    # Production sans `neondb_owner` : un PostgreSQL qui n'est pas Neon, donc le sur-site.
    if os.environ.get("COGES_ENV") == "production" and not _role_exists("neondb_owner"):
        return False
    raise RuntimeError(
        f"rôle(s) absent(s) : {', '.join(missing)} ; lancer deploy/sql/create_eraser_role.sql sur ce "
        "cluster (en neondb_owner) avant la révision 0063"
    )


def _recreate_triggers(when: str) -> None:
    for name, events, table, function in TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
        op.execute(
            f"CREATE TRIGGER {name} {events} ON {table} FOR EACH ROW {when}"
            f"EXECUTE FUNCTION {function}()"
        )


def _allow_actions(actions: Sequence[str], *, valid: bool = True) -> None:
    allowed = ", ".join(f"'{action}'" for action in actions)
    op.execute("ALTER TABLE platform_audit_logs DROP CONSTRAINT platform_audit_logs_action_check")
    op.execute(
        "ALTER TABLE platform_audit_logs ADD CONSTRAINT platform_audit_logs_action_check "
        f"CHECK (action IN ({allowed})){'' if valid else ' NOT VALID'}"
    )


def _guard_status(*roles: str) -> None:
    """`companies.status` ne change que sous ces rôles (révision 0026)."""
    allowed = ", ".join(f"'{role}'" for role in roles)
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION companies_status_guard() RETURNS trigger
        LANGUAGE plpgsql AS $fn$
        BEGIN
          IF NEW.status IS DISTINCT FROM OLD.status
             AND current_user NOT IN ({allowed}) THEN
            RAISE EXCEPTION 'le statut d''une entreprise ne change que par l''administration'
              USING ERRCODE = 'CG006';
          END IF;
          RETURN NEW;
        END
        $fn$
        """
    )


def _open_the_commands() -> None:
    """Ce que les trois commandes font sous `coges_cli`, colonne par colonne."""
    op.execute(f"GRANT SELECT (id, name, slug, status, deleted_at) ON companies TO {CLI_ROLE}")
    op.execute(f"GRANT UPDATE (status) ON companies TO {CLI_ROLE}")
    op.execute(f"GRANT SELECT ON subscriptions TO {CLI_ROLE}")
    op.execute(f"GRANT UPDATE (status, updated_at) ON subscriptions TO {CLI_ROLE}")
    # Écrire au journal, pas le relire : seules les colonnes que rend l'INSERT.
    op.execute(f"GRANT INSERT, SELECT (id, occurred_at) ON platform_audit_logs TO {CLI_ROLE}")
    for table in ("companies", "subscriptions"):
        op.execute(f"CREATE POLICY {table}_cli_read ON {table} FOR SELECT TO {CLI_ROLE} USING (true)")
        op.execute(
            f"CREATE POLICY {table}_cli_pause ON {table} FOR UPDATE TO {CLI_ROLE} "
            "USING (true) WITH CHECK (true)"
        )
    _guard_status("coges_app_platform", "coges_owner", CLI_ROLE)


def upgrade() -> None:
    # Avant toute modification : sans le rôle attendu, rien n'est touché.
    available = _eraser_is_available()
    _allow_actions((*_ACTIONS, "export", "erase"))
    _recreate_triggers(f"WHEN (current_user <> '{ERASER_ROLE}') ")
    if not available:
        return

    # Avant tout autre droit. PUBLIC n'a pas USAGE sur `public`, et le script des rôles se
    # lance dans `neondb` : ses droits de schéma ne vaudraient pas dans cette base-ci.
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ERASER_ROLE}, {CLI_ROLE}")
    for (table,) in op.get_bind().execute(text(_TENANT_TABLES)).all():
        op.execute(f"GRANT SELECT, DELETE ON {table} TO {ERASER_ROLE}")
    op.execute(f"GRANT SELECT, DELETE ON signup_requests, signup_email_tokens TO {ERASER_ROLE}")
    op.execute(f"GRANT SELECT ON companies, subscriptions TO {ERASER_ROLE}")
    # `updated_at` : posé par trigger ; `FOR UPDATE` exige UPDATE sur une colonne au moins.
    op.execute(
        "GRANT UPDATE (name, slug, settings, address, phone, wave_number, ninea, rc, "
        f"receipt_footer, email, deleted_at) ON companies TO {ERASER_ROLE}"
    )
    op.execute(f"GRANT UPDATE (updated_at) ON subscriptions TO {ERASER_ROLE}")
    op.execute(f"GRANT SELECT, UPDATE (note) ON subscription_payments TO {ERASER_ROLE}")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE (diff, ip_address) ON platform_audit_logs TO {ERASER_ROLE}"
    )
    _open_the_commands()
    op.execute(_ERASE_COMPANY)
    # REVOKE et GRANT avant le transfert de propriété, comme en 0039.
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {CLI_ROLE}")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {ERASER_ROLE}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {ERASER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {ERASER_ROLE}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    if _role_exists(ERASER_ROLE):
        for (table,) in op.get_bind().execute(text(_TENANT_TABLES)).all():
            op.execute(f"REVOKE ALL ON {table} FROM {ERASER_ROLE}")
        op.execute(
            "REVOKE ALL ON companies, subscriptions, subscription_payments, "
            f"platform_audit_logs, signup_requests, signup_email_tokens FROM {ERASER_ROLE}"
        )
    if _role_exists(CLI_ROLE):
        for table in ("companies", "subscriptions"):
            op.execute(f"DROP POLICY IF EXISTS {table}_cli_read ON {table}")
            op.execute(f"DROP POLICY IF EXISTS {table}_cli_pause ON {table}")
        op.execute(f"REVOKE ALL ON companies, subscriptions, platform_audit_logs FROM {CLI_ROLE}")
    for role in (ERASER_ROLE, CLI_ROLE):
        if _role_exists(role):
            op.execute(f"REVOKE USAGE ON SCHEMA public FROM {role}")
    _guard_status("coges_app_platform", "coges_owner")
    _recreate_triggers("")
    # Les traces d'export et d'effacement déjà écrites restent : contrainte pour la suite.
    _allow_actions(_ACTIONS, valid=False)
