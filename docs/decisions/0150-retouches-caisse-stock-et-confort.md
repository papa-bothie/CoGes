# 0150 — Retouches de la caisse, du stock et du confort d'usage

- **Date** : 2026-12-18
- **Phase** : prompt 50 (blocs N, F, S, P, B, R, E, Z)
- **Statut** : acceptée
- **Décideur** : utilisateur (via AskUserQuestion, 18 décembre 2026) ; le reste est tranché par le prompt

Une seule décision pour tout le lot : chaque bloc complète sa section à sa PR.

## Décisions du 18 décembre 2026

| Question | Choix retenu | Autre option écartée |
|---|---|---|
| « Annuler » dans le panier | Suppression tout de suite, puis `POST /sales/{id}/items/restore` qui recrée les lignes (rang d'origine, stock revérifié) | Suppression différée à l'écran (un onglet fermé pendant les 6 s laissait la ligne) |
| Ancien stock décimal sur une unité qui se compte | Ce qui **solde** le reste passe ; changer vers une unité entière est refusé tant que le stock n'est pas entier | Refus strict partout (le reste resterait à jamais) ; corrections libres |
| « Annuler » après la suppression d'une catégorie, d'un client, d'un fournisseur | Route `POST /<ressource>/{id}/restore`, 10 min, audit critique | Suppression différée à l'écran |
| Les plus vendus | `GET /sales/top-products`, droit `sales:create`, cache 5 min | `GET /analytics/top-sellers` (exception aux droits de Restitution) |
| Recherche sans accent | Fonction SQL maison `fold_text()` (IMMUTABLE) et index trigramme | Extension `unaccent` (à créer sur chaque base avant la révision) |

## N — Unités, pavé numérique et mot « Catégorie »

### Contexte
« Vendu par » proposait huit unités, toutes à trois décimales : rien n'empêchait de vendre
2,5 bouteilles. Le Stock disait « Rayon » là où la fiche disait « Catégorie ».

### Décision
- **Trois unités de plus** : `m2` (« m² »), `m3` (« m³ »), `seau` (« seau », « seaux »).
  Révision **0060** : `products_unit_check` élargi (ajout seul). En descente, m² et m³
  redeviennent des mètres et le seau une pièce, comme la révision 0015.
- **Une seule règle des décimales**, `app/core/units.py` (serveur) et `lib/units.ts`
  (écran), comparées par un test Vitest qui lit le fichier Python :
  - se mesure, trois décimales : kg, litre, mètre, m², m³ ;
  - se compte, entiers seulement : pièce, carton, paquet, sac, bouteille, seau.
- **Le serveur refuse** une quantité décimale pour une unité qui se compte : 422
  `whole_quantity_required`, « Cet article se compte par seau : la quantité doit être un
  nombre entier. ». Points d'entrée : ligne de vente (ajout et changement), ligne de devis,
  mouvement saisi (stock d'ouverture, livraison, retour fournisseur, perte, correction,
  import), transfert, retour client, bon de livraison.
- **Un ancien reste décimal n'est jamais réécrit.** Ce qui le solde passe :
  - une sortie ou une correction qui laisse un stock entier, au total et dans le lieu
    (2,5 → 2 ou 2,5 → 3) ;
  - le retour de tout ce qui reste d'une ancienne ligne décimale ;
  - la livraison (bon de livraison) de tout le reste d'une ligne ;
  - un transfert qui laisse un nombre entier au lieu de départ.
  L'inverse d'un ancien mouvement (ADR 0017) ne passe pas par la saisie et reste permis.
- **Changer l'unité vers une unité qui se compte** est refusé tant que le stock (total ou
  d'un lieu) n'est pas entier : trigger `products_guard_whole_unit` (`CG073` → 409
  `unit_needs_whole_stock`). La règle lit le stock d'Inventory, que Products ne peut pas
  appeler : elle descend en base, comme l'ADR 0014.
- **Pavé du téléphone** : `inputMode` = `numeric` pour une unité qui se compte, `decimal`
  sinon (et sans unité connue), par `quantityInputMode()` sur chaque champ de quantité :
  panier, devis, retour, bon de livraison, livraison, correction, transfert, mouvement,
  nouvel article ; l'étiquette (nombre d'étiquettes) est toujours entière. La virgule et le
  point restent acceptés. `SaleItemRead.product_unit` (lecture ajoutée) sert au retour.
