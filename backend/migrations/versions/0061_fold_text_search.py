"""Recherche sans accent ni majuscule : `fold_text()` et ses index (prompt 50, bloc S, ADR 0150).

« cafe » doit trouver « Café Touba ». La base n'a pas l'extension `unaccent` : une fonction
SQL maison, IMMUTABLE (donc indexable), ramène un texte à ses lettres sans accent et en
minuscules, œ et æ écrits en deux lettres. Trois index trigramme sur `fold_text(name)`
servent les recherches des articles, des clients et des fournisseurs, comme ceux du § 8.10 sur `name`.

Ajouts seuls : les index sur `name` restent, l'ancienne version de l'API s'en sert encore
pendant le déploiement.

Revision ID: 0061
Revises: 0060
"""

from __future__ import annotations

from alembic import op

revision: str = "0061"
down_revision: str | None = "0060"
branch_labels = None
depends_on = None

#: Lettres accentuées du français (et de ses voisines), une à une vers leur lettre nue.
_ACCENTED = "ÀÁÂÃÄÅàáâãäåÇçÈÉÊËèéêëÌÍÎÏìíîïÑñÒÓÔÕÖòóôõöÙÚÛÜùúûüÝýÿ"
_PLAIN = "AAAAAAaaaaaaCcEEEEeeeeIIIIiiiiNnOOOOOoooooUUUUuuuuYyy"
#: Ligatures, écrites en deux lettres : « coeur » trouve « Cœur » (`translate` ne rend
#: qu'une lettre pour une lettre, d'où les `replace`).
_LIGATURES = (("œ", "oe"), ("Œ", "OE"), ("æ", "ae"), ("Æ", "AE"))


def _fold_expression() -> str:
    expression = f"translate(value, '{_ACCENTED}', '{_PLAIN}')"
    for ligature, letters in _LIGATURES:
        expression = f"replace({expression}, '{ligature}', '{letters}')"
    return f"lower({expression})"

_TABLES = ("products", "customers", "suppliers")


def upgrade() -> None:
    assert len(_ACCENTED) == len(_PLAIN)
    op.execute(
        f"""
        CREATE FUNCTION fold_text(value text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
        RETURN {_fold_expression()}
        """
    )
    for table in _TABLES:
        op.execute(
            f"CREATE INDEX {table}_name_fold_trgm ON {table} "
            "USING gin (fold_text(name) gin_trgm_ops)"
        )


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP INDEX {table}_name_fold_trgm")
    op.execute("DROP FUNCTION fold_text(text)")
