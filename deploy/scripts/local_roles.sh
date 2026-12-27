#!/usr/bin/env bash
# Rôles PostgreSQL ajoutés depuis la création du volume local (appelé par `make up`).
#
# deploy/postgres/init/01-roles.sql ne tourne qu'à la création du volume : une base locale
# plus ancienne n'a pas les rôles arrivés depuis, et `make migrate` s'arrêterait. Ce script
# rejoue celui de l'effacement (ADR 0154), relançable, sur chaque base locale, puis pose le
# mot de passe local de coges_cli. Conteneur local seulement, jamais Neon.
set -euo pipefail
cd "$(dirname "$0")/../.."

in_postgres() { docker compose exec -T postgres psql -X -q -U postgres -v ON_ERROR_STOP=1 "$@"; }

for db in coges coges_test coges_e2e; do
  # coges_e2e se recrée à la demande (make e2e-reset) : elle peut manquer.
  [[ "$(in_postgres -At -c "SELECT 1 FROM pg_database WHERE datname = '$db'")" == 1 ]] || continue
  PGOPTIONS='' in_postgres -d "$db" <deploy/sql/create_eraser_role.sql 2>&1 |
    { grep -v 'already been granted membership' || true; }
done
# Le mot de passe est lu dans l'environnement du conteneur : jamais en argument.
in_postgres <<'SQL'
\set cli_password `echo "${COGES_CLI_PASSWORD:-change-me-cli}"`
ALTER ROLE coges_cli PASSWORD :'cli_password';
SQL
