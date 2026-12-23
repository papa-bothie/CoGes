"""Note d'une dépense et types de dépense gérés depuis le formulaire (prompt 51, bloc D, ADR 0151).

* `expenses.note` : 120 caractères au plus, facultative, jamais vide ni faite de blancs ;
  `label` garde le nom du type (décision du 22 décembre 2026).
* `expense_categories.icon` : la clé d'une icône choisie (catalogue fermé du schéma) ;
  absente, l'icône reste tirée du nom (ADR 0073).
* `expense_categories.hidden_at` : un type qui porte des dépenses se cache du formulaire,
  il reste dans les filtres et les récapitulatifs.
* `expense_categories.deleted_at` : un type sans dépense se retire (suppression logique,
  « Annuler » dans les 10 minutes, ADR 0150). Le nom ne doit plus être unique que parmi les
  types vivants : la contrainte `expense_categories_name_uq` devient un index unique partiel,
  plus large que l'ancienne règle, donc sans effet sur l'API encore en place pendant le
  déploiement (ADR 0083).

Revision ID: 0062
Revises: 0061
"""

from __future__ import annotations

from alembic import op

revision: str = "0062"
down_revision: str | None = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE expenses
          ADD COLUMN note text,
          ADD CONSTRAINT expenses_note_check
            CHECK (note IS NULL OR (char_length(note) <= 120 AND length(btrim(note)) > 0))
        """
    )
    op.execute(
        """
        ALTER TABLE expense_categories
          ADD COLUMN icon text,
          ADD COLUMN hidden_at timestamptz,
          ADD COLUMN deleted_at timestamptz,
          ADD CONSTRAINT expense_categories_icon_check
            CHECK (icon IS NULL OR icon ~ '^[a-z_]{1,32}$')
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX expense_categories_live_name_uq "
        "ON expense_categories (company_id, name) WHERE deleted_at IS NULL"
    )
    op.execute("ALTER TABLE expense_categories DROP CONSTRAINT expense_categories_name_uq")


def downgrade() -> None:
    # Un type retiré dont le nom a été repris empêcherait l'ancienne contrainte : il prend
    # un nom marqué, jamais effacé (aucun DELETE, ADR 0010). Toutes les entreprises : la
    # RLS forcée est levée le temps de la mise à jour, comme la révision 0059.
    op.execute("ALTER TABLE expense_categories NO FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        UPDATE expense_categories AS gone
           SET name = left(gone.name, 100) || ' (retiré ' || left(gone.id::text, 8) || ')'
         WHERE gone.deleted_at IS NOT NULL
           AND EXISTS (
             SELECT 1 FROM expense_categories AS live
              WHERE live.company_id = gone.company_id
                AND live.name = gone.name
                AND live.id <> gone.id
           )
        """
    )
    op.execute("ALTER TABLE expense_categories FORCE ROW LEVEL SECURITY")
    op.execute(
        "ALTER TABLE expense_categories "
        "ADD CONSTRAINT expense_categories_name_uq UNIQUE (company_id, name)"
    )
    op.execute("DROP INDEX expense_categories_live_name_uq")
    op.execute(
        """
        ALTER TABLE expense_categories
          DROP CONSTRAINT expense_categories_icon_check,
          DROP COLUMN deleted_at,
          DROP COLUMN hidden_at,
          DROP COLUMN icon
        """
    )
    op.execute("ALTER TABLE expenses DROP CONSTRAINT expenses_note_check, DROP COLUMN note")
