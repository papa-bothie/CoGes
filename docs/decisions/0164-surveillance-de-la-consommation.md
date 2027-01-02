# 0164 — Surveillance de la consommation et alertes par e-mail

- **Date** : 2027-01-01
- **Phase** : prompt 58, bloc C (complète 0077, 0090, 0121, 0159)
- **Statut** : acceptée
- **Décideur** : utilisateur (AskUserQuestion, puis feu vert sur le plan)

## Contexte
Rien ne dit à l'équipe que les photos approchent de la limite de Cloudinary, que la base grossit
ou que le disque se remplit. Les partitions manquantes (ADR 0159) et les tâches arrêtées ne se
voient que si quelqu'un ouvre la page Système.

## Décisions du propriétaire
- **Rythme** : un e-mail au début, un rappel tous les 7 jours tant que le problème dure, puis
  « revenu à la normale ». Écartés : chaque jour (trop d'e-mails identiques), une seule fois
  (un message manqué n'est jamais rappelé).
- **Tâche de nuit** : e-mail seulement si elle n'a **pas tourné**. Un plantage arrive déjà par
  Sentry ; sans Sentry configuré, l'e-mail le couvre aussi.
- **Moment** : une vérification par jour, à 7 h (heure de Dakar), après les tâches de la nuit.

## Décisions techniques
- Tâche `platform.usage_daily` (beat, 07 h 00 UTC), puis `platform.usage_alerts` pour l'e-mail :
  une panne SMTP se retente sans refaire le relevé. Un seul e-mail regroupe tout.
- Révision 0069 : `platform_usage_daily` (une ligne par jour) et `platform_alerts` (une alerte
  ouverte au plus par clé), à `coges_app_platform` seul, sans suppression ni donnée d'entreprise.
- **Cloudinary** : `GET /usage`, avec les clés déjà présentes. Sa documentation compte
  transformations et trafic sur **30 jours glissants**, pas par mois. Elle ne montre pas de total
  en crédits : il sert s'il est rendu, sinon le plus élevé des trois compteurs, qui est nommé.
- **Disque** : lu par le volume du worker, qui vit sur le disque du serveur ; part calculée
  comme `df`. Illisible : « mesure impossible », et la page renvoie à `check.sh`.
- Une mesure impossible n'ouvre et ne ferme aucune alerte. Une tâche arrêtée qui se remet à
  planter, ou Cloudinary retiré, ferme l'alerte **sans** « revenu à la normale ».
- Une tâche jamais exécutée n'alerte qu'une fois sa fenêtre écoulée depuis le premier relevé.

## Conséquences
- Worker arrêté : aucun e-mail ne part, puisque c'est lui qui les envoie. Le bandeau rouge et les
  pings externes (ADR 0077) couvrent ce cas.
- Une tâche quotidienne manquée se voit au plus tard le lendemain matin (fenêtre de 26 h).
- Sur site (que des licences, ADR 0125) : la tâche ne fait rien.
- Sans `COGES_PLATFORM_ALERT_EMAIL` ou sans SMTP : rien ne part, la page Système le dit, et
  l'alerte reste due.
