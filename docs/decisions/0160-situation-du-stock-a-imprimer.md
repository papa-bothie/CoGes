# 0160 — La situation du stock à imprimer : des choix, un total par catégorie

- **Date** : 2026-12-31
- **Phase** : prompt 54, bloc S
- **Statut** : acceptée (complète 0114, 0137, 0138, 0149 et 0155)
- **Décideur** : propriétaire (prompt 54 ; trois points tranchés par AskUserQuestion le
  2026-12-31, plan validé le même jour)

## Contexte
L'état du stock en PDF et en Excel imprimait toujours tout le stock du lieu, dans une longue
liste sans sous-total. Il faut pouvoir n'imprimer que quelques catégories, que ce qui est en
stock ou que ce qui est à surveiller, avec ou sans les valeurs.

## Options envisagées
Qui imprime : **les droits d'avant (retenue)**, voir le stock et « Exporter des fichiers » ;
ou toute personne qui voit le stock, vendeur compris.

Ce que garde le comptable, qui ne voit pas les prix d'achat :
1. **Le total général, et seulement sans filtre (retenue)** ;
2. aucune valeur : il perdait un chiffre qu'il a déjà ;
3. le total et les totaux par catégorie : une catégorie d'un seul article donne son prix.

« Seulement à surveiller » : **épuisés et bientôt épuisés (retenue)**, le filtre `watch` de
l'écran Stock ; ou bientôt épuisés seulement.

## Décision
- **Choix**, tous facultatifs et combinables : lieu, catégories (chacune avec ses
  sous-catégories, comme l'inventaire), en stock, à surveiller, avec ou sans les valeurs. Sans
  choix : les articles et les droits d'avant. Dans un lieu, tout se lit sur la quantité du lieu.
- **Une seule sélection** (`inventory._select_stock`) pour la liste et ses totaux : le
  document ne peut pas compter autre chose que ce qu'il liste.
- **Totaux par catégorie en valeur seulement** : des kilos et des pièces ne s'additionnent
  pas. Sans les valeurs, la ligne compte les articles.
- **La somme des catégories est le total général**, au centime et une fois arrondie au franc
  sur le papier (`reports.apportion`) ; sans filtre, c'est la valeur de l'écran. L'arrondi de
  lieu de l'ADR 0155 est réparti entre les catégories.
- **Coûts** : `values=true` sans `costs:read` ⇒ 403. Qui ne voit que le total le perd dès
  qu'un filtre réduit la liste. La file d'exports fige cette vue à la demande.
- **Un article sans prix d'achat** montre « — », jamais 0 F ; une note dit combien il y en a.
- **PDF** : une seule table, chaque catégorie titre ses articles et porte son total. **Excel** :
  la liste reste triable, les totaux ont leur feuille « Par catégorie ».

## Conséquences
- Aucune migration, aucune route nouvelle, aucun calcul de stock ni de coût changé.
- Le nom d'une sous-catégorie devient son chemin (« Boissons > Eau ») dans ces documents :
  deux « Eau » sous deux parents restent deux groupes.
- À l'écran, un bouton « Imprimer la situation du stock » dans les raccourcis de Stock (à la
  place du bloc au pied de la liste), sur la page Dépôt et dans Réglages → Fichiers. Au
  dépôt, les deux choix d'état ne sont pas proposés : il ne liste que ce qu'il contient.
- Une catégorie effacée entre la demande et le travail du worker : l'export échoue avec
  la phrase générale des fichiers en échec ; il suffit de refaire la demande.
