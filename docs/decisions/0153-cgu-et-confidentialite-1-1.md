# 0153 — CGU et politique de confidentialité 1.1, acceptées par le gérant seul

- **Date** : 2026-12-27
- **Phase** : prompt 52 (lot urgent, indépendant des prompts 50 et 51)
- **Statut** : acceptée (amende 0117)
- **Décideur** : propriétaire (prompt 52, puis AskUserQuestion)

## Contexte
Les textes 1.0 (1er décembre 2026) ne disaient plus ce que fait le logiciel : essai sur Premium,
offre Starter, Premium à 14 900 F, paiement mensuel seul, Cloudinary absent des prestataires.
Règle du lot : **le texte suit le code**, sans aucune fonction à venir.

## Audit : conditions générales

| Article | Le texte 1.0 | Le code | Correction 1.1 |
|---|---|---|---|
| 1 Acceptation | case à l'inscription seulement | l'inscription enregistre la version ; un compte créé par la CLI accepte à la première connexion | les deux chemins, et le gérant accepte pour l'entreprise |
| 2 Éditeur, hébergement | Hetzner, Neon Francfort | VPS et Neon (`deploy/`) ; Hetzner confirmé par le propriétaire | inchangé |
| 3 Compte | le gérant gère les accès | `users:*` réservé au gérant (ADR 0099) | inchangé |
| 4 Service | ventes, stock, achats, dettes, caisse, reçus | conforme | inchangé |
| 5 Essai | 30 jours sur Premium | 30 jours sur Pro (`trialPlan: "starter"`, révision 0043) | Pro |
| 6 Offres | Starter, Business, Premium à 14 900 F ; au-delà de 10 : devis | Pro 3 comptes, Business 7, Premium 10 sur devis (`plans`, `offres.json`) | tableau à trois durées |
| 6 Ce qu'ajoute Business | rien | `BUSINESS_FEATURES` : import, dépôt, devis, support prioritaire ; inventaire et facture à ses couleurs **pas encore en service** | les quatre fonctions en service seulement |
| 6 Changement de prix | période suivante | montant exact exigé au paiement, période acquise (ADR 0134) | une période payée garde son prix |
| 7 Durées | mensuel, annuel possible | 1, 6 ou 12 mois (`period_months`, ADR 0134) | 1 mois, 6 mois ou 1 an |
| 7 Moyens | Wave, Orange Money, virement, espèces | les mêmes (`PaymentMethod`) | inchangé |
| 8 Rappels, suspension | « un rappel puis » suspension | veille, jour J, J+2, pause à J+3, jamais sans dernier rappel (ADR 0133) | calendrier réel |
| 8 et 9 Suppression | supprimées après 30 jours | **rien ne supprime** : ni tâche, ni commande | conservées au moins 30 jours, puis supprimées à la demande |
| 8 et 9 Export | demande pendant la suspension | boutique en pause : aucun accès, donc par CoGes | sur demande |
| 9 Résiliation | « depuis son compte » | aucun écran | en contactant CoGes |
| 10 Export | à tout moment | tant que l'accès est ouvert (`exports`, toutes les offres) | précisé |
| 11, 13, 14, 16 | obligations, responsabilité, droit | sans objet dans le code | inchangé |
| 12 Maintenance | annoncée 48 h avant | aucun mécanisme d'annonce : engagement humain, non contredit | inchangé |
| 15 Modification | préavis de 30 jours | aucun mécanisme d'annonce | inchangé (décision du propriétaire), pour les changements futurs |

## Audit : politique de confidentialité

