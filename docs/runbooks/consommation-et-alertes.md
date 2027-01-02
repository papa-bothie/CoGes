# Consommation et alertes

CoGes se mesure lui-même chaque matin à **7 h (heure de Dakar)** : photos (Cloudinary), base de
données et disque du serveur. Il prévient l'équipe par e-mail quand un seuil est atteint (ADR 0164).
Tout se lit dans l'administration : **Système**, section **Consommation**.

Pour une panne en cours (bandeau rouge, service arrêté), aller à `workers.md` ou `vps.md` : ici,
on voit venir, une fois par jour.

## Ce qui est surveillé

| Quoi | Alerte par e-mail | Où est la fiche |
|---|---|---|
| Cloudinary | à **80 %** de la limite du compte | § 1 |
| Disque du serveur | à **85 %** | § 2 |
| Partition du journal d'audit | un mois manque, ou la partition par défaut sert | § 3 |
| Tâche de nuit | elle n'a **pas tourné** à temps. Un plantage arrive par Sentry ; sans Sentry, l'e-mail le dit aussi | § 4 |
| Base de données | **aucune alerte** : la taille, la courbe mois par mois et les 10 plus grosses tables sont à regarder | § 5 |

Les seuils sont dans `backend/app/modules/system/consumption.py` (`CLOUDINARY_THRESHOLD`,
`DISK_THRESHOLD`, `REMINDER_DAYS`). En changer est une décision : ADR.

## Quand partent les e-mails

- Un seul e-mail par matin, qui regroupe tout, à `COGES_PLATFORM_ALERT_EMAIL`.
- Au début du problème, puis **tous les 7 jours** tant qu'il dure, puis « revenu à la normale ».
- « Mesure impossible » n'ouvre et ne ferme aucune alerte : le matin suivant réessaie.
- **Sans adresse ou sans SMTP, rien ne part**, et la page Système le dit. L'alerte reste due :
  elle part le premier matin où l'envoi marche. Réglage : `emails.md`, § 3.
- **Worker arrêté : aucun e-mail**, puisque c'est lui qui les envoie. Le bandeau rouge et les
  sondes externes couvrent ce cas (`workers.md`).

Aucune alerte ne demande d'agir la nuit.

## 1. Photos (Cloudinary) à 80 %

**Ce que ça veut dire.** Le chiffre montré est le total en crédits si Cloudinary le rend, sinon le
plus élevé de trois compteurs : transformations, trafic, stockage. Son nom est à côté. Les
transformations et le trafic portent sur les **30 derniers jours**, pas sur le mois.

**Ce que risquent les boutiques.** Au-delà de la limite, Cloudinary peut refuser des photos ou ne
plus les afficher. Les ventes, le stock et la caisse ne sont pas touchés.

**Vérifier à la main.** Console Cloudinary → **Usage** : comparer le pourcentage et la date.

**Faire.**
1. Regarder quel compteur monte, et depuis quand.
2. **Trafic ou transformations** : un pic passe de lui-même en 30 jours. Sinon, changer d'offre.
3. **Stockage** : dans l'administration, **Entreprises** montre le nombre de photos par boutique.
   Vérifier aussi que le balayage des images orphelines tourne (`photos.md`, § 4). Sinon,
   changer d'offre.

Ne jamais supprimer une image à la main dans la console : l'article garderait une photo cassée.

**Urgence : dans la semaine** à 80 % ; **dans la journée** au-dessus de 95 %.

## 2. Disque du serveur à 85 %

**Vérifier à la main**, sur le VPS :

```bash
/opt/coges/check.sh      # ligne « Disque » : attention dès 80 %, rouge dès 90 %
df -h /
docker system df         # ce que prennent les images, les volumes et le cache
```

La page Système et `check.sh` comptent comme `df` : ils doivent dire la même chose, à un point
près. Un vrai écart veut dire que le volume du worker n'est plus sur le disque du serveur.

**Faire.** Suivre la fiche du disque plein de `vps.md` : images anciennes, puis le service qui
écrit en boucle. Ne jamais lancer `docker system prune --volumes` : les volumes portent Redis et
les modèles de prévision.

**Urgence : dans la semaine** à 85 % ; **immédiat** au-dessus de 95 % (Redis et les déploiements
échouent).

## 3. Partition du journal d'audit

Suivre `workers.md`, fiche `audit_partition_missing:<AAAA-MM>` ou `audit_default_not_empty`.

## 4. Une tâche de nuit n'a pas tourné

L'e-mail donne son code (par exemple `reconcile.ensure_audit_partitions`). Suivre `workers.md`,
fiche `job_stale:<tâche>` ou `job_never_ran:<tâche>`. Plusieurs tâches à la fois : c'est
presque toujours `beat` qui était arrêté.

Une tâche quotidienne manquée se voit au plus tard le lendemain matin.

## 5. La base grossit

Aucune alerte. **Une fois par mois**, avec la vérification mensuelle de `vps.md`, regarder la courbe
et les plus grosses tables. C'est normal si la taille suit le nombre de boutiques, et si les ventes,
les mouvements de stock et le journal d'audit arrivent en tête.

**Vérifier à la main.** Console Neon → projet de production : comparer au stockage affiché, et aux
limites de l'offre. Neon compte aussi son historique de restauration : son chiffre est
souvent plus grand que celui de CoGes. Ou, dans l'éditeur SQL de Neon :

```sql
SELECT pg_size_pretty(pg_database_size(current_database()));
```

**Faire**, si une table grossit sans raison : noter son nom et sa taille, et ouvrir un correctif. Ne
jamais supprimer de lignes à la main : ventes, mouvements et audit ne s'effacent pas.

## Refaire un relevé tout de suite

Après une réparation, sans attendre le lendemain, sur le VPS :

```bash
docker compose -p coges exec worker celery -A app.workers.celery_app call platform.usage_daily
```

Le relevé du jour est réécrit, les alertes sont jugées de nouveau, et « revenu à la normale » part si
la cause a disparu. Relancer deux fois n'envoie pas deux fois le même e-mail.

## Après le premier déploiement

- [ ] Page Système : pas de phrase « Aucune alerte ne part par e-mail », donc l'adresse et le SMTP sont posés.
- [ ] Le lendemain après 7 h, ou par la commande ci-dessus : les trois mesures ont une date.
- [ ] Disque : même pourcentage que `check.sh`, à un point près.
- [ ] Cloudinary : même pourcentage que la console. Noter le compteur retenu.