- **« Rayon » devient « catégorie »** dans tout le texte affiché : `labels.ts` (accords :
  « Nouvelle catégorie », « Supprimer la catégorie « X » ? », « Catégorie ajoutée. »), PDF
  et Excel de l'état du stock (« Catégorie », « Sans catégorie »), historique (« une
  catégorie »), maquettes 07, 09 et 12, Vitest et e2e. Rien ne change en base ni dans l'API.
  Vitest échoue si `labels.ts` contient « rayon » ; pytest relit le PDF du stock.
- L'Excel de l'état du stock et des transferts écrit l'unité en mots (« seau », « m² »),
  plutôt que le code (`m2`). L'export des référentiels garde le code, relu par l'import, qui
  accepte aussi « m2 », « m² », « mètre carré », « m3 », « mètre cube », « seau », « seaux ».

### Conséquences
- Le ticket garde ses lignes courtes (quantité seule, maquette 05, ADR 0112) ; la facture
  A4, le devis, le bon de livraison, les PDF du comptable et les alertes écrivent
  « 12,5 m² », « 3 seaux ».
- Un brouillon d'avant la révision qui porte « 2,5 pièces » se confirme encore (la
  confirmation ne revérifie pas l'unité) ; changer sa quantité exige un entier.
- Tests : `test_whole_units.py` (vente au m², seau entier, refus de 2,5 seaux sur chaque
  saisie, anciens restes, garde en base attaquée directement, PDF relus), `lib/units.test.ts`,
  `e2e/unites.spec.ts` (360 px, axe).

## F — Filtres du stock qui ne débordent plus

### Contexte
Chaque catégorie de premier niveau ajoutait une puce à la suite des quatre états : avec
beaucoup de catégories, la ligne passait sur trois ou quatre lignes, et les sous-catégories
n'étaient pas filtrables.

### Décision
- **Une ligne d'états** (`ChipRow`, `components/kit/chip-row.tsx`) : « Tous », « À
  surveiller », « Bientôt épuisés », « Épuisés » ne passent jamais à la ligne ; sur
  téléphone la ligne défile de côté. La puce choisie est ramenée dans la vue au chargement
  et quand elle change (par `scrollLeft`, jamais en faisant défiler la page).
- **« Catégorie ▾ »** (`CategoryFilter`, `components/kit/category-filter.tsx`) : une liste
  dans un Popover, « Toutes les catégories » en tête, chaque parent suivi de ses
  sous-catégories en retrait, une recherche sans accent ni majuscule dès 8 catégories
  (`lib/fold-text.ts`). Choisie : « Catégorie : Jus » (le chemin complet, « Boissons › Jus »)
  et une croix « Retirer le filtre Catégorie : … ».
- **Adresse** : `?filter=<état>&category=<id>`, combinables (« Épuisés » dans « Boissons »).
  L'ancien `?filter=<id de catégorie>` se lit encore comme une catégorie ; le premier
  changement l'écrit sous la forme nouvelle. `?filter=watch` (carte de l'accueil, ADR 0110)
  inchangé.
- Le serveur filtre toujours sur la catégorie **exacte** (`category_id`), comme avant : une
  catégorie parente ne montre pas les articles de ses sous-catégories. Rien ne change dans
  l'API.
- La grille de « Vendre » remplace ses puces de catégories par le même bouton. La page
  Dépôt (prompt 49) n'a pas de filtre de catégorie : rien à y changer.

### Conséquences
- Tests : `products-list-filters.test.tsx` (ligne de quatre, liste et recherche, sous-catégorie
  sous son parent, combinaison, croix, ancien lien, « À surveiller »), e2e
  `filtres-stock.spec.ts` (vingt catégories à 360 px, une seule ligne, combinaison, ancien
  lien, axe).
