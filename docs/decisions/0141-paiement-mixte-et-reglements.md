# 0141 — Paiement mixte : plusieurs moyens pour un même règlement

- **Date** : 2026-12-07
- **Phase** : prompt 47, bloc M (créances par facture et reçus)
- **Statut** : acceptée ; complète 0038 (annulation), 0097 (plafond du remboursement),
  0103 (droits de l'encaissement), 0119 (corriger une vente) et 0140 (factures choisies)
- **Décideur** : utilisateur (prompt 47 et feu vert du plan du bloc M)

## Contexte

La confirmation d'une vente n'acceptait qu'un moyen (`SaleConfirm.paid_amount` + `method`),
« Encaisser » et « Payer un fournisseur » un seul `POST /payments`. Un client qui donne
5 000 F en espèces et 12 500 F par Wave obligeait à deux saisies, et rien ne reliait les
deux paiements pour le reçu du bloc R.

## Options envisagées

Regrouper les parts d'un règlement de dettes :
1. **Table `settlements` (retenue)** : une ligne par geste (encaisser ou payer), chaque
   part est un vrai `payments` qui porte `settlement_id`. Le bloc R y mettra le numéro
   `RG-000001` et le contenu figé du reçu ; le bloc E, `PF-000001`.
2. Un numéro de reçu partagé copié sur chaque paiement : le numéro existerait avant le
   reçu, et rien n'empêcherait deux paiements d'un même numéro de diverger.
3. Un seul paiement à plusieurs moyens : `payments.method` est une colonne, toute la
   caisse par moyen (journal, tableau de bord, `_paid_by_method`) devrait être réécrite.

Vente : chaque part est un paiement de vente (`payments.sale_id`), comme l'encaissement
unique d'aujourd'hui ; la vente regroupe déjà ses paiements, pas de règlement.

## Décision

- **Révision 0052** (ajouts seuls) : table `settlements` (`direction`, `customer_id` ou
  `supplier_id` selon le sens, `settlements_party_check`, FK composites, RLS FORCE,
  `REVOKE ALL FROM coges_analytics`), colonne `payments.settlement_id` (FK composite, index
  partiel). Trigger `payments_settlement_guard` (`CG067`) : un paiement ne change jamais de
  règlement et a le sens du sien.
- **`POST /api/v1/settlements`** (`payments:create`, `Idempotency-Key` obligatoire) :
  `parts` (1 à 4, montants positifs, chaque moyen une fois) et `allocations` (factures
  choisies, bloc S). La somme des parts égale celle des factures (422
  `settlement_amount_mismatch`), une seule personne (422 `settlement_mixed_parties`), le
  sens suit la personne (client ⇒ entrée, fournisseur ⇒ sortie). Payer un fournisseur
  demande aussi `payments:update`, comme `POST /payments` (ADR 0103). Les factures sont
  remplies **part après part, dans l'ordre donné** : la première part couvre les premières
  factures. Chaque part passe par `record_payment` (verrous des dettes, audit critique,
  `payment.received` pour une entrée, `debt.settled`) : aucun événement nouveau. Tout dans
  la transaction du cas d'usage.
- **`SaleConfirm.payments`** (1 à 4 parts) à côté de `paid_amount` + `method`, jamais
  avec (422) : l'ancien front marche toujours. Somme ≤ total (`overpayment` sinon), le reste
  devient la dette (client exigé), un paiement par part dans la transaction de la
  confirmation. `check_payment_parts` (Finance) sert aux deux chemins (422
  `payment_method_duplicated`).
- **Ce qui ne change pas** : caisse et journal par moyen, tableau de bord, ticket et
  facture (`_paid_by_method`), plafond du remboursement (somme des parts versées),
  annulation et « Corriger cette vente » (toutes les entrées vivantes de la vente sont
  contre-passées ensemble, déjà vrai). Aucune règle de calcul d'une dette, d'une caisse ou
  d'un bénéfice n'est touchée.
- **Front** : `PaymentSplit` (kit) et `lib/payment-split.ts` (montants en `bigint`) :
  lignes moyen + montant, « Ajouter un moyen », 4 au plus, un moyen une fois (déjà pris :
  absent de la liste), « Reste » en direct. Vente : « Payer avec plusieurs moyens » sous
  « Tout payé » et « Une partie » ; tout payé exige la somme exacte, une partie laisse le
  reste en dette ; « Le client donne en espèces » rend la monnaie sur la part en espèces
  seulement. « Encaisser » et « Payer » passent par `/settlements` même à un seul moyen ;
  la somme doit égaler le montant choisi. Brouillons : `sale-payment` en version 2 et
  `settle-*` gagnent `split` (liste blanche).

## Conséquences

- Un encaissement mixte d'une dette est un règlement de N paiements : le bloc R lit le
  règlement, pas les paiements, pour un seul reçu détaillant les moyens.
- `POST /payments` reste pour les sorties libres et l'existant ; le front ne l'appelle plus
  pour encaisser une dette.
- Annuler une part d'un règlement reste possible paiement par paiement (ADR 0038) ; le
  reçu du bloc R dira ce qui a été annulé.
- Registres : route dans `commit_failure_registry.py` (et `KEYED`) ; table sous RLS.
