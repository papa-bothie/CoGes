-- Rôle de l'effacement d'une boutique (ADR 0154). À lancer UNE fois par cluster
-- (Neon préprod, PUIS prod), en `neondb_owner`, AVANT la migration 0063 :
--
--   psql "$NEONDB_OWNER_DSN" -f deploy/sql/create_eraser_role.sql
--
-- NOLOGIN, NOBYPASSRLS : personne ne s'y connecte. Il possède la seule fonction qui
-- efface une boutique, `erase_company(uuid)`, exécutable par `coges_app_platform` seul.
-- Ses droits sont posés par la migration 0063.
--
-- `coges_owner` en devient membre sans héritage : la migration lui transfère la propriété
-- de la fonction, rien de plus.
--
-- pg_dump ne sauvegarde pas les rôles : une restauration sur un projet neuf exige ce
-- script d'abord (docs/runbooks/sauvegarde.md).

\set ON_ERROR_STOP on

CREATE ROLE coges_eraser NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT coges_eraser TO coges_owner WITH INHERIT FALSE;
GRANT USAGE ON SCHEMA public TO coges_eraser;
