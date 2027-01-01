# 0157 — L'inventaire physique : un écart mesuré à l'heure du comptage

- **Date** : 2026-12-29
- **Phase** : prompt 54, bloc I
- **Statut** : acceptée (complète 0016, 0064, 0101, 0132, 0138, 0148 et 0150)
- **Décideur** : propriétaire (prompt 54 ; quatre points tranchés par AskUserQuestion le
  2026-12-29)

## Contexte
Corriger le stock article par article ne suffit pas pour une boutique de plusieurs centaines
d'articles. Il faut imprimer une feuille, compter à plusieurs, voir tous les écarts, puis tout
corriger d'un coup, **sans fermer la boutique**. Une vente faite pendant le comptage ne doit
créer aucun faux écart.

## Options envisagées
Quelle heure compte :
1. **Demander l'heure du comptage (retenue)** : « à l'instant » par défaut, ou plus tôt, pour
   une feuille remplie le matin et tapée le soir.
2. Toujours l'heure de la saisie : une vente entre les deux fausse l'écart.
3. Une heure par ligne dans l'Excel : trop long à remplir.

Un écart devenu impossible (10 attendus, 4 comptés, puis 5 vendus : -6 sur 5) :
1. **Refuser et nommer les articles à recompter (retenue)** : rien n'est écrit.
2. Ramener à 0 : l'écart écrit ne serait plus celui compté.
3. Valider sans ces articles.

Les droits : **deux lignes (retenue)**, « Compter un inventaire » et « Valider un
inventaire », plutôt qu'une seule qui laisserait un vendeur corriger tout le stock.

Une boutique repassée sur Pro : **lire et abandonner (retenue)**, plutôt que finir
l'inventaire ouvert ou tout fermer.

## Décision
**Écart = compté − stock du lieu à l'heure du comptage.** Ce stock se relit dans le journal :
ce qu'il y a maintenant, moins ce qui a bougé depuis. La validation le fige.

- Une correction « erreur de comptage » faite entre-temps corrige le registre, pas la
  marchandise : elle compte à toute heure, et l'écart n'est pas corrigé deux fois.
- L'heure du comptage est entre l'ouverture et maintenant (tolérance de 5 minutes, ramenée
  dans l'inventaire).
- **Un seul inventaire ouvert par lieu.** « Boutique et dépôt » est un seul inventaire avec
  une ligne par lieu.
- Tous les articles suivis de l'étendue y sont, même à 0. Une catégorie prend ses
  sous-catégories. Un article créé depuis s'ajoute quand on le compte.
- **La dernière saisie enregistrée remplace**, l'historique garde qui, quand et combien.
- **Valider** écrit, en une transaction, une correction ordinaire par écart (`adjustment`,
  `count_error`, bon lieu), au coût des ADR 0016 et 0138. Les non comptés restent tels quels,
  sauf demande confirmée de les mettre à 0.
- **Abandonner** ne touche pas au stock.

## Conséquences
- **Base (révision 0065, ajouts seuls)** : `stock_counts`, `stock_count_lines`,
  `stock_count_entries` (append-only). Un comptage n'entre sur sa ligne que par une saisie ;
  un mouvement `stock_count_line` est exactement l'écart de sa ligne, un seul par ligne, et ne
  s'annule pas ; un inventaire n'est « validé » que si chaque écart a sa correction. `CG077`
  (fermé), `CG078` (incohérent), `CG079` (heure hors de l'inventaire). La descente garde les
  mouvements, sans leur rattachement : le stock ne bouge pas.
- **Module `stockcounts`**, au-dessus du stock et des exports ; rien n'en dépend. Aucun nouvel
  événement : `stock.updated` part pour chaque correction.
- **API** `/api/v1/stock-counts` : ouvrir, compter, importer (`dry_run`), valider
  (`Idempotency-Key` obligatoire) et la feuille demandent `physical_inventory`. L'historique,
  le rapport et l'abandon restent ouverts à une boutique repassée sur Pro.
- **Droits** `inventory:count` et `inventory:validate_count`, au gérant par défaut.
- **Valeur des écarts** : `costs:read` seulement (ADR 0137). Sans ce droit, la liste se trie
  par quantité : l'ordre par valeur trahirait le coût.
- **Quantité attendue masquée** : l'écran de comptage la cache aussi, et l'onglet des écarts
  ne s'ouvre qu'à qui peut valider.
- **Verrous** : l'inventaire, puis les articles par `product_id`, comme les ventes.
- **Limite connue** : un mouvement est daté du début de sa transaction. Une vente en cours
  d'enregistrement à la seconde du comptage peut tomber d'un côté ou de l'autre.
- « (bientôt) » reste sur la vitrine jusqu'au bloc Z.

## Fin du lot (bloc Z, 2026-12-31)
- « Inventaire du stock » perd son « (bientôt) » sur la page Tarifs et dans « Mon abonnement ».
- **CGU inchangées** (choix du propriétaire) : l'article 6 ne cite pas l'inventaire, mais renvoie
  à la page Tarifs pour le détail à jour. Une nouvelle version obligerait chaque gérant à
  accepter de nouveau ; l'inventaire y entrera à la prochaine vraie mise à jour.
