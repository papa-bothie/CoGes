# Prompt 53 — Valeur du stock séparée : en boutique et au dépôt

Branche de départ : `main` à jour, **après les lots 50 et 51** (ils touchent l'écran Stock). Une seule PR.

Constat (27 décembre 2026) :
- **Écran Stock** (`products-list-view.tsx`) : avec un dépôt, il affiche « Au total (boutique + dépôt) : N articles · X F », une seule valeur.
- **Carte Dépôt** : elle ne montre que le nombre d'articles et ceux « à sortir ».
- **Exports PDF et Excel** (lot F3) : ils séparent déjà les lieux.

Décision du propriétaire (27 décembre 2026) : séparer la valeur de la boutique et celle du dépôt, selon la proposition ci-dessous.

```
Valeur du stock par lieu (depuis main à jour, après les lots 50 et 51). Règles
habituelles : ADR au prochain numéro libre, tests d'abord, aucun service payant, ne jamais
ouvrir ni commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en français à la
fin. Une PR. Ne fusionne pas toi-même. Aucun calcul de stock, de coût ni de valeur ne
change : seule la présentation par lieu s'ajoute.

- Règle unique : la valeur d'un lieu = quantité du lieu × coût moyen de l'article (un seul
  coût moyen par article, ADR du lot F). Boutique + dépôt = total, toujours, au franc près
  (dis dans l'ADR comment l'arrondi est fait pour que la somme tombe juste).
- Serveur : GET /inventory/stock/summary rend en UNE réponse store_value, reserve_value et
  stock_value (total), ainsi que le nombre d'articles sans prix d'achat par lieu. Ces
  champs ne sont envoyés qu'avec costs:read (ADR 0137) ; sinon null. L'écran n'additionne
  rien lui-même.
- Écran Stock, boutique avec dépôt :
  · « Valeur du stock : En boutique 1 250 000 F · Au dépôt 3 400 000 F · Total
    4 650 000 F » ;
  · les trois chiffres passent les uns sous les autres sur téléphone ;
  · le nombre d'articles reste à côté ;
  · « Valeur incomplète » dit le lieu concerné (« 3 articles sans prix d'achat, dont 2 au
    dépôt »).
- Carte Dépôt et page Dépôt : « 3 articles · 16 unités · Valeur 9 600 F » (valeur au
  gérant seulement).
- Fiche article : « En boutique 8 · 40 000 F », « Au dépôt 30 · 150 000 F », « Total 38 ·
  190 000 F » (valeurs au gérant seulement ; quantités pour tous, comme aujourd'hui).
- Boutique sans dépôt : rien ne change (même ligne qu'aujourd'hui).
- Les exports PDF et Excel par lieu (F3) donnent exactement les mêmes chiffres que l'écran
  (test).
- Tests :
  · somme boutique + dépôt = total, avec des coûts moyens à centimes ;
  · article sans prix d'achat dans chaque lieu ;
  · transfert (valeurs déplacées, total inchangé) ;
  · vendeur sans costs:read (aucune valeur envoyée) ;
  · boutique sans dépôt inchangée ;
  · écran et PDF identiques ;
  · isolation ;
  · Vitest ; e2e 360 px, axe.
ADR, CLAUDE.md §8.
```

## Ce que le propriétaire vérifie

1. Sur une boutique avec dépôt, l'écran Stock montre les valeurs en boutique, au dépôt et le total, et boutique + dépôt = total.
2. Transférer 10 articles vers la boutique : les deux valeurs bougent, le total ne change pas.
3. Avec un compte vendeur : les quantités sont visibles, aucune valeur.
