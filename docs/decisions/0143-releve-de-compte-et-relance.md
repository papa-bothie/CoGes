# 0143 — Relevé de compte et relance WhatsApp d'un client

- **Date** : 2026-12-07
- **Phase** : prompt 47, bloc A (créances par facture et reçus)
- **Statut** : acceptée ; complète 0072 (fiches), 0140 (factures ouvertes) et 0142 (reçus)
- **Décideur** : utilisateur (question posée avant le bloc : « Colonnes sur le client »)

## Contexte

Le commerçant veut montrer à un client ce qu'il doit et comment on en est arrivé là (relevé),
puis le relancer sur WhatsApp avec le détail des factures, et se souvenir de la dernière
relance. Le prompt demande de proposer comment noter cette date, sans en faire un rappel
automatique.

## Options envisagées (dernière relance)

1. **Colonnes sur le client (retenue)** : `customers.last_reminded_at` et `last_reminded_by`,
   plus une ligne au journal d'activité. Lecture directe sur la fiche et la liste.
2. Journal d'activité seul : pas de migration, mais la fiche et la liste liraient une table
   partitionnée pour chaque client.
3. Table d'historique des relances : plus lourde pour un besoin qui ne demande que la
   dernière date (l'historique complet reste dans le journal).

## Décision

- **Révision 0054** (ajouts seuls) : `customers.last_reminded_at` et `last_reminded_by`
  (FK composite vers `users`), ensemble ou pas du tout (`customers_reminder_check`).
- **`POST /api/v1/customers/{id}/reminders`** (`customers:read` + `debts:read`) : appelé
  quand on touche « Ouvrir WhatsApp ». CoGes ne sait pas si le message est parti ; il note
  le geste. Audit critique dans la transaction. Aucune tâche ne relit ces colonnes : aucun
  rappel automatique. `last_reminded_at` est rendu sur la fiche (`CustomerSheet`) et dans la
  liste (`PersonRow`), seulement avec `debts:read`.
- **Relevé** : `GET /api/v1/analytics/customers/{id}/statement?from=&to=` (+ `/pdf`),
  `debts:read`.
  - Finance (`customer_statement_movements`) rend les mouvements des dettes du client, lus
    dans les dettes et leurs lettrages : facture (la dette naît : la part à crédit),
    règlement (avec son numéro de reçu), retour déduit, règlement ou déduction annulés (la
    dette remonte à la date de la contre-écriture), dette abandonnée (son reste s'éteint).
  - Restitution découpe la période en jours du fuseau de la boutique, cumule le solde au
    début, puis chaque ligne avec ce qui reste après, et distingue « Vente annulée » d'une
    dette abandonnée par l'état de la vente.
  - Le libellé de chaque ligne est écrit par le serveur, le même à l'écran et dans le PDF.
  - Par défaut, depuis le jour de la plus ancienne facture non soldée (sinon le 1er du
    mois) jusqu'à aujourd'hui ; période inversée ⇒ 422 `period_inverted` ; pas de borne de
    longueur (un relevé peut remonter loin).
  - Le solde de fin d'un relevé qui va jusqu'à aujourd'hui est exactement le reste dû des
    dettes ouvertes (test sur tous les types de mouvement).
  - PDF A4 vert (gabarit commun, `A4Grid` : date, opération, facturé, réglé, reste).
- **Message de relance** (front, `lib/reminder.ts`) : celui du prompt, montants et retards
  du serveur (`open-invoices`, ADR 0140) — « Bonjour Moussa, il reste 43 000 F à régler chez
  Boutique Keur Fatou : facture n° 42 (25 000 F, en retard de 12 jours) et facture n° 57
  (18 000 F). Merci. » ; modifiable ; aucun lien vers CoGes ; numéro à 9 chiffres complété
  par 221. Il remplace l'ancien message de la fiche, qui donnait le numéro Wave de la
  boutique : le commerçant peut l'ajouter à la main.
- **Écrans** : sur la fiche, « Relancer sur WhatsApp » (ancien « Lui rappeler sa dette »),
  « Relevé de compte » et « Relancé le … » ; sans téléphone, pas de bouton « Ouvrir
  WhatsApp » et une phrase le dit. Dans « Qui me doit », sous chaque client, « Relancer sur
  WhatsApp » ouvre sa fiche avec le message prêt (`?relancer=1`), ou « Pas de téléphone
  pour le relancer ». Écran `/customers/[id]/statement` (`debts:read`).

## Conséquences

- Registres : trois routes dans `CROSS_TENANT_ROUTES`, la relance dans le registre des
  écritures critiques, `/customers/[id]/statement` dans `lib/access.ts`.
- Un relevé est une lecture : il n'est ni numéroté ni gardé ; le PDF se refait à la demande.

## Complément du 2026-12-08 : « Imprimer » sur le relevé

L'écran du relevé n'avait que le PDF. Il reçoit un bouton « Imprimer » :

- style `@page` A4 commun avec les reçus (`A4_PAGE` de `receipt-format.tsx`), pages
  numérotées en bas (« Page n/N », Chrome et Edge) ;
- à l'impression, le lien de retour, le titre, les champs de date, « Imprimer » et les
  boutons du PDF sont cachés, ainsi que la carte de l'écran ; une feuille A4 absente de
  l'écran (`StatementSheet`, `hidden print:block`) paraît seule, au modèle du PDF : en-tête
  de la boutique (`A4ShopHeader`, logo, coordonnées, filet vert), « RELEVÉ DE COMPTE »,
  période, solde au début et reste dû à la fin dans l'en-tête, la personne, le tableau
  (date, opération, facturé, réglé, reste ; en-tête répété, ligne jamais coupée), les
  totaux ;
- Vitest (bouton, `@page`, éléments cachés, en-tête et tableau, mots du fournisseur) et
  e2e `releves-imprimer` (360 et 1280 px, axe, média `print` émulé).
