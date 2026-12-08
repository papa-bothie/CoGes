# 0144 — Payer un fournisseur livraison par livraison, pièce `PF-…` et relevé

- **Date** : 2026-12-08
- **Phase** : prompt 47, bloc E (créances par facture et reçus)
- **Statut** : acceptée ; complète 0071 (livraisons), 0103 (droits de sortie), 0140, 0141,
  0142 et 0143
- **Décideur** : utilisateur (consigne : « s'il y a des questions, prends ce qui est
  recommandé puis dis-le dans le rapport ») ; les choix recommandés sont notés ci-dessous

## Contexte

Le bloc E demande pour les fournisseurs ce que les blocs S, R et A ont donné aux clients :
choisir ligne par ligne les dettes à payer (livraisons reçues à crédit), voir les retards,
garder une pièce de chaque paiement (« Paiement n° PF-000001 », document interne) et sortir
un relevé de ce que la boutique doit au fournisseur, sans relance WhatsApp.

## Options envisagées (où ranger la pièce)

1. **Réutiliser le mécanisme du reçu de règlement (retenue)** : un nouveau compteur
   `supplier_payment` (`PF`) ; `settlements.receipt_no`, `balance_after` et `settlement_lines`
   (révision 0053, figés par `CG068`) servent aussi aux fournisseurs. Seul ajout en base : le
   type de compteur.
2. Colonnes ou table à part pour les fournisseurs : la même chose deux fois, deux gardes à
   tenir.

## Décision

- **Révision 0055** (ajout seul, ADR 0083) : `supplier_payment` entre dans
  `document_counters_document_type_check`. Descente : les pièces `PF-…` sont effacées (les
  règlements et leurs paiements restent), le compteur et le type disparaissent.
- **Pièce** : tout `POST /api/v1/settlements` en sortie vers un fournisseur reçoit, dans sa
  transaction, son numéro `PF-000001` (sans trou, un refus le rend) et ses lignes figées
  (montant de la livraison, déjà payé avant, payé ce jour, reste) ; `balance_after` = ce que
  la boutique doit encore au fournisseur, toutes livraisons. Le compteur est à part de celui
  des reçus clients (`RG`). Le paiement versé au moment de recevoir une livraison
  (`POST /inventory/deliveries`) n'a pas de pièce, comme l'encaissement à la confirmation
  d'une vente n'a pas de reçu (choix recommandé).
- **Lectures** (Restitution compose Finance, Inventory, Products, Suppliers, Users) :
  - `GET /api/v1/settlements/{id}/payment-slip` (+ `/pdf?format=ticket|a4`), `payments:read`
    (droits existants, ADR 0103 pour payer) ; 404 pour un encaissement client (qui garde son
    reçu) et pour un autre tenant ; le reçu client rend 404 pour un paiement fournisseur ;
  - `GET /api/v1/analytics/suppliers/{id}/payment-slips` (`payments:read`) ;
  - `GET /api/v1/analytics/suppliers/{id}/open-deliveries` (`debts:read`) : livraisons non
    soldées (date, trois premiers articles en valeur, montant, déjà payé, reste, date
    promise, jours de retard dans le fuseau de la boutique), les plus en retard d'abord, puis
    de la plus ancienne à la plus récente ;
  - `GET /api/v1/analytics/suppliers/{id}/statement` (+ `/pdf`), `debts:read` : Finance rend
    désormais les mouvements d'un client **ou** d'un fournisseur (`statement_movements`) ;
    les lignes disent « Livraison du 08/12/2026 », « Paiement Espèces (livraison du …, pièce
    n° 3) », « Paiement annulé (…) », « Dette abandonnée (…) » ; solde de fin = dettes
    ouvertes (testé). PDF A4 vert « RELEVÉ FOURNISSEUR » (colonnes Livré, Payé, Reste).
  - `SupplierSheet.overdue_days` : le plus grand retard, comme `CustomerSheet`.
- **PDF** : un seul gabarit pour le reçu et la pièce (`receipt_documents._Doc`) ; la pièce
  dit « PAIEMENT FOURNISSEUR », « Payé à », « Montant payé », « Reste à payer », la colonne
  « Livraison » avec ses articles, « Document interne » en pied.
- **Front** : « Payer » reprend le sélecteur du bloc S (`InvoicePicker`, mots passés en
  `copy`) : livraisons cochées par défaut, nommées par leurs articles (« Livraison : Riz,
  huile » : deux livraisons du même jour restent distinctes), « Ajuster livraison par
  livraison », mêmes refus (`settlementPlan`) ; la liste et la fiche montrent le retard.
  Après « Payer » : « Voir la pièce », « Télécharger le PDF ». Écran
  `/finance/payments/[id]`, onglet « Pièces de paiement » et bouton « Relevé du
  fournisseur » sur la fiche ; le relevé partage l'écran du client
  (`components/people/statement-view.tsx`), sans partage WhatsApp.

## Conséquences

- Les règles de calcul ne changent pas : le serveur reste l'autorité sur chaque montant
  (affectation ≤ reste de la dette, somme des parts = versement).
- Les anciens paiements fournisseurs (avant 0055) n'ont pas de pièce ; ils restent dans
  « Vos paiements ».
- À déployer : révision 0055, après 0052 à 0054.

## Complément du 2026-12-08 : format A4 à l'écran

La pièce `PF-…` reçoit le même correctif que le reçu (ADR 0142, complément) : choix
« Petit ticket / Format A4 » gardé dans `?format=`, impression au format choisi, aperçu
A4 au gabarit commun (« PAIEMENT FOURNISSEUR », « Payé à », tableau des livraisons avec
leurs articles, montant payé, reste à payer, « PAIEMENT ANNULÉ »), PDF au format montré.
Le PDF A4 du serveur était déjà juste (test pypdf : taille, colonnes, total, annulé).
Relevés client et fournisseur : leur PDF est une vraie feuille A4 (taille vérifiée par
pypdf) ; l'écran n'a pas de bouton « Imprimer » ni de style `@page`, l'impression passe
par le PDF.

Complément du même jour : le relevé du fournisseur reçoit aussi « Imprimer » (ADR 0143,
complément), avec ses mots sur la feuille A4 (« RELEVÉ FOURNISSEUR », « Fournisseur »,
livré, payé, reste à payer, « Document interne »).
