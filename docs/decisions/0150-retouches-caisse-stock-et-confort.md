# 0150 — Retouches de la caisse, du stock et du confort d'usage

- **Date** : 2026-12-18
- **Phase** : prompt 50 (blocs N, F, S, P, R, E, Z ; bloc B retiré le 19 décembre 2026)
- **Statut** : acceptée
- **Décideur** : utilisateur (via AskUserQuestion, 18 décembre 2026) ; le reste est tranché par le prompt

Une seule décision pour tout le lot : chaque bloc complète sa section à sa PR.

## Décisions du 18 décembre 2026

| Question | Choix retenu | Autre option écartée |
|---|---|---|
| « Annuler » dans le panier | Suppression tout de suite, puis `POST /sales/{id}/items/restore` qui recrée les lignes (rang d'origine, stock revérifié) | Suppression différée à l'écran (un onglet fermé pendant les 6 s laissait la ligne) |
| Ancien stock décimal sur une unité qui se compte | Ce qui **solde** le reste passe ; changer vers une unité entière est refusé tant que le stock n'est pas entier | Refus strict partout (le reste resterait à jamais) ; corrections libres |
| « Annuler » après la suppression d'une catégorie, d'un client, d'un fournisseur | Route `POST /<ressource>/{id}/restore`, 10 min, audit critique | Suppression différée à l'écran |
| Les plus vendus (bloc B, retiré le 19 décembre 2026) | `GET /sales/top-products`, droit `sales:create`, cache 5 min | `GET /analytics/top-sellers` (exception aux droits de Restitution) |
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

## S — « Corriger le stock » : trouver l'article tout de suite

### Contexte
L'écran listait les 100 premiers articles en boutons radio, sans recherche : au-delà, un
article ne se corrigeait qu'en venant de sa fiche. La recherche du serveur tenait compte
des accents (« cafe » ne trouvait pas « Café Touba »).

### Décision
- **Révision 0061** : fonction SQL `fold_text(text)` IMMUTABLE STRICT (minuscules et
  `translate` des 53 lettres accentuées du français et de ses voisines ; œ, Œ, æ et Æ
  écrits en deux lettres par `replace`, car `translate` ne rend qu'une lettre pour une :
  « coeur » trouve « Cœur », ajouté le 19 décembre 2026 dans la 0061, déployée nulle part),
  et trois index
  trigramme `*_name_fold_trgm` sur `fold_text(name)` (articles, clients, fournisseurs). Pas
  d'extension `unaccent` : rien à créer sur Neon ni sur le sur-site. Ajouts seuls : les
  index sur `name` restent pour la version d'avant pendant le déploiement.
- `name_matches`, `text_contains` et `relevance_order` (`app/core/search.py`) comparent
  les deux côtés pliés : toute recherche de nom (articles, stock, clients, fournisseurs,
  devis, bons de livraison, catégories) ignore accents et majuscules. Le code-barres et la
  référence restent à l'égalité stricte. Le tri en mémoire de `/inventory/stock` plie de
  même (`search.fold_text`, testé lettre à lettre contre la table de la révision).
- **Écran** : barre « Chercher un article » (nom, référence ou code-barres) au-dessus de la
  liste, recherche du serveur par pages de 50 (« Voir plus »), liste précédente gardée
  pendant le chargement ; bouton « Scanner » (le composant du prompt 33). Un code scanné ou
  tapé à la douchette (Entrée) passe d'abord par la recherche exacte
  `/inventory/products/by-barcode/{code}` ; sinon la recherche ordinaire, et un seul
  résultat est choisi. L'article choisi garde sa place à droite et le curseur va sur la
  quantité. Aucun résultat : « Aucun article ne correspond » et « Créer l'article »
  (droit de création seulement).
- `?product=` et `?place=reserve` inchangés ; l'article choisi reste affiché même s'il sort
  de la liste filtrée. Le brouillon (ADR 0101) garde la recherche.
- La livraison (`/inventory/receive`) avait déjà sa recherche, son scan et la douchette :
  elle gagne seulement la recherche sans accent du serveur.

### Conséquences
- Tests : `test_fold_text_search.py` (fonction en base, articles et stock, clients,
  fournisseurs, nom exact en tête), `test_units.py` (pliage Python = table SQL),
  `stock-correction.test.tsx` (recherche du serveur, douchette, code-barres exact, aucun
  résultat, `?product=`, dépôt), e2e `correction-recherche.spec.ts` (360 px, axe).

## P — Panier : croix, corbeille, « Annuler », barre du téléphone

### Contexte
Une ligne ne se retirait qu'en descendant sa quantité à zéro, et le panier ne se vidait
pas d'un geste. Sur téléphone, le panier est sous la grille : on ne voyait ni le nombre
d'articles ni le total en choisissant.

### Décision
- **Croix « Retirer »** au bout de la rangée du prix de chaque ligne (nom accessible
  « Retirer <article> ») : la première rangée (moins, quantité, plus, total) est pleine à
  360 px. Elle appelle `DELETE /sales/{id}/items/{item_id}` (inchangé).
- **« Vider le panier »** en haut du panier dès qu'il y a une ligne :
  `DELETE /api/v1/sales/{id}/items` (`sales:update`, brouillon seulement, clé
  d'idempotence obligatoire), une requête, une transaction. Le client, « Avec TVA » et la
  date restent. La réponse rend les lignes retirées telles qu'elles étaient
  (`SaleItemsCleared`).
- **« Annuler » : suppression tout de suite, puis recréation.**
  `POST /api/v1/sales/{id}/items/restore` (`sales:update`, clé d'idempotence) reçoit les
  lignes retirées : article, quantité, prix appliqué, motif, remise et `created_at`
  d'origine (rendu désormais par `SaleItemRead`, champ ajouté). Le serveur relit le prix
  de la fiche, le taux et « Avec TVA », comme à l'ajout ; le motif n'est gardé que si le
  prix diffère de la fiche ; `created_at` est repris, borné entre la création du
  brouillon et maintenant (422 sinon) : la ligne revient **à son rang**. Les règles de
  l'ajout s'appliquent : article vendable, unité (bloc N), stock de la boutique
  (ADR 0109). Une ligne que le stock ne permet plus est rendue dans `refused` avec le
  message habituel (« Il n'en reste que 1 sac. ») ; les autres reviennent. Une ligne déjà
  revenue (même article, même rang) ⇒ 409 `restore_already_done` : un second « Annuler »
  ne double rien, et la même clé rejoue la même réponse.
  - Écarté : la suppression différée à l'écran (un onglet fermé pendant les 6 s laissait
    la ligne en base sans le dire) et une colonne « retirée » sur `sale_items` (la table
    n'en a pas, ADR 0020).
  - Les lignes de vente n'ont pas de lieu : la vente part toujours de la boutique
    (ADR 0148). « Annuler » n'a donc pas de lieu à remettre.
- **Message** : un seul composant, `lib/undo-toast.ts` (sonner, 6 s, identifiant commun :
  un nouveau message remplace le précédent, dont la suppression reste faite). Pas de
  fenêtre « Êtes-vous sûr ? ». « Annuler » ne joue qu'une fois.
- « Encaisser » attend : la restauration est une mutation de la famille `sale-editor`,
  qui rend le bouton inactif (`busy`) jusqu'à la fin.
- **Barre du téléphone** (`app/(app)/sales/cart-bar.tsx`) sous 768 px, dès le premier
  article : « 3 articles · 12 500 F · Voir le panier » (nombre de lignes, total du
  serveur), au-dessus de la barre basse et de sa zone sûre ; masquée dès que le panier est
  à l'écran (IntersectionObserver), donc jamais sur « Encaisser » ; un espace réservé au
  bas de la page garde la grille dégagée. Région « Panier » sans `aria-live`. Un toucher
  fait défiler jusqu'au panier et y met le focus.
- « Corriger une vente » et les ventes mixtes : inchangées.

### Conséquences
- Tests : `test_cart_clear_restore.py` (vider garde la vente, tout revient dans l'ordre,
  une ligne revient à sa place, rupture entre-temps, idempotence, double « Annuler »,
  brouillon et clé exigés, date forgée, comptable refusé, autre entreprise en 404),
  Vitest (`ticket-line`, `cart-bar`, `undo-toast`), e2e `panier.spec.ts` (360 px, axe).

### Retouches du 19 décembre 2026 (demande du propriétaire, avant la fusion)
- La croix de chaque ligne et la corbeille du panier n'ont plus de texte : l'icône seule,
  48 × 48 px, nom accessible (« Retirer <article> », « Vider le panier ») et bulle au
  survol (`title`) du même texte. Le message « Panier vidé · Annuler » ne change pas.
- « Faire une remise » devient « Remise » (le seul endroit de la caisse qui le disait) ;
  le champ ouvert, « Remise de … » et les autres textes de la remise ne changent pas.
- Case de la vente et du devis : « Avec TVA » seul, sans la phrase d'explication
  (`WithVatToggle`, `app/(app)/sales/cart-controls.tsx`, partagé par les deux écrans) ; le
  récapitulatif HT, TVA, TTC reste affiché, le nom accessible reste « Avec TVA ».
- Tests : `cart-controls.test.tsx` (corbeille, case), `ticket-line.test.tsx` (croix sans
  texte, « Remise »), e2e `panier.spec.ts`.

## B — « Les plus vendus » : retiré

Bloc B retiré à la demande du propriétaire le 19 décembre 2026. Les PR n'étaient pas
poussées : la branche `feat/retouches-b-plus-vendus` est supprimée, R, E et Z sont
rebasées sur P. Rien n'en reste : ni la rangée de « Vendre » (la grille redevient celle
d'avant), ni `GET /sales/top-products`, ni le `product_id` répété sur `/products`, ni
son cache, ni ses tests. Ordre de fusion : N → F → S → P → R → E → Z.

## R — Une recherche dans chaque longue liste

### Inventaire des listes de choix (18 décembre 2026)

| Écran | Liste | Peut dépasser 10 ? | Avant | Après |
|---|---|---|---|---|
| Vendre, Devis | Client | oui | `CustomerPicker` : recherche du serveur, récents, « Nouveau client », dette | inchangé (comportement propre : récents, création, dette) ; recherche sans accent par la révision 0061 |
| Vendre | Article | oui | recherche du serveur + grille | inchangé ; sans accent |
| Vendre, Stock | Catégorie (filtre) | oui | puces | `CategoryFilter` (bloc F), recherche dès 8 |
| Encaisser | Factures d'un client | oui | cases à cocher (`InvoicePicker`) | inchangé : on coche plusieurs lignes, ce n'est pas un choix dans une liste |
| Encaisser, Payer, Vendre | Moyen de paiement | non (6) | puces / liste native | inchangé |
| Livraison | Fournisseur | oui | puces (100 premiers) | **`SearchList`** au-delà de 10, recherche du serveur ; le choix reste en puce, « Nouveau fournisseur » aussi |
| Livraison, Devis, Transfert, Corriger le stock | Article | oui | recherche + scan | inchangé (recherche du serveur, sans accent) ; « Corriger le stock » au bloc S |
| Retour | Lignes de la vente | rarement | cases | inchangé (lignes d'une vente, cochées) |
| Nouvel article | Catégorie | oui | puces | **`SearchList`** au-delà de 10, la catégorie choisie reste en puce |
| Fiche article | Catégorie | oui | menu déroulant | **`SearchList`** au-delà de 10, menu en dessous |
| Fiche article | Unité | non (11) | menu déroulant | inchangé (liste fixe) |
| Dette fournisseur | Fournisseur | oui | `SearchCombobox` | **`SearchList`** (même comportement) |
| Journal du stock | Article (filtre) | oui | `SearchCombobox` | **`SearchList`** |
| Ajustement (journal) | Article | oui | `SearchCombobox` | **`SearchList`** ; type de mouvement : liste fixe, inchangée |
| Historique | Personne | selon l'offre | menu déroulant | **`SearchList`** au-delà de 10 personnes, « Tout le monde » pour enlever le filtre |
| Période | Période | non | menu | inchangé |
| Droits | Rôles | non (3 + sur mesure) | onglets | inchangé |

### Décision
- Un seul composant : `components/kit/search-list.tsx` (`SearchList`, seuil `LONG_LIST`
  = 10). Liste chargée (`items` + `itemText`) filtrée à l'écran par `matchesText`
  (`lib/fold-text.ts`, sans accent ni majuscule) ; liste paginée (`search` + `queryKey`)
  cherchée sur le serveur. Motif ARIA combobox + listbox, nom accessible obligatoire,
  flèches, Début, Fin, Entrée, Échap, « Aucun résultat. » (option inactive, comme le
  chargement : une listbox ne contient que des options), lignes de 48 px, choix en cours
  coché. Deux présentations : en ligne (toujours visible) ou surgissante.
- `components/search-combobox.tsx` est retiré : ses trois écrans passent sur `SearchList`,
  même comportement (recherche du serveur, liste surgissante).
- Les listes à comportement propre (client de la vente, factures, lignes d'un retour) le
  gardent : la règle « même comportement » du prompt ne s'y applique pas.

### Conséquences
- Tests : `search-list.test.tsx` (accents, aucun résultat, clavier, Échap, choix marqué,
  serveur), e2e `recherche-listes.spec.ts` (fournisseur de la livraison et catégorie de
  « Nouvel article » au-delà de 10, 360 px, axe).

## E — « Annuler » après une suppression

### Inventaire des suppressions (18 décembre 2026)

| Écran | Geste | Confirmation avant | Après ce lot |
|---|---|---|---|
| Vendre | retirer une ligne, vider le panier | aucune | « Annuler » 6 s (bloc P, `items/restore`) |
| Livraison en cours | retirer une ligne (croix) | aucune | « Annuler » 6 s, ligne remise à sa place avec quantité et prix (état de l'écran) |
| Devis en cours | retirer une ligne (corbeille) | aucune | « Annuler » 6 s, ligne remise à sa place (état de l'écran) |
| Retour en cours | — | — | aucune ligne ne se retire : la quantité rendue se met à 0 ; inchangé |
| Catégories | supprimer une catégorie vide | fenêtre « Supprimer la catégorie ? » | **sans fenêtre**, « Annuler » 6 s (`POST /categories/{id}/restore`) ; une catégorie avec des articles ou des sous-catégories reste non supprimable (bouton inactif) |
| Clients, fournisseurs | — | — | aucun écran ne les supprime ; `DELETE` existe côté serveur, et `POST /{customers,suppliers}/{id}/restore` l'accompagne pour un écran futur |
| Fiche article | supprimer l'article | fenêtre, refus si du stock reste (`CG004`) | inchangé : l'article porte un historique de ventes et de stock |
| Fiche article, Réglages | retirer la photo, le logo | aucune | inchangé (le fichier est effacé chez l'hébergeur, rien à remettre exactement) |
| Personnes | retirer un rôle, couper l'accès | fenêtre | inchangé (droits, ADR 0099) |
| Caisse | annuler un encaissement | fenêtre + raison | inchangé (argent) |
| Ventes | annuler, corriger une vente | fenêtre + motif | inchangé (argent, historique) |
| Dettes | abandonner une dette | fenêtre + motif | inchangé (argent) |
| Stock | annuler un mouvement manuel | fenêtre | inchangé (historique) |

### Décision
- Un seul message : `lib/undo-toast.ts` (`showUndo`, identifiant `coges-undo`, 6 s, joué
  une fois), pour le panier et pour ces écrans ; un nouveau message remplace le précédent,
  la suppression d'avant reste faite. `insertAt` remet une ligne tenue à l'écran à sa place.
- Serveur : `POST /api/v1/{categories,customers,suppliers}/{id}/restore`, même droit que
  la suppression (`*:delete`), `deleted_at` remis à `NULL` sous verrou, audit critique
  (`update` avec `restored: true`, phrase « a remis une catégorie « Épices » » dans
  l'historique). Déjà vivante : rendue telle quelle (second appui, sans audit). Plus de
  10 minutes après la suppression (`app/core/restore.py`, heure réelle comme la
  suppression) : 409 `restore_window_closed`. Nom (catégorie) ou code (client,
  fournisseur) repris entre-temps : l'index unique des lignes vivantes refuse, 409
  `restore_conflict`, rien n'est remis. Sous-catégorie dont la catégorie au-dessus a été
  supprimée : 409 `category_parent_deleted`. Autre entreprise : 404.
- Ce qui touche l'argent ou l'historique garde sa fenêtre et son motif ; aucune règle ne
  change.

### Conséquences
- Tests : `test_restore_deleted.py` (remise et phrase du journal, second appui, 10 minutes,
  nom et code repris, catégorie au-dessus, même droit, autre entreprise), registres
  (échec au COMMIT, routes croisées), Vitest (`categories-view`, `delivery-form`,
  `undo-toast`), e2e `annuler-suppression.spec.ts` (catégorie annulée puis supprimée pour
  de bon après rechargement, ligne de livraison, 360 px, axe).

## Z — Fin du lot

### Corrections trouvées par les parcours de bout en bout
- **Rangée de puces gardée entière (R).** Au-delà de 10 fournisseurs ou catégories, la
  première version ne gardait que la puce choisie sous la recherche : un appui de plus pour
  le cas courant. Le prompt demande une recherche « en haut » de la liste : la rangée reste
  entière, et `SearchList` (`resultsWhileTyping`) n'affiche ses résultats que pendant la
  frappe (livraison, « Nouvel article »). Fiche article et historique gardent la liste en
  ligne, à la place du menu déroulant.
- **« Épuisés » puis une catégorie (F).** Deux changements de filtre rapprochés se
  perdaient : `router.replace` n'est rendu qu'au rendu suivant. `useTableParams` part de
  l'adresse déjà demandée (`pending`), et la liste du stock n'envoie que le filtre changé
  (l'ancien `?filter=<catégorie>` passe encore dans `category`).
- **Message « Annuler » lisible (P, E).** Le vert de `richColors` (« succès ») n'atteint
  pas 4,5:1 sur « Panier vidé » (axe) : `showUndo` passe au style neutre de sonner (fond et
  texte du thème). Les autres messages de succès sont inchangés (constat déjà connu,
  hors de ce lot).
- **Parcours indépendants de l'ordre.** « Nouvelle vente » reprend le brouillon du jour :
  `startWithEmptyCart` (fixtures e2e) vide le panier avant `panier` et `unites`. La
  recherche du serveur est approchée (trigrammes) : « Aucun résultat » se vérifie avec un
  mot sans rien en commun, et « Chargement… » (option inactive) n'est jamais compté comme
  un résultat.

### Compléments du 19 décembre 2026 (avant la fusion)
- **L'unité sur le ticket, la facture et le devis**, sauf la pièce : « 12,5 m² », « 3
  seaux », « 2 kg », à l'écran et dans les PDF (amendement de l'ADR 0112).
- **Test TVA instable : la cause.** `tva-client-entreprise` ouvrait « Nouvelle vente » sans
  vider le panier : le brouillon du jour que `panier` laissait (trois lignes) s'ajoutait à
  la vente, et le total HT valait 26 700 F au lieu de 10 000 F. Seul, le test passait
  toujours. Chaque parcours prépare et rend maintenant ses données : `startWithEmptyCart`
  vide les brouillons **par l'API** puis attend le panier vide à l'écran (plus de
  `networkidle` ni de `isVisible()` qui courait avec le chargement du brouillon), le
  parcours TVA s'en sert, `panier` et `tva-client-entreprise` vident leurs brouillons après
  eux (`afterEach`). Le mode TVA reste posé puis remis par le parcours TVA seul.
- **Barre du panier.** Le parcours `panier` comptait sur la rangée « Les plus vendus » pour
  pousser le panier sous l'écran ; sans elle, le panier était visible et la barre cachée,
  comme voulu. Le parcours crée ses propres articles (13 au même marqueur) pour que la
  grille pousse le panier sous l'écran, quel que soit le catalogue.
- **Fiche client ouverte juste après une recherche.** Les listes (clients et fournisseurs,
  articles, ventes, devis, dépôt) recopiaient la recherche dans l'adresse dès que
  l'adresse et le champ différaient. En touchant un résultat juste après la frappe,
  l'adresse perdait `search` avant que la liste ne disparaisse, et la liste la remettait :
  retour à la liste au lieu de la fiche (vu par le parcours `customers`, défaut antérieur
  au lot). `useSearchText` (`hooks/use-search-text.ts`), commun aux cinq listes, ne recopie
  que quand le texte tapé change.
- **Accueil par rôle sur une boutique neuve.** Le parcours cherchait « On vous doit » comme
  une sous-chaîne ; sur une base neuve, les « Premiers pas » disent « suivre ce qu'on vous
  doit » : le parcours échouait tant qu'aucun autre n'avait créé d'article. Libellés
  exacts.
- **Vente reprise au retour par « Vendre ».** Après un premier article (brouillon créé),
  aller ailleurs puis revenir par « Vendre » remontait l'écran avec la liste des
  brouillons gardée en cache, qui disait encore « aucun » : panier neuf, vente en cours
  perdue de vue (vu une fois sur cinq par le parcours `drafts`). `useTodayDraft`
  (`hooks/use-today-draft.ts`) ne décide que sur une réponse lue après l'ouverture de
  l'écran.

### Vérifications
- Suite backend complète sur le haut de la pile : seuls les 5 échecs connus dus au `.env`
  du poste (mailer, photos, notifications, deux tâches planifiées), aussi sur `main`.
- `make lint`, `make front-check` (882 Vitest et plus), `make admin-check` (112 Vitest).
- E2e des écrans touchés (`unites`, `filtres-stock`, `correction-recherche`, `panier`,
  `recherche-listes`, `annuler-suppression`, `products`), 360 px et axe.
- `make maquette-check` : 41/41 ; écarts de l'écran 02 (catégorie, panier)
  notés dans `docs/design/maquette-v2/ecarts.md`.
- Axe sur les écrans de référence, en clair et en sombre (`e2e/a11y.spec.ts`) : aucune
  violation.
