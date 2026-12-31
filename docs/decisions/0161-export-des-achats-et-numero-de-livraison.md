# 0161 — L'export des achats et le numéro des livraisons fournisseur

- **Date** : 2026-12-31
- **Phase** : prompt 54, bloc A
- **Statut** : acceptée (complète 0021, 0071, 0114, 0137, 0138, 0148 et 0149)
- **Décideur** : propriétaire (prompt 54 ; quatre points tranchés par AskUserQuestion le
  2026-12-31, plan validé le même jour)

## Contexte
Aucun document ne dit ce qui a été acheté, à qui, et ce qu'il en reste à payer. Le prompt
demande un export en PDF et en Excel, avec le numéro de chaque livraison : une livraison n'en
avait pas, c'est une dette fournisseur et ses entrées de stock (ADR 0071).

## Options envisagées
- **Numéro** : un vrai numéro, anciennes livraisons comprises (**retenue**) ; ou aucun, la
  date et le fournisseur identifiant la livraison.
- **Sans `costs:read`** : le document sans prix d'achat ni total de ligne (**retenue**) ; des
  quantités seulement ; ou l'export refusé.
- **Ce qui compte comme un achat** : livraisons et entrées d'achat hors livraison
  (**retenue**) ; livraisons seulement ; ou aussi les dettes saisies à la main.
- **Prix renseigné après la livraison** : le total reste celui de la dette (**retenue**) ; ou
  la somme des articles, et payé + reste ne donne plus le total.

## Décision
- **`debts.delivery_no`** (`LF-000001`, compteur `supplier_delivery`, révision 0066), posé par
  la réception dans la même transaction. Les livraisons d'avant sont numérotées dans l'ordre
  des dates, reconnues à leurs entrées de stock ; une dette saisie à la main n'en a pas.
- **Choix** : période (366 jours au plus, jours de la boutique), fournisseurs (100 au plus),
  lieu de réception, statut payé, partiel ou dû.
- **Total = payé + reste**, plus « abandonné » pour une dette à laquelle on a renoncé. Payé et
  reste sont ceux de l'instant d'édition, et le document le dit.
- **Entrées sans livraison à payer** : à part, sans payé ni reste. Une livraison reçue sans
  aucun prix n'ouvre pas de dette (ADR 0138) : rien au journal ne la distingue d'une entrée
  hors livraison, elle est donc dans cette partie, sans numéro. Un choix de statut les écarte,
  et le document le dit.
- **Prix venu après** : la ligne ne garde pas la trace de l'heure où son prix est arrivé ; la
  mention « dont … de prix renseignés après, hors du total » est donc sous la livraison, au
  gérant seulement. C'est l'écart entre la valeur des articles et la dette.
- **Entrée annulée** : hors de la liste. Si toutes le sont, la livraison reste, « Articles
  annulés », car sa dette existe toujours.
- **Droits** : `debts:read` et `analytics:export`, aucun droit nouveau. La file d'exports fige
  la vue des prix à la demande ; le fichier du gérant n'est pas ouvert aux autres (404).
- **Excel** : total, payé et reste sur la première ligne de la livraison seulement, pour que
  la somme d'une colonne soit juste ; les totaux par fournisseur ont leur feuille.

## Conséquences
- Sans le droit de voir les prix, une livraison d'un seul article laisse deviner son prix
  (total ÷ quantité), comme déjà sur la fiche fournisseur : accepté par le propriétaire.
- Une livraison reçue par l'ancienne version de l'API entre la migration et la mise à jour du
  code reste « Sans numéro ».
- Les renvois au fournisseur ne sont pas des achats : ils ne sont pas déduits.
- Écran : « Exporter les achats » sur la liste des fournisseurs et dans Réglages → Fichiers,
  « Exporter ses livraisons » sur une fiche, où chaque livraison montre son numéro.
