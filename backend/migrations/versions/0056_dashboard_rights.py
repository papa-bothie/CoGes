"""Accueil réglable par rôle (prompt 48, bloc T, ADR 0146).

Révision de **données** seulement, ajout seul et rétrocompatible (ADR 0083) :

- trois droits entrent au catalogue `permissions` : `dashboard:cash` (la caisse du jour),
  `dashboard:receivables` (le total des dettes clients et la dette de « À surveiller »),
  `dashboard:trend` (le graphique de la semaine). Ils n'ouvrent aucun écran ;
- chaque rôle existant garde **exactement** ce que son accueil montre aujourd'hui :
  · `dashboard:trend` à tout rôle qui a `dashboard:read` (le graphique n'avait pas de droit) ;
  · `dashboard:cash` à tout rôle qui a `analytics:read` (la caisse suivait ce droit) ;
  · `dashboard:receivables` à tout rôle qui a `debts:read` (les dettes suivaient ce droit) ;
  · le gérant système reçoit les trois (il a tout le catalogue) ;
- une ligne d'**audit critique** par rôle touché (`roles`, `update`, auteur NULL,
  `diff.source = "0056"`, `diff.added`).

L'ancienne API ignore ces droits : elle sert l'accueil comme avant.

Les tables d'entreprise sont sous RLS FORCE : la révision parcourt les entreprises en posant
`app.company_id` pour chacune (`set_config(…, true)`), comme les révisions 0031 et 0049.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Droit nouveau → droit qui, aujourd'hui, montre la même chose sur l'accueil.
GRANTS: tuple[tuple[str, str], ...] = (
    ("dashboard:trend", "dashboard:read"),
    ("dashboard:cash", "analytics:read"),
    ("dashboard:receivables", "debts:read"),
)
CODES = tuple(code for code, _ in GRANTS)

#: Verbes de `permissions.action` avant cette révision (0046 a ajouté `convert`). Les trois
#: droits de l'accueil portent un verbe à eux : ce sont des chiffres, pas des lectures d'écran.
ACTIONS_BEFORE = (
    "read",
    "create",
    "update",
    "delete",
    "confirm",
    "cancel",
    "export",
    "write_off",
    "convert",
)
ACTIONS_AFTER = (*ACTIONS_BEFORE, "cash", "receivables", "trend")


def _action_check(actions: Sequence[str]) -> None:
    values = ",".join(f"'{action}'" for action in actions)
    op.execute("ALTER TABLE permissions DROP CONSTRAINT IF EXISTS permissions_action_check")
    op.execute(
        f"ALTER TABLE permissions ADD CONSTRAINT permissions_action_check "
        f"CHECK (action IN ({values}))"
    )

_FOR_EACH_COMPANY = """
DO $$
DECLARE
   v_company uuid;
   v_companies uuid[];
   v_role record;
   v_added text[];
BEGIN
   ALTER TABLE companies NO FORCE ROW LEVEL SECURITY;
   SELECT coalesce(array_agg(id), '{{}}') INTO v_companies FROM companies;
   ALTER TABLE companies FORCE ROW LEVEL SECURITY;
   FOREACH v_company IN ARRAY v_companies LOOP
      PERFORM set_config('app.company_id', v_company::text, true);
      {body}
   END LOOP;
END $$
"""

_GRANT_ONE = """
         IF ((v_role.is_system AND v_role.name = 'gerant') OR EXISTS (
               SELECT 1 FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id
                WHERE rp.company_id = v_company AND rp.role_id = v_role.id
                  AND p.code = '{source}'))
            AND NOT EXISTS (
               SELECT 1 FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id
                WHERE rp.company_id = v_company AND rp.role_id = v_role.id
                  AND p.code = '{code}')
         THEN
            INSERT INTO role_permissions (company_id, role_id, permission_id)
            SELECT v_company, v_role.id, p.id FROM permissions p WHERE p.code = '{code}';
            v_added := v_added || '{code}'::text;
         END IF;
"""

_UPGRADE_BODY = (
    """
      FOR v_role IN
         SELECT r.id, r.name, r.is_system FROM roles r WHERE r.company_id = v_company
      LOOP
         v_added := ARRAY[]::text[];
"""
    + "".join(_GRANT_ONE.format(code=code, source=source) for code, source in GRANTS)
    + """
         IF cardinality(v_added) > 0 THEN
            INSERT INTO audit_logs
               (company_id, actor_user_id, action, entity_table, entity_id, diff)
            VALUES (v_company, NULL, 'update', 'roles', v_role.id,
                    jsonb_build_object(
                       'source', '0056',
                       'reason', 'ADR 0146 : ce que l''accueil montre, réglable par rôle',
                       'added', to_jsonb(v_added)));
         END IF;
      END LOOP;
"""
)

_IN_CODES = ", ".join(f"'{code}'" for code in CODES)

_DOWNGRADE_BODY = f"""
      DELETE FROM role_permissions rp
       USING permissions p
       WHERE rp.company_id = v_company AND p.id = rp.permission_id AND p.code IN ({_IN_CODES});
"""


def upgrade() -> None:
    _action_check(ACTIONS_AFTER)
    values = ", ".join(f"('{code}', 'dashboard', '{code.split(':')[1]}')" for code in CODES)
    op.execute(f"INSERT INTO permissions (code, resource, action) VALUES {values}")
    op.execute(_FOR_EACH_COMPANY.format(body=_UPGRADE_BODY))


def downgrade() -> None:
    # Le journal, append-only, garde les lignes « 0056 » : la trace des deux sens reste.
    op.execute(_FOR_EACH_COMPANY.format(body=_DOWNGRADE_BODY))
    op.execute(f"DELETE FROM permissions WHERE code IN ({_IN_CODES})")
    _action_check(ACTIONS_BEFORE)