| Point | Le texte 1.0 | Le code | Correction 1.1 |
|---|---|---|---|
| 2 Demandes d'inscription | nom **et activité** de l'entreprise | aucune activité demandée | « activité » retirée |
| 2 Clients | nom, téléphone, adresse | e-mail, NINEA et registre de commerce aussi (ADR 0147) | ajoutés |
| 2 Technique | — | adresse d'abonnement Web Push (`push_subscriptions`) | ajoutée |
| 3 Finalités | e-mails (mot de passe compris) | aucun e-mail de mot de passe ; notifications sur téléphone | corrigé |
| 4 Cloudinary | absent | photos (ADR 0121), `api.cloudinary.com` | ajouté, États-Unis (confirmé) |
| 4 Service de notification | absent | Google, Apple, Mozilla, Microsoft (ADR 0120), aucun montant dans le message | ajouté |
| 4 Cloudflare | DNS | DNS, et réception des e-mails (enregistrements MX publics de `coges.app`) | complété |
| 4 GitHub | sauvegardes | sauvegardes, déploiement et migrations | complété |
| 4 Hetzner, Neon, Brevo | cités | Hetzner et Neon confirmés ; Brevo : enregistrement DNS public | inchangé |
| 4 Backblaze, Sentry, UptimeRobot, Healthchecks | cités | facultatifs dans le code ; **en service, confirmé par le propriétaire** | inchangé |
| 3 Mesure d'audience | aucune | aucune | inchangé |
| 5 Cookies | — | `coges_known` (1 an), dernière boutique et préférences dans le navigateur | ajoutés |
| 6 Compte et données | 30 jours | aucune suppression automatique | au moins 30 jours, puis à la demande |
| 6 Audit | 12 mois | jamais purgé (append-only, partitions gardées) | comme les données de l'entreprise |
| 6 Journaux techniques | 12 mois | rotation par taille (compose), pas par durée | effacés au fur et à mesure |
| 6 Exports | 24 heures | expirés à 24 h, vidés par la tâche de 01 h 45 | la nuit suivante |
| 6 Sauvegardes | 12 mois au plus | 7 / 4 / 12, purge du dimanche (ADR 0084) | environ 12 mois |
| 6 Demandes refusées | 30 jours | `signup_purge_after_days` = 30 | inchangé |

Les liens WhatsApp (`wa.me`) s'ouvrent à l'initiative de la personne et CoGes n'envoie rien par
WhatsApp : ce n'est pas un prestataire du Service.

## Options envisagées
Suppression des données après 30 jours :
1. **Conservées au moins 30 jours, supprimées à la demande (retenue)** : vrai aujourd'hui.
2. Garder la promesse et supprimer à la main, ou dans un lot à venir : le texte dirait plus que
   le logiciel.

Qui accepte :
1. **Le gérant seul (retenue)** : la boutique est le client du contrat. Un employé n'est jamais
   bloqué, même à sa première connexion.
2. Une fois pour chaque employé, puis le gérant seul.

## Décision
- Textes en **1.1**, `<!-- version: 2026-12-27 -->`, `LEGAL_VERSION = "2026-12-27"`.
- **Publication immédiate**, sans le préavis de l'article 15 : décision du propriétaire.
- `legal.acceptance_required(version, permissions)` : la barrière de `core/deps.py` et
  `must_accept_legal` de `/auth/me` ne visent que les comptes qui ont `company:update`, droit
  réservé au rôle gérant (ADR 0099). Un employé qui devient gérant accepte alors.
- `POST /auth/legal-acceptance`, l'enregistrement (version, date, personne) et l'audit critique
  sont inchangés. Les acceptations passées des employés restent en base.
- Une inscription enregistre la version du serveur au moment de la demande : une demande faite
  avant le déploiement et activée après redemande donc la 1.1 au gérant.
- L'écran « Avant de continuer » dit ce qui change en une phrase (`WhatChanged`) à qui avait
  accepté une autre version ; rien à la première acceptation.

## Conséquences
- `tests/unit/test_legal_version.py` compare le tableau de l'article 6, l'essai et la remise à
  `offres.json` (lui-même comparé à `plans`), et le jour de la suspension à `renewal.GRACE_DAYS`.
  Il refuse tout autre prix et tout « bientôt ».
- **L'effacement à la demande est un geste manuel**, sans outil : à préparer
  (`docs/runbooks/textes-legaux.md`).
- Quand l'inventaire ou la facture à ses couleurs sortira, l'article 6 devra le dire : nouvelle
  version, nouvelle acceptation des gérants.
