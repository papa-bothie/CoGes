-- Sort les lignes de `audit_logs_default` vers la partition de leur mois (ADR 0159).
--
-- À lancer quand le bilan dit `audit_default_not_empty` : PostgreSQL refuse de créer la
-- partition d'un mois tant que la partition par défaut en contient une ligne. En
-- `coges_owner`, depuis le poste qui détient NEON_OWNER_DSN (jamais le VPS) :
--
--   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f deploy/sql/move_audit_default_rows.sql
--
-- Une seule transaction : tout est déplacé, ou rien. Les lignes gardent leur identifiant,
-- leur date et leur contenu ; un compte différent à l'arrivée annule tout. La RLS forcée
-- est levée pour le seul propriétaire, le temps de la transaction, sous un verrou qui
-- bloque l'audit (donc les ventes) quelques instants : hors des heures d'ouverture.
-- Si le verrou n'est pas obtenu en 5 s, rien n'est changé : relancer.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL TimeZone = 'UTC';
LOCK TABLE audit_logs IN ACCESS EXCLUSIVE MODE;
ALTER TABLE audit_logs NO FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_logs_default NO FORCE ROW LEVEL SECURITY;

DO $$
DECLARE
  v_month date;
  v_taken bigint;
  v_moved bigint;
BEGIN
  CREATE TEMP TABLE audit_moved ON COMMIT DROP AS SELECT * FROM public.audit_logs_default;
  GET DIAGNOSTICS v_taken = ROW_COUNT;
  -- TRUNCATE et non DELETE : le bilan lit la taille du fichier, qui revient ainsi à zéro.
  TRUNCATE public.audit_logs_default;

  FOR v_month IN
    SELECT DISTINCT date_trunc('month', occurred_at)::date FROM audit_moved ORDER BY 1
  LOOP
    PERFORM public.ensure_audit_partition(v_month);
  END LOOP;

  INSERT INTO public.audit_logs OVERRIDING SYSTEM VALUE SELECT * FROM audit_moved;
  GET DIAGNOSTICS v_moved = ROW_COUNT;

  IF v_moved <> v_taken OR EXISTS (SELECT 1 FROM public.audit_logs_default) THEN
    RAISE EXCEPTION 'déplacement incomplet : % lignes prises, % remises', v_taken, v_moved;
  END IF;
  RAISE NOTICE '% lignes déplacées', v_moved;
END $$;

ALTER TABLE audit_logs_default FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;
COMMIT;
