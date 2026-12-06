"""Prix d'achat et gain par article réservés au gérant (prompt 46, bloc G, ADR 0137).

Révision de **données** seulement, ajout seul et rétrocompatible (ADR 0083) :

- le droit `costs:read` entre au catalogue `permissions` ;
- le rôle système `gerant` de **chaque** entreprise le reçoit, avec une ligne d'**audit
  critique** (`roles`, `update`, auteur NULL, `diff.source = "0049"`). Les nouvelles
  entreprises le reçoivent par la matrice (le gérant a tout le catalogue) ;
- aucun autre rôle ne le reçoit, et le service le refuse à tout rôle sur mesure.

L'ancienne API ignore ce droit : elle continue de servir les coûts à tous, comme avant.

Les tables d'entreprise sont sous RLS FORCE : la révision parcourt les entreprises en posant
`app.company_id` pour chacune (`set_config(…, true)`), comme la révision 0031.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "costs:read"

_FOR_EACH_COMPANY = """
DO $$
DECLARE
   v_company uuid;
   v_companies uuid[];
   v_role record;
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

_UPGRADE_BODY = f"""
      FOR v_role IN
         SELECT r.id FROM roles r
          WHERE r.company_id = v_company AND r.is_system AND r.name = 'gerant'
      LOOP
         INSERT INTO role_permissions (company_id, role_id, permission_id)
         SELECT v_company, v_role.id, p.id FROM permissions p WHERE p.code = '{CODE}'
         ON CONFLICT DO NOTHING;
         INSERT INTO audit_logs (company_id, actor_user_id, action, entity_table, entity_id, diff)
         VALUES (v_company, NULL, 'update', 'roles', v_role.id,
                 jsonb_build_object(
                    'source', '0049',
                    'reason', 'ADR 0137 : prix d''achat et gain par article, gérant seul',
                    'added', jsonb_build_array('{CODE}')));
      END LOOP;
"""

_DOWNGRADE_BODY = f"""
      DELETE FROM role_permissions rp
       USING permissions p
       WHERE rp.company_id = v_company AND p.id = rp.permission_id AND p.code = '{CODE}';
"""


def upgrade() -> None:
    op.execute(f"INSERT INTO permissions (code, resource, action) VALUES ('{CODE}', 'costs', 'read')")
    op.execute(_FOR_EACH_COMPANY.format(body=_UPGRADE_BODY))


def downgrade() -> None:
    # Le journal, append-only, garde les lignes « 0049 » : la trace des deux sens reste.
    op.execute(_FOR_EACH_COMPANY.format(body=_DOWNGRADE_BODY))
    op.execute(f"DELETE FROM permissions WHERE code = '{CODE}'")
