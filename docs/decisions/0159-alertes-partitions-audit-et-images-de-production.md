# 0159 — Alertes sur les partitions d'audit, images de production protégées sans clé SSH

- **Date** : 2026-12-31
- **Phase** : correctif (`fix/production-tags-audit-partitions`), complète 0008 et 0077,
  amende 0087 et 0131
- **Statut** : acceptée
- **Décideur** : utilisateur (accord donné après l'audit des limites et des échéances)

## Contexte

**Partitions.** L'audit tombe dans `audit_logs_default` si la partition du mois manque
(ADR 0008) : aucune vente n'est refusée. Mais PostgreSQL refuse ensuite de créer la partition
d'un mois dont la partition par défaut contient une ligne (SQLSTATE 23514). Relancer la tâche,
comme le disait le guide, ne réparait donc rien, et sa transaction unique empêchait aussi de
créer les autres mois. Rien ne mesurait l'avance réelle : seul l'échec de la tâche se voyait.

**Registre.** `production` et `production-previous` ne se posaient qu'après un déploiement par
clé SSH. Sans `DEPLOY_SSH_KEY`, le déploiement se finit à la main et rien ne les posait. Le
nettoyage ne gardait alors qu'un SHA : le déploiement du 2026-12-31 (`7b852befa524`) a supprimé
du registre `3638bf351b9a`, préparée pour la production le 2026-12-29.

## Options envisagées

1. **Lire le catalogue pour l'alerte (retenue)** : noms des partitions et taille de celle par
   défaut. Ni migration, ni droit nouveau, aucune ligne d'audit lue.
2. Compter les lignes de la partition par défaut : il faudrait une fonction qui franchit la
   RLS, pour savoir la même chose.
3. Pour le registre, garder seulement plus de SHA : la version en service finirait quand même
   par partir après quelques préproductions. Retenu **en plus** de l'étiquetage.

## Décision

- Le bilan `/system/workers` signale `audit_partition_missing:<AAAA-MM>` pour le mois courant
  et les deux suivants, et `audit_default_not_empty` quand le mois **courant** manque et que la
  partition par défaut a servi. Des lignes de mois passés (démonstration) n'alertent pas.
- La tâche crée les partitions en **une transaction par mois**, et échoue à la fin si l'un
  d'eux a été refusé.
- `deploy/sql/move_audit_default_rows.sql` déplace les lignes ; il se lance à la main.
- Le workflow manuel « Marquer la production » pose les deux étiquettes, par le même script
  (`deploy/scripts/mark_production.sh`) que « Déployer ».
- Le nettoyage garde les **trois derniers SHA** (`KEEP_LATEST = 3`).

## Conséquences

- Le troisième mois d'avance n'est pas exigé : le 1er du mois avant 01 h 00, il n'existe pas
  encore.
- Le bilan se lit à la demande : sans surveillance externe qui l'interroge, personne n'est
  prévenu. La tâche en échec, elle, passe par Sentry et le ping.
- Après chaque déploiement à la main, « Marquer la production » reste un geste humain ; il
  disparaît le jour où `DEPLOY_SSH_KEY` est posée.
- Le registre garde au plus deux versions SHA de plus, gratuites tant que les paquets sont
  publics (ADR 0131).
