# 0135 — Inscription : « déjà connu » des seules demandes en attente, adresse de l'équipe exigée

- **Date** : 2026-11-30
- **Phase** : correctif de l'inscription libre-service (amende 0118)
- **Statut** : acceptée
- **Décideur** : utilisateur (prompt du correctif `fix/signup-known-and-alert`)

## Contexte
Deux défauts de l'ADR 0118, vus sur l'administration :

1. **« Déjà connu »** était calculé pour toute demande. Une demande **activée** retrouvait le
   gérant qu'elle venait de créer et s'annonçait doublon de sa propre boutique (reproduit :
   `test_an_activated_request_is_not_known_by_its_own_shop`, rouge avant le correctif).
2. **Alerte de l'équipe** : sans `COGES_PLATFORM_ALERT_EMAIL`, `_alert_team` rendait `False`
   en silence. Inscription ouverte, une demande sans e-mail (ou le plafond automatique)
   n'arrivait à personne, sans trace.

## Options envisagées
1. **(retenue)** Calculer « déjà connu » pour les seules demandes `pending`, toujours hors
   `activated_company_id` ; exiger l'adresse au déploiement, avertir partout ailleurs.
2. Garder le calcul pour toutes et masquer côté administration : le front ferait une règle
   qui appartient au serveur.

## Décision
- `service._known` : liste vide hors `pending` ; `repository.known_accounts` prend
  `exclude_company_id` (la boutique de la demande, toujours écartée).
- `check_runtime_env.py` : `COGES_SIGNUP_ENABLED=true` exige `COGES_PLATFORM_ALERT_EMAIL`
  (une adresse). Le worker avertit au démarrage (`preflight.check_signup_alert`, sans refus) ;
  `_alert_team` journalise un avertissement à chaque alerte non envoyée.
- `SignupRequestPage` et `SignupStats` gagnent `alert_email_configured` ; la page
  « Demandes » de l'administration affiche un bandeau quand elle est fausse. L'API reçoit
  donc `COGES_PLATFORM_ALERT_EMAIL` dans le compose du VPS (lecture seule de sa présence).

## Conséquences
- Sans révision ni route nouvelle ; `openapi.json` et les types régénérés.
- Ouvrir l'inscription sur le VPS sans adresse d'équipe est refusé par le contrôle de
  `deploy.sh` (`docs/runbooks/inscriptions.md`).
- Sur site, l'inscription reste éteinte (ADR 0124) : rien ne change.
