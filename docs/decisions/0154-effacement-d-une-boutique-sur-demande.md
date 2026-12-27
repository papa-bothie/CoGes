# 0154 — Effacement d'une boutique sur demande

- **Date** : 2026-12-27
- **Phase** : après le prompt 52 (demande du propriétaire)
- **Statut** : acceptée
- **Décideur** : utilisateur (via AskUserQuestion) : rôle, preuve d'export, traces, délai

## Contexte
Les CGU 1.1 (articles 8 et 9, ADR 0153) promettent la suppression des données à la demande
du client, et rien ne la faisait. `coges_app` n'a pas de DELETE, `coges_app_platform` ne voit
aucune table commerciale, et des triggers interdisent de toucher aux journaux.

## Options envisagées
1. **Rôle dédié `coges_eraser` (retenue)** : NOLOGIN, soumis à la RLS, une seule fonction.
2. Rôle propriétaire `coges_owner` : RLS et triggers à lever, et il est interdit sur le VPS.

## Décision
- `erase_company(uuid)` (révision 0063), `SECURITY DEFINER`, propriété de `coges_eraser`,
  exécutable par `coges_app_platform` seul. Elle pose le contexte de la boutique : la RLS lui
  cache les autres. Elle porte elle-même les refus (`CG074` : pas en pause ; `CG075` : pas
  d'export) et la trace au journal : aucun appelant ne peut les sauter.
- **Refus** : essai, actif, en retard, licence, ou accès ouvert. Export de moins de 30 jours,
  sans changement d'accès depuis. La renonciation du client aux 30 jours de conservation se
  vérifie à la main (runbook).
- **Preuve d'export** : `export-company` écrit un zip (un CSV par table, logo, photos ; ni
  mot de passe ni secret) et l'inscrit au journal avec son SHA-256.
- **Ce qui reste** : la fiche anonyme de l'entreprise, l'abonnement, les montants payés sans
  leurs notes, le journal de la plateforme réduit aux statuts, offres et montants. La demande
  d'inscription part aussi.
- **Triggers** : les dix que déclenche un DELETE portent `WHEN (current_user <>
  'coges_eraser')`. C'est l'identité qui exempte, jamais un réglage de session, et personne
  ne peut prendre ce rôle hors de la fonction.
- **Une seule instruction** supprime toutes les tables : les clés étrangères se vérifient à
  la fin, sans ordre à tenir. 10 000 ventes : 3,3 s sur le poste.
- **Photos** supprimées avant le COMMIT : une panne de Cloudinary annule tout, et la commande
  se relance.
- `suspend-subscription` : l'administration n'a pas de bouton pour arrêter un abonnement.
- Sans `--confirm`, la même fonction tourne puis est annulée.

## Conséquences
- `deploy/sql/create_eraser_role.sql` sur Neon **avant** 0063.
- **Sur site** : une mise à jour ne peut pas créer un rôle. La révision y change les triggers
  et ne pose ni droits ni fonction ; la commande n'y marche pas. Le rôle est donc absent de
  `deploy/onprem/postgres-init/`, pour que PC neufs et anciens restent identiques.
- Une table neuve à `company_id` se classe dans `company_archive.py` et accorde
  `SELECT, DELETE` à `coges_eraser` **si le rôle existe** ; un trigger neuf sur DELETE porte
  la même clause `WHEN` (tests).
- `platform_audit_logs.action` accepte `export` et `erase`.
- Les sauvegardes gardent la boutique 13 mois au plus ; après une restauration, l'effacement
  se refait depuis un registre tenu hors de CoGes (`docs/runbooks/effacement-boutique.md`).
- La fiche garde l'identifiant technique de la boutique : il relie recettes et journal.
