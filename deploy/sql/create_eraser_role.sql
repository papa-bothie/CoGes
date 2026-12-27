-- Rôles de l'effacement d'une boutique (ADR 0154). À lancer sur Neon (préprod, PUIS prod),
-- en `neondb_owner`, AVANT la migration 0063. Relançable sans risque.
--
-- Dans le SQL Editor de Neon :
--   1. choisir la bonne branche et la base `neondb` : l'éditeur s'y connecte en
--      `neondb_owner`, qui peut créer des rôles. Un seul passage par branche : les rôles
--      valent pour toutes ses bases, et leurs droits dans celle de CoGes viennent de la
--      migration 0063 ;
--   2. NE PAS copier la ligne « \set ON_ERROR_STOP on » : c'est une commande de psql, que le
--      SQL Editor refuse. Copier tout ce qui la suit.
-- Avec psql, tout le fichier d'un coup :
--   psql "$NEONDB_OWNER_DSN" -f deploy/sql/create_eraser_role.sql
--
-- coges_eraser : NOLOGIN, NOBYPASSRLS. Il possède la seule fonction qui efface une
--   boutique, `erase_company(uuid)`. `coges_owner` en devient membre sans héritage : la
--   migration lui transfère la propriété de la fonction, rien de plus.
-- coges_cli : LOGIN, NOBYPASSRLS. Seul à pouvoir appeler cette fonction ; il ne sert qu'à
--   suspend-subscription, export-company et erase-company. Son adresse de connexion
--   (COGES_DATABASE_URL_CLI) ne va que dans le conteneur worker, jamais dans l'API.
--
-- Mot de passe de coges_cli : ce script en pose un au hasard, que personne ne voit (Neon
-- n'en réinitialise un que s'il en existe déjà un). Le vrai se tire ensuite dans la
-- Console Neon → Roles → coges_cli → Reset password : il ne passe ainsi jamais dans
-- l'historique du SQL Editor (docs/runbooks/effacement-boutique.md).
--
-- pg_dump ne sauvegarde pas les rôles : une restauration sur un projet neuf exige ce
-- script d'abord (docs/runbooks/sauvegarde.md).

\set ON_ERROR_STOP on

DO $roles$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coges_eraser') THEN
    CREATE ROLE coges_eraser NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coges_cli') THEN
    EXECUTE format(
      'CREATE ROLE coges_cli LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE '
      'NOREPLICATION PASSWORD %L',
      'Aa1!' || gen_random_uuid() || gen_random_uuid());
  END IF;
END
$roles$;
GRANT coges_eraser TO coges_owner WITH INHERIT FALSE;
