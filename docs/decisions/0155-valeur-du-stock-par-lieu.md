# 0155 — Valeur du stock en boutique et au dépôt

- **Date** : 2026-12-27
- **Phase** : prompt 53
- **Statut** : acceptée (complète 0137, 0148 et 0149)
- **Décideur** : propriétaire (prompt 53 ; ce que voit le comptable tranché par
  AskUserQuestion le 2026-12-27)

## Contexte
Avec un dépôt, l'écran Stock n'affichait qu'une valeur, celle des deux lieux ensemble. Les
PDF et Excel par lieu (ADR 0149) les séparaient déjà. Chaque valeur est gardée au centime et
affichée au franc : arrondis chacun de leur côté, 100,50 F et 100,50 F s'écrivent
« 101 F + 101 F » pour un total de 201 F.

## Options envisagées
Pour l'arrondi :
1. **Dépôt arrondi au franc, boutique = total − dépôt (retenue)** : le total ne change pas, la
   somme est exacte au centime et le reste une fois affichée. L'écart d'un lieu avec
   quantité × coût moyen est de moins d'un franc, en plus de l'arrondi au centime de chaque
   article (déjà présent dans le total).
2. Chaque lieu au centime : somme exacte en base, mais fausse d'un franc à l'écran.
3. Total refait depuis deux lieux arrondis : il changerait, y compris dans les documents.

Pour le comptable (`analytics:read` sans `costs:read`), à qui l'ADR 0137 montre la valeur
totale :
1. **Le total seulement (retenue)** ; les valeurs par lieu au gérant seul à l'écran.
2. Les trois valeurs.
3. Aucune : il perdrait le total, même sans dépôt.

## Décision
- La valeur d'un lieu = sa quantité × le coût moyen de l'article (un seul coût moyen).
  `split_value(total, dépôt)` (`inventory/service.py`) est le seul endroit qui partage une
  valeur, pour une ligne comme pour le résumé :
  - la part du dépôt de chaque article est calculée au centime, puis additionnée ;
  - elle est arrondie au franc (`ROUND_HALF_UP`), sans dépasser le total ;
  - la boutique prend le reste. Retirer un nombre entier de francs ne change pas l'arrondi du
    reste : boutique + dépôt = total, au centime et à l'affichage ;
  - un lieu vide vaut 0 et l'autre garde le total tel quel.
- `GET /inventory/stock/summary` rend en une réponse `store_value`, `reserve_value`,
  `stock_value`, `store_incomplete_count` et `reserve_incomplete_count`. Un article sans prix
  d'achat présent aux deux lieux compte dans les deux. Les champs par lieu sont marqués
  `ARTICLE_COST` (`costs:read`), et `null` sans dépôt.
- `?location=` : `stock_value` est la valeur du lieu, au gérant seul désormais. Sans
  `location`, le total garde sa règle (ADR 0137).
- `StockLine` gagne `store_value` et `reserve_value`, avec la même marque.
- Les PDF et Excel lisent ces mêmes champs. Le comptable y garde la valeur totale du lieu
  exporté (ADR 0149).
- Écrans : l'écran n'additionne rien.
  - Stock : « Valeur du stock : En boutique … Au dépôt … Total … », l'un sous l'autre sur
    téléphone ; « 3 articles sans prix d'achat, dont 2 au dépôt ».
  - Carte et page Dépôt : « 3 articles · 16 unités · Valeur 9 600 F ». La carte n'est donc plus
    réduite à « 3 art. » (amende le point 7.6 de l'ADR 0148) et passe sous « Nouvel article »
    quand la largeur manque.
  - Fiche article : la valeur suit la quantité de chaque lieu et du total.
- Boutique sans dépôt : rien ne change.

### Amendement du 2026-12-28 : l'en-tête du Stock (demande du propriétaire)
Remplace, pour l'écran Stock, la ligne des trois valeurs et le texte de la carte Dépôt.
- Une ligne sous le titre : « 21 articles · 1 029 220 F ». Le nombre est celui des articles de
  la liste ; la valeur est celle **de la boutique**, en vert, avec `costs:read` seulement. Le
  comptable n'a donc plus le total sur cet écran : il le garde dans l'état du stock (PDF, Excel).
- Le total et la valeur du dépôt restent dans la réponse de l'API.
- « 4 sans prix d'achat » : icône et mots en `attention-encre` (ambre sombre, ni rouge ni
  couleur seule), lien vers « À compléter » ; le détail par lieu est dans l'infobulle et le nom
  accessible.
- « Nouvel article » et la carte Dépôt à droite, sur la ligne du titre ; sous 768 px, dessous,
  côte à côte sur toute la largeur.
- La carte dit « 7 articles · 204 100 F », sans unités ni pastille « à sortir » (blanc sur
  rouge orangé) : la liste montre déjà « À sortir du dépôt (N) » en tête.
- Sans dépôt : même en-tête, sans la carte.
- La page Dépôt et la fiche article ne changent pas.

### Complément du 2026-12-28 : « à sortir » sur la carte (demande du propriétaire)
La carte Dépôt dit de nouveau combien d'articles sont à sortir : « 7 articles · 204 100 F ·
1 à sortir ». C'est un texte simple avec une petite icône, sans pastille, dans `sur-depot`
(encre foncée du fond ambre, 9:1 environ ; `depot-encre` n'y atteint que 3,9:1). Le nombre
est dans le nom accessible, et la mention disparaît quand rien n'est à sortir. Le reste ne
change pas : le comptable ne voit toujours aucune valeur à l'écran.

## Conséquences
- Pas de révision de base ni de route nouvelle ; aucun calcul de stock ou de coût ne change.
- La somme des lignes d'un état par lieu peut différer de son total de quelques francs : chaque
  ligne et le total sont partagés séparément, pour que chacun tombe juste avec l'écran.
- Corrigé au passage : « 1 500 unité » s'écrit « 1 500 unités » sur la page Dépôt.
- Tests : `test_stock_value_by_place.py` (centimes, prix manquant par lieu, transfert, droits,
  sans dépôt, PDF et Excel relus, isolation), registre des coûts étendu à `store_value` et
  `reserve_value`, Vitest, e2e `depot-reserve.spec.ts` à 360 px avec axe.
