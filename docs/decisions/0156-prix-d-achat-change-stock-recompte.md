# 0156 — Changer le prix d'achat recompte tout de suite le stock

- **Date** : 2026-12-28
- **Phase** : prompt 57
- **Statut** : acceptée (complète 0011, 0016, 0017, 0106, 0137, 0138 et 0148)
- **Décideur** : propriétaire (prompt 57 ; articles dont le prix avait changé avant ce lot
  tranchés par AskUserQuestion le 2026-12-28)

## Contexte
« Changer les prix » n'écrivait que `product_prices`. La fiche disait 600 F, le stock restait
compté à 500 F, et les ventes suivantes sortaient à 500 F jusqu'à la livraison suivante. Le
gérant qui corrige un prix d'achat s'attend à le voir pris en compte aussitôt.

`product_stock` est une projection du journal : l'écrire à la main serait effacé par le
recalcul de nuit, et interdit.

## Options envisagées
Pour le stock en place :
1. **Un mouvement `cost_revaluation` de quantité 0 (retenue)** : il fixe le coût moyen, reste
   au journal, et `rebuild_product_stock` le rejoue à l'identique.
2. Une sortie puis une entrée de tout le stock : deux mouvements faux dans l'historique, et
   des quantités livrées et sorties gonflées dans les rapports.
3. Réécrire les mouvements passés : les bénéfices déjà faits changeraient.

Pour les articles dont le prix avait changé avant ce lot (fiche à 600 F, stock à 500 F) :
1. **Le proposer sur la fiche (retenue)** : « Le stock est compté à 500 F » et « Compter le
   stock à 600 F », avec la même confirmation.
2. Ne rien proposer.
3. Tout corriger par la migration : un coût moyen normal, né de livraisons à des prix
   différents, serait écrasé aussi.

## Décision
Un prix d'achat **changé** devient aussitôt le coût de tout le stock en place, boutique et
dépôt (un seul coût moyen, ADR 0148), dans la transaction du prix.

| Ce qui change | Ce qui ne bouge pas |
|---|---|
| Prix d'achat de la fiche, coût moyen, valeur du stock (total, boutique, dépôt) | Quantités, transferts |
| Coût et gain des ventes **suivantes** | Coût et bénéfice des ventes déjà faites, jours passés, PDF déjà exportés |
| Moyenne des livraisons suivantes, qui part du nouveau coût | Montants dus aux fournisseurs |

Aucun mouvement dans quatre cas : pas de stock, prix d'achat inchangé, prix d'achat effacé,
article au prix d'achat inconnu (le chemin « À compléter » de l'ADR 0138 reste le seul).

## Conséquences
- **Base (révision 0064, ajouts seuls)** : valeur `cost_revaluation` de `movement_type`,
  colonnes `previous_unit_cost` (posée par le trigger) et `cost_reason`. Lui seul a une
  quantité nulle. `CG076` : sans stock, prix en attente, ou annulation du mouvement (on
  change de nouveau le prix). Il est daté de l'horloge, après tout mouvement déjà écrit de
  l'article, pour que le recalcul suive le même ordre.
- **Entrée antidatée d'avant le changement, saisie après** : elle ajoute sa quantité et
  laisse le coût moyen. Sinon le recalcul, qui la range avant, trouverait un autre chiffre.
- **Vente d'avant annulée ou rendue après** : la marchandise revient à son ancien coût, et
  le coût moyen baisse un peu. Son bénéfice s'annule exactement.
- **La hausse de valeur du stock n'est pas un bénéfice** : elle n'apparaît dans aucun gain.
- **API** : `POST /api/v1/products/{id}/prices` garde son adresse, mais elle est servie par
  Inventory (Products ne peut pas dépendre du stock). Corps : `cost_reason` et
  `revalue_stock` facultatifs. `Idempotency-Key` est envoyée par l'écran, facultative pour
  les téléphones pas encore à jour. L'article est verrouillé **avant** la lecture du prix en
  cours : une vente ou une livraison simultanée voit l'ancien ou le nouveau coût, jamais un
  mélange.
- **Droits** : `prices:create`, et `costs:read` pour toucher au prix d'achat (403 sinon).
  Sans lui, le journal dit « Prix d'achat changé », sans montant.
- **Traces** : audit critique avec prix d'achat, coût moyen et valeur du stock avant et
  après ; 12ᵉ événement `cost.revalued`, qui vide le tableau de bord et ne réécrit aucun
  jour.
- **Écran** : un prix d'achat non touché repart avec sa valeur exacte (412,5), jamais
  arrondi au franc : il passerait pour un prix changé.
- La livraison suivante est préremplie avec le nouveau prix (`last_purchase_cost`).
- **Retour arrière** : ces mouvements et leurs événements partent, et le recalcul de nuit revient au
  coût moyen d'avant.
