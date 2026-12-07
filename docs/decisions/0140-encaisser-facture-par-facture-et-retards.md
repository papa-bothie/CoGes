# 0140 — Encaisser facture par facture, et voir les retards

- **Date** : 2026-12-07
- **Phase** : prompt 47, bloc S (créances par facture et reçus)
- **Statut** : acceptée ; complète 0055 (règlement réparti) et 0072 (lectures des personnes)
- **Décideur** : utilisateur (prompt 47 et feu vert du plan du bloc S)

## Contexte

Chaque vente à crédit a sa dette rattachée (`debts.sale_id`) et `POST /payments` accepte
des `allocations` dette par dette (ADR 0055). Mais « Encaisser »
(`components/finance/settle-screen.tsx`) répartissait seul le montant sur les dettes les
plus anciennes (`splitAcrossDebts`) : on ne choisissait pas les factures réglées, et le
retard sur la date promise (`debts.due_date`) n'était montré nulle part pour un client.

`DebtDetail` (Finance) ne connaît ni le numéro ni la date de la vente : Finance est sous
Sales dans l'ordre des dépendances et ne lit jamais les ventes.

## Options envisagées

Source des lignes de factures :
1. **Lecture composée dans Restitution (retenue)** :
   `GET /api/v1/analytics/customers/{id}/open-invoices` (`debts:read`). Finance donne les
   dettes ouvertes du client (`open_debts_of_party`), Sales le numéro et la date de leur
   vente (`invoice_heads`), comme les fiches de l'ADR 0072.
2. Enrichir `DebtDetail` : impossible sans que Finance lise Sales.
3. Composer côté front (`/debts` + `/analytics/customers/{id}/sales`) : deux lectures,
   aucune date de vente pour une dette dont la vente n'est pas sur la première page, et le
   retard calculé dans le navigateur.

Calcul du retard :
1. **Par le serveur, en jours du fuseau de la boutique (retenu)** : `overdue_days(due,
   today)` dans `analytics/service.py`, `today = clock.today_in(fuseau)`. Le jour promis :
   pas de retard (`null`) ; le lendemain : 1. Testé à l'horloge figée, en UTC et à Tokyo.
2. Par le navigateur : écart possible entre l'écran, la liste et les tests serveur.

## Décision

- **Lecture** `open-invoices` : une ligne par dette ouverte ou en partie payée au solde
  positif (`debt_id`, `sale_id`, `sale_no`, `invoice_date` = `sales.sold_at`, à défaut la
  date de la dette saisie à la main, `principal`, `amount_paid`, `balance`, `due_date`,
  `overdue_days`), plus `balance_total`. Sans pagination : une boutique en compte quelques
  dizaines par client. Client d'une autre entreprise : 404 (`CROSS_TENANT_ROUTES`).
- **Ordre** (« de la plus en retard à la plus récente ») : les factures en retard d'abord,
  la plus en retard en tête ; puis toutes les autres de la plus ancienne à la plus récente.
  C'est aussi l'ordre de répartition d'un montant partiel.
- **Liste et fiche** : `PersonRow.overdue_days` et `CustomerSheet.overdue_days` = le plus
  grand retard (aujourd'hui − l'échéance ouverte la plus proche), `null` sans retard ou
  sans `debts:read`. `list_people` classe d'abord sur ce retard (sans le droit, l'ordre
  n'en dit rien), puis sur le montant dû comme avant ; l'écran « Encaisser » trie sa liste
  de gauche de la même façon.
- **Écran** : sous le client, ses factures avec une case chacune (`InvoicePicker`),
  « en retard de 12 jours » en mots et en couleur, ou « à payer le 15 décembre ».
  Toutes cochées par défaut ; cocher ou décocher propose la somme des restes cochés. Un
  montant plus petit se répartit sur les cochées dans l'ordre affiché, chaque ligne dit
  ce qu'elle reçoit. « Ajuster facture par facture » ouvre un champ par ligne cochée
  (prérempli par la répartition du moment) : une ligne au-delà de son reste, ou une somme
  différente du montant reçu, est refusée avant l'envoi. Au-delà du total coché : refusé
  (pas de trop-perçu). La logique est pure et testée (`settlementPlan`, `lib/allocation.ts`).
- **Envoi** : le même `POST /payments` avec les `allocations` choisies, sous la clé
  d'idempotence du brouillon. Le serveur reste l'autorité sur chaque montant.
- **Brouillon** (ADR 0101) : `settle-customer` et `settle-supplier` passent en version 2,
  liste blanche `amount`, `method`, `checked`, `adjusted`, `idem` (les brouillons en
  version 1 sont ignorés une fois, comme prévu par l'ADR 0101).
- Le fournisseur garde son comportement jusqu'au bloc E (même composant, prévu pour les
  deux).

## Conséquences

- Aucune migration, aucune écriture nouvelle ; une route de lecture, deux champs
  facultatifs dans les réponses ; OpenAPI et types régénérés.
- La règle de calcul d'une dette, de la caisse ou du bénéfice ne change pas.
- « Ses achats » de l'écran d'encaissement devient « Ses factures non payées » ; les
  factures soldées par le règlement qui vient d'être fait restent affichées « Payé ».
- Le filtre `overdue` de `GET /debts` garde sa borne en UTC (inchangé, hors de ce lot).
