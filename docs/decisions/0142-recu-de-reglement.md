# 0142 — Reçu de règlement numéroté, au contenu figé

- **Date** : 2026-12-07
- **Phase** : prompt 47, bloc R (créances par facture et reçus)
- **Statut** : acceptée ; complète 0021 (numérotation), 0113 (PDF des pièces) et 0141
  (règlements)
- **Décideur** : utilisateur (prompt 47 et feu vert du plan du bloc R)

## Contexte

Un client qui règle une ou plusieurs factures repartait sans pièce. Le bloc M a introduit
`settlements`, qui regroupe les parts d'un même encaissement (ADR 0141) : c'est la pièce
naturelle à numéroter. Le prompt exige un reçu dont les montants ne changent pas quand
un autre paiement suit.

## Options envisagées

Où vit le numéro :
1. **Sur le règlement (retenue)** : `settlements.receipt_no`, un numéro par geste, quel
   que soit le nombre de moyens. Le reçu détaille les parts.
2. Une colonne sur `payments` : un encaissement en espèces + Wave aurait deux numéros, ou
   un numéro copié sur deux lignes qui pourraient diverger.
3. Une table de reçus à part : une troisième table pour une relation un-pour-un avec le
   règlement, sans gain.

Comment figer le contenu :
1. **Lignes figées en colonnes typées (retenue)** : `settlement_lines` (montant, déjà payé
   avant, payé ce jour, reste) en `numeric(14,2)`, écrites dans la transaction de
   l'encaissement à partir des dettes **lues sous verrou** ; `settlements.balance_after`
   garde ce que le client doit encore, toutes factures. Rien n'est recalculé à la lecture.
2. Un instantané JSON : montants hors du typage `NUMERIC` (§ 5 de CLAUDE.md), aucun
   `CHECK` possible.
3. Recalculer depuis les lettrages : un paiement suivant ou une annulation changeraient
   « déjà payé » et « reste », ce que le prompt interdit.

## Décision

- **Révision 0053** (ajouts seuls) :
  - type `settlement_receipt` (préfixe `RG`) dans `document_counters` ;
  - colonnes `settlements.receipt_no` et `balance_after` : ensemble ou pas du tout, index
    unique par entreprise ;
  - table `settlement_lines` sous RLS FORCE (`balance_after = principal − paid_before −
    paid_now` en `CHECK`), `REVOKE ALL FROM coges_analytics` ;
  - trigger `settlement_receipt_frozen` (`CG068`) : une ligne ne change jamais ; le numéro
    et le reste dû se posent une fois (encore vides), puis ne changent plus.
- **Numéro** : `codes.next_document_number(…, "settlement_receipt")` dans la transaction
  de l'encaissement, client seulement (un paiement fournisseur n'a pas de reçu de
  règlement ; le bloc E aura sa pièce `PF-…`). Sans trou : un refus rend le numéro par
  ROLLBACK ; deux encaissements simultanés se sérialisent sur le compteur (testé).
- **Lu au moment de l'affichage** : l'en-tête de la boutique (comme tout reçu), le numéro
  et la date de chaque vente (immuables une fois confirmée), le prénom de qui a encaissé,
  et l'état annulé (ADR 0038). Le reçu est annulé quand **toutes** ses parts le sont ; une
  part annulée seule le dit sur sa ligne (« Wave (annulé) »). Le reçu reste lisible.
- **Lectures** (Restitution, qui compose Finance, Sales, Customers et Users) :
  - `GET /api/v1/settlements/{id}/receipt` ;
  - `GET /api/v1/settlements/{id}/receipt/pdf?format=ticket|a4` ;
  - `GET /api/v1/analytics/customers/{id}/receipts`.

  Droit `payments:read` ; l'accès support passe (GET, lecture seule). 404 pour un paiement
  fournisseur et pour un autre tenant. `SettlementRead` gagne `receipt_no`, `created_by`,
  `balance_after` et `lines`.
- **PDF** (ReportLab, ADR 0113) :
  - A4 vert : gabarit commun, nouveau tableau libre `pdf_a4.A4Grid` (Facture, Date,
    Montant, Déjà payé, Payé ce jour, Reste), moyens, « Montant reçu », « Reste dû après ce
    règlement », « Reçu par », bandeau « REÇU ANNULÉ » ;
  - ticket 80 mm en noir et blanc, avec l'en-tête du ticket de vente.

  Moyens en texte, jamais en icône.
- **Ordre des parts** : nées dans la même transaction, elles ont la même heure ; elles se
  lisent dans l'ordre fixe des moyens (espèces, Wave, Orange Money…) pour être stables.
- **Front** :
  - écran de succès d'« Encaisser » : « Voir le reçu », « Télécharger le PDF »,
    « Partager », avec le repli WhatsApp du groupe 2 et le format choisi dans Réglages ;
  - écran `/finance/receipts/[id]` (`payments:read`), au gabarit du ticket, avec
    « Imprimer » ;
  - onglet « Ses reçus » sur la fiche du client.

## Conséquences

- `POST /payments` (ancienne voie, plus appelée par le front pour encaisser une dette)
  n'émet pas de reçu.
- Un reçu ne se corrige pas : on annule l'encaissement (ADR 0038), le reçu dit
  « annulé », et le nouvel encaissement a son propre numéro.
- Registres : trois routes dans `CROSS_TENANT_ROUTES`, `/finance/receipts/[id]` dans
  `lib/access.ts`.

## Complément du 2026-12-08 : format A4 à l'écran

Constat en test local : l'écran du reçu ne montrait que le ticket, son style d'impression
était figé à `@page { size: 80mm auto }` et le PDF prenait le format des Réglages sans
choix possible. Corrigé sur le modèle du reçu d'une vente :

- choix « Petit ticket (caisse) / Format A4 » (`FormatChoice`, `aria-pressed`) ; par
  défaut le format des Réglages (`receipt_format`), sinon `?format=` ;
  `useReceiptFormat`, `A4_PAGE`, `TICKET_PAGE` et `printPage` mis en commun dans
  `app/(app)/sales/receipt-format.tsx` (reçu de vente, reçu, pièce) ;
- aperçu A4 au modèle de la facture (`settlement-document.tsx`, commun avec la pièce de
  l'ADR 0144) : en-tête de la boutique (`A4ShopHeader`, sorti de la facture), « REÇU »,
  numéro `RG-…`, date et heure, « Reçu de », tableau des factures (montant, déjà payé,
  payé ce jour, reste), moyens, montant reçu, reste dû, « REÇU ANNULÉ » en clair et en
  tampon, numéro de page par `@page` ;
- « Télécharger » et « Partager » envoient le format montré. Le PDF A4 du serveur était
  déjà une vraie feuille A4 (`pdf_a4.render_a4`) : aucun changement côté serveur, test
  pypdf ajouté (taille 595 × 842 pt, colonnes, lignes, total, « Page 1/1 »).
