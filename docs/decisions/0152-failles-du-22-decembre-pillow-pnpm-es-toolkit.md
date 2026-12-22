# 0152 — Failles du 22 décembre 2026 : Pillow, pnpm, es-toolkit

- **Date** : 2026-12-22
- **Phase** : maintenance de sécurité (ADR 0080), avant la fusion du prompt 51
- **Statut** : acceptée
- **Décideur** : utilisateur (22 décembre 2026)

## Contexte
L'analyse « Sécurité » de la CI (ADR 0080) échoue depuis le 22 décembre 2026 sur trois
failles publiées ce jour-là, sans lien avec le code de CoGes :

| Référence | Paquet | Gravité | Correctif publié |
|---|---|---|---|
| GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) | Pillow 13.0.0 (API, worker) | — | aucun le 22/12 |
| GHSA-jg5c-8mvg-5wph | pnpm 12.0 à 12.9 (`packageManager` des deux fronts) | critique | 12.10.0 |
| GHSA-mc5p-3gj7-h877 | es-toolkit < 1.53.1 (tiré par recharts 3.10.1, front commerçant) | haute | 1.53.1 |

## Options envisagées
1. **Une seule PR contre `main`, fusionnée avant la pile du prompt 51 (retenue)** :
   exception datée pour Pillow, montée de version pour pnpm et es-toolkit.
2. Exception dans la pile du prompt 51 : écartée, le correctif ne doit pas attendre le lot.
3. Attendre un Pillow corrigé : la CI resterait rouge pour tout le monde.

## Décision
- **Pillow** : exception dans `security/audit-exceptions.toml` jusqu'au **15 janvier 2027**,
  avec sa raison. La faille fait planter la division ou le modulo d'`ImageMath` sur une
  image TIFF piégée de mode `I`. CoGes n'appelle jamais `ImageMath` : un nouveau test
  d'architecture, `test_no_pillow_imagemath.py`, l'interdit. Le logo et la photo d'article
  n'ouvrent que PNG, JPEG et WebP (`Image.open(..., formats=...)`) : un TIFF est refusé en
  422 sans être décodé, quel que soit son nom. Deux nouveaux tests le vérifient par l'API,
  avec un TIFF de mode `I` portant `INT32_MIN`.
  Dès qu'un Pillow corrigé sort : montée de version et retrait de l'exception dans une PR à part.
- **pnpm 12.30.1** dans `packageManager` de `frontend/` et `frontend-admin/`. C'est la seule
  source : la CI (`pnpm/action-setup`, `package_json_file`) et les Dockerfile
  (`corepack enable`) la lisent ; la documentation locale ne cite pas de version.
- **es-toolkit ≥ 1.53.1** par `overrides` dans `frontend/pnpm-workspace.yaml` (1.54.0
  résolu), recharts inchangé (3.10.1). Override à retirer quand recharts le demandera
  lui-même.

## Conséquences
- Fichiers de verrouillage régénérés par pnpm 12.30.1. Quelques dépendances indirectes
  bougent avec lui : zod 4.6.7, legacy-javascript 0.0.4 ; recharts voit `react-is`
  16.13.1 au lieu de 17.
- Vérifié :
  - `make security-scan` vert ;
  - `make front-check` (898 Vitest) et `make admin-check` (112) ;
  - `docker build` des images front et administration ;
  - e2e de l'accueil (`accueil-par-role`) et de Statistiques (`stats.spec.ts`) ;
  - graphique de prévision recharts affiché dans Conseils (capture).
- Le 15 janvier 2027, l'analyse échoue à nouveau si Pillow n'a pas été corrigé : corriger
  ou renouveler en le disant.
