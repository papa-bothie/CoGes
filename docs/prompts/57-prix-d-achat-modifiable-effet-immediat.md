# Prompt 57 — Changer le prix d'achat d'un article, avec effet immédiat sur le stock

À faire **juste après le prompt 53** (valeur du stock par lieu), **avant le 54** : même fiche article, mêmes chiffres de valeur. Une PR, empilée sur celle du 53 si elle n'est pas encore fusionnée.

Constat (code lu le 28 décembre 2026) :
- **« Changer les prix »** (`product-detail-view.tsx`, `PriceEditor`) appelle `POST /products/{id}/prices`. Le serveur enregistre bien le nouveau `cost_price` (`products/service.py`, `change_price`).
- **La fiche affiche un autre chiffre** : `articleCost` (`frontend/lib/costs.ts`) montre le **coût moyen du stock** (`avg_cost`) dès qu'il reste du stock. Le prix d'achat tapé ne sert qu'à la prochaine livraison et quand le stock est à zéro.
- **Résultat** : après l'enregistrement, la fiche, la valeur du stock et le « gagné par pièce » ne changent pas. Le propriétaire croit que le changement ne marche pas.

Décision du propriétaire (28 décembre 2026) : changer le prix d'achat d'un article déjà enregistré doit être possible, et prendre **effet immédiatement**.

```
Prix d'achat modifiable avec effet immédiat (après le prompt 53). Règles habituelles :
ADR au prochain numéro libre, tests d'abord (rouge puis vert), aucun service payant, ne
jamais ouvrir ni commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en
français à la fin, questions ouvertes par AskUserQuestion. Migration : ajouts seuls,
rétrocompatible (ADR 0083). Une PR. Ne fusionne pas toi-même. Lis d'abord : ADR 0004 et
0012 (stock, coût moyen), 0016 et 0087 (coût d'un ajustement), 0137 (coût réservé), 0138
(coût inconnu, valorisation), et les ADR du lot F (un seul coût moyen par article, lieux,
invariants) et du prompt 53.

RÈGLE VOULUE
Quand le gérant change le prix d'achat d'un article, ce prix devient tout de suite le coût
du stock en place (boutique et dépôt : un seul coût par article).
- Mise à jour immédiate : la fiche, la valeur du stock (écran Stock, carte Dépôt, PDF),
  le « gagné par pièce » et le bénéfice des ventes FAITES À PARTIR DE CE MOMENT.
- Les ventes déjà faites gardent leur coût et leur bénéfice (rien n'est réécrit).
- Les livraisons suivantes recalculent le coût moyen à partir de ce nouveau coût, comme
  d'habitude.
- Article sans stock : seul le prix d'achat change (comme aujourd'hui).
- Article au coût inconnu (« À compléter », ADR 0138) : la règle de l'ADR 0138 ne change
  pas (valorisation rétroactive) ; ce lot ne touche pas ce chemin.

BASE (la base reste la seule à calculer le stock)
- Nouveau mouvement de stock `cost_revaluation`, en quantité 0, qui fixe le coût moyen de
  l'article au nouveau prix et ajuste la valeur en conséquence. Il est visible au journal
  des mouvements : « Prix d'achat changé : 500 F → 600 F ».
- `rebuild_product_stock` le rejoue et retrouve exactement les mêmes chiffres. Les
  invariants du lot F restent vrais (quantités par lieu inchangées, somme = total).
- Écriture append-only comme les autres mouvements ; jamais de UPDATE direct de
  `product_stock`.
- Même transaction que le nouveau prix (`change_price`) : tout ou rien, avec une clé
  d'idempotence et le journal d'audit critique (avant et après : prix d'achat, coût
  moyen, valeur du stock).
- Un événement de l'outbox (par exemple `cost.revalued`) pour les chiffres calculés à
  part (Restitution, tableau de bord). Dis dans l'ADR ce qui est recalculé et ce qui ne
  l'est pas (les jours passés ne bougent pas).
- Concurrence : une vente ou une livraison en même temps que le changement prend soit
  l'ancien coût, soit le nouveau, jamais un mélange (verrou de l'article, ordre des
  verrous existant).

ÉCRAN (fiche article, gérant seulement : costs:read + prices:create)
- « Changer les prix » garde ses deux champs : prix de vente et prix d'achat.
- Si le prix d'achat change et qu'il reste du stock, une confirmation avant
  d'enregistrer, en mots simples :
  « Le stock en place (38 sacs : 8 en boutique, 30 au dépôt) sera compté à 600 F au lieu
  de 500 F. Valeur du stock : 19 000 F → 22 800 F. Les ventes déjà faites ne changent
  pas. »
  avec les boutons « Confirmer » et « Annuler ». Motif facultatif, en puces : « Erreur de
  saisie », « Nouveau prix du fournisseur », « Autre ».
- Après l'enregistrement :
  · la fiche montre tout de suite le nouveau prix d'achat et le nouveau « gagné par
    pièce » ;
  · la valeur du stock est à jour partout (invalidation des requêtes du stock, du
    dépôt et des produits) ;
  · message : « Prix d'achat changé. Le stock est maintenant compté à 600 F. ».
- Sans costs:read : comme aujourd'hui, prix de vente seul ; le serveur refuse le prix
  d'achat.
- Historique des prix : la ligne montre le nouveau prix d'achat.

TESTS
- Stock de 38 à 500 F, puis changement à 600 F : coût moyen 600, valeur 22 800, fiche et
  écran Stock à jour.
- Une vente faite avant garde son bénéfice ; une vente faite après utilise 600.
- Livraison suivante de 10 à 700 : coût moyen = (38 × 600 + 10 × 700) / 48.
- Boutique et dépôt : valeurs par lieu justes (prompt 53), total inchangé par un transfert.
- Article sans stock (prix seul), article au coût inconnu (chemin de l'ADR 0138 intact),
  prix d'achat inchangé (aucun mouvement créé).
- rebuild_product_stock identique ; invariants du lot F.
- Concurrence avec une vente et une livraison.
- Idempotence ; double clic.
- Droits (vendeur refusé) ; isolation entre boutiques.
- Journal des mouvements et audit.
- Vitest (confirmation, message, fiche rafraîchie) ; e2e 360 px, axe.

Fin : suite backend complète, ruff, mypy, make front-check, e2e des écrans touchés, tests
de fuite inter-tenant, CI verte. ADR (règle, mouvement, ce qui est recalculé), CLAUDE.md
§8 et §9. Dans le résumé, ce que le propriétaire vérifie.
```

## Ce que le propriétaire vérifie

1. Sur un article qui a du stock, changer le prix d'achat : la confirmation annonce la nouvelle valeur du stock.
2. Après « Confirmer » : la fiche, le « gagné par pièce » et la valeur du stock (écran Stock, carte Dépôt) changent tout de suite.
3. Une vente faite avant le changement garde son bénéfice ; une vente faite après utilise le nouveau prix.
4. Le journal des mouvements montre « Prix d'achat changé ».
