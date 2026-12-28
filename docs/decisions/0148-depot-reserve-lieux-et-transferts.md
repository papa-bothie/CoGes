# 0148 — Le dépôt-réserve : un Magasin, une Réserve, et le transfert entre les deux

- **Date** : 2026-12-16
- **Phase** : prompt 49, lot F1 (modèle et transferts) ; F2 (écrans) et F3 (rapports) à suivre
- **Statut** : acceptée ; amende 0004/0012 (stock et CMP), 0109 (article épuisé), 0132
  (droits par offre : `stock_locations` protège enfin quelque chose)
- **Décideur** : le propriétaire (sept décisions du 16 décembre 2026, dans le prompt) ;
  l'utilisateur pour la forme du transfert, l'événement et la date (via AskUserQuestion)

## Contexte

Un seul stock par article (`product_stock`), tenu par la base à l'insertion d'un mouvement
(`t20_inv_apply`). Les boutiques Business rangent une partie de leur marchandise dans une
réserve et vendent depuis le magasin. Décisions du propriétaire, à ne pas rouvrir :

1. deux lieux seulement, le Magasin et une Réserve, le modèle restant ouvert à d'autres ;
2. on vend depuis le Magasin ; s'il manque et que la Réserve en a, la vente est bloquée et
   CoGes propose le transfert ;
3. à chaque livraison fournisseur, on choisit le lieu ;
4. deux seuils : le seuil actuel sur le total (« À commander »), un seuil Magasin facultatif
   (« À sortir de la réserve ») ;
5. transférer : le gérant, et qui il veut (nouvelle ligne de la grille) ;
6. une boutique repassée de Business à Pro garde sa Réserve et ne peut que la vider vers le
   Magasin ; rien n'est perdu, rien ne bouge tout seul ;
7. rapports par lieu (lot F3).

Un dépôt-réserve n'est pas une seconde boutique : ni caisse, ni ventes, ni vendeurs propres.

## Options envisagées

Forme du transfert :
1. **Une paire de mouvements liés (retenue)** : `transfer_out` (−N au départ) et
   `transfer_in` (+N à l'arrivée), rattachés à une ligne de `stock_transfer_lines`. Leur
   somme vaut zéro : le total, le coût moyen, la valeur, le stock du soir rejoué
   (ADR 0033) et tous les lecteurs du journal restent justes. Le journal reste la seule
   source, et le recalcul retrouve chaque lieu.
2. Une table de transferts hors du journal : le stock par lieu se reconstruirait depuis deux
   sources.
3. Un seul mouvement à deux lieux : contre `qty_delta <> 0` et l'idée « un mouvement = un
   lieu ».

Événement : **`stock.updated` réutilisé (retenu)**, un par article transféré, avec
`transfer: true` dans le corps (l'abonné des alertes « à commander » l'ignore : le total n'a
pas bougé) ; plutôt qu'un douzième type d'événement que rien ne consommerait.

Date : **toujours l'instant (retenu)** ; un transfert antidaté glissé avant une vente
pourrait faire passer un lieu sous zéro dans le passé reconstitué.

Création du Magasin d'une entreprise nouvelle : **trigger `companies_create_store`
(retenu)**, comme l'essai de l'ADR 0091, plutôt qu'un appel Python à côté de
`create_system_roles`. Un seul chemin quelle que soit la porte (ligne de commande,
inscription, harnais de tests qui insèrent l'entreprise en SQL).

## Décision

Révision 0058 (ajouts seuls, ADR 0083) :

- **`stock_locations`** (RLS FORCE, FK composites) : `name`, `kind` (`store`, `reserve`),
  `is_active`. Un Magasin par entreprise, toujours actif (index partiel unique + CHECK), au
  plus une Réserve active (index partiel unique : le retirer suffira à en ouvrir d'autres).
  Un lieu ne change ni d'entreprise ni de nature ; un lieu garni ne se ferme pas (`CG071`).
- **`product_location_stock`** (RLS FORCE) : quantité par article et par lieu, ≥ 0, FK vers
  `product_stock`. Projection : seul `t20_inv_apply` l'écrit, sous le **même** verrou
  (article d'abord, puis lieu). `product_stock` reste le **total** : quantité, **un seul
  coût moyen par article pour toute la boutique**, valeur. Un transfert ne change ni le
  total, ni le coût moyen, ni la valeur : il est timbré au coût moyen du moment (et à sa
  marque « inconnu », ADR 0138), et `rebuild_product_stock` le saute pour le CMP.
- **`inventory_movements.location_id`** NOT NULL : le Magasin pour tout l'historique. Sans
  lieu (l'ancien code), le trigger y met le Magasin, avant la vérification NOT NULL. Un
  inverse reprend le lieu de son origine (`t10_inv_check_reversal`) : annuler ou corriger
  une vente rend la marchandise au lieu d'où elle est sortie. Un transfert ne s'annule
  pas (`CG072`) : on fait le transfert inverse.
- **Contrôles en base** : chaque moitié est comparée à sa ligne (produit, lieu, quantité ;
  `CG072`), l'index `inv_transfer_pair_uq` n'en admet qu'une de chaque type, un trigger
  différé exige la paire complète au COMMIT. Un lieu ne descend jamais sous zéro (`CG070`),
  même hors transfert. `stock_transfers` et leurs lignes sont append-only.
- **Recalcul** : `rebuild_product_stock` rend aussi `location_ecart` et réaligne les lieux ;
  la tâche de nuit audite tout écart. `value_unknown_cost` timbre les transferts au coût
  rejoué.
- **`products.store_reorder_point`** : seuil Magasin facultatif (alertes en F2).
- **Droit `inventory:transfer`** (verbe `transfer`), donné au gérant de chaque entreprise
  (audit critique par rôle) ; ligne « Transférer entre le magasin et la réserve » de la
  grille, que le gérant peut cocher pour d'autres rôles.

Règles des mouvements (`inventory/service.py`) :

| Mouvement | Lieu |
|---|---|
| Vente (`record_sale_out`, et `assert_available` au panier) | Magasin, toujours |
| Annulation, correction d'une vente | le lieu de la sortie (le Magasin) |
| Retour client | Magasin |
| Livraison fournisseur, stock d'ouverture | `location_id` de la requête, Magasin s'il manque |
| Retour fournisseur, correction (`adjustment`, `loss`) | `location_id`, Magasin par défaut |
| Import (stock initial) | Magasin |

Vente : le Magasin doit suffire. Sinon le refus de l'ADR 0109 (`insufficient_stock`, 409)
gagne `details.in_reserve` dès qu'une Réserve existe, et ses mots changent : « Il n'en reste
plus au magasin. 12 sacs dans la réserve. ». Sans Réserve : rien ne change.

Offre (`stock_locations`, Business) : exigée pour **activer** la Réserve
(`POST /inventory/locations/reserve`, gérant : `company:update`) et pour **tout mouvement
qui touche la Réserve**, sauf le transfert Réserve → Magasin, toujours permis. Une boutique
repassée sur Pro garde sa Réserve, ne peut que la vider ; rien n'est déplacé tout seul. Le
contrôle lit `current_plan()` : même comportement sur site, selon l'offre de la licence
(ADR 0125).

API : `GET /inventory/locations` (avec `product_count`), `POST /inventory/locations/reserve`
(201, ou 200 si déjà active), `POST /inventory/transfers` (`inventory:transfer`,
`Idempotency-Key` obligatoire ; 409 `insufficient_stock_at_location`, rien d'écrit),
`GET /inventory/transfers` (historique). `StockLine.locations` (quantité par lieu, Magasin
d'abord) et `store_reorder_point`, `location_id` sur les mouvements et les livraisons :
ajouts seulement.

## Conséquences

- Une boutique sans Réserve (toute boutique Pro, toute Business qui ne l'a pas activée) se
  comporte exactement comme avant : la suite existante passe sans changement.
- Invariants (`tests/helpers/invariants.py`) : somme des lieux = total, chaque lieu = somme
  de ses mouvements, aucun lieu négatif, chaque ligne de transfert a ses deux moitiés.
- Descente : les transferts quittent le journal (somme nulle, totaux inchangés), les valeurs
  de l'ENUM restent (comme la révision 0008).
- Hors lot : l'inventaire physique (lot E, qui comptera lieu par lieu), plus d'une Réserve,
  une seconde boutique, les transferts entre boutiques.

## Complément F2 : les écrans (2026-12-16)

Décisions du propriétaire (questions de F2) :

1. **Sans seuil magasin**, l'alerte part quand le Magasin tombe à 0 et que la Réserve en a :
   sinon la vente se bloque sans prévenir (« épuisé » ne part pas, le total n'est pas à 0).
2. **Activation** dans Réglages → Boutique (bloc « Réserve », ancre `#reserve`), et une carte
   sur l'écran Stock qui y mène tant que la Réserve n'est pas activée.
3. **Filtres du Stock** « Magasin » et « Réserve » : seulement les articles présents dans le
   lieu (`GET /inventory/stock?location=store|reserve`, 422 pour une autre valeur, liste vide
   pour une boutique sans ce lieu).
4. **Vendre** : « Transférer N et continuer » seulement si la Réserve couvre tout le manque
   (N = demandé − Magasin) ; sinon le message seul. On ne déplace jamais de stock pour une
   vente qui resterait bloquée.

Serveur (révision 0059) :

- Type de notification `stock_to_move` (CHECK élargi ; la descente efface ces alertes),
  adressé à `inventory:transfer`, texte de téléphone sans montant (ADR 0120), lien
  `/inventory/transfer?product=…`. `stock.updated` gagne `store_qty`, `reserve_qty`,
  `below_store_point` quand une Réserve existe (même fermée) ; le worker en tire l'alerte,
  dédoublonnée comme les autres (`notify()`). Un transfert ne déclenche jamais
  `stock_low`/`stock_out`, mais peut déclencher `stock_to_move`.
- `GET /inventory/transfers` nomme l'auteur (`created_by_name`), l'article et son unité.

Écrans : `useStockPlaces()` (lieux sous la clé du stock + offre de `/auth/me`), `lib/locations.ts`
(quantité par lieu, aperçu d'un transfert, offre de la vente lue dans le refus du serveur,
dernier lieu de livraison dans le navigateur). Une boutique sans Réserve ne voit rien de
nouveau et n'envoie aucun `location_id`. Le panier de la vente compte le Magasin seul quand
une Réserve existe ; la grille garde le total (la tuile reste touchable, le serveur refuse et
propose le transfert). Brouillons : `transfer` (nouveau), `delivery` et `stock-correction`
gagnent `place`, `product-edit` passe en version 3 (`store_reorder_point`).

e2e (`e2e/depot-reserve.spec.ts`) sur deux boutiques Business à part (`depot-e2e`,
`depot-pro-e2e`) et la boutique Pro `offres-e2e` ; `e2e.sh system plan <code> <offre>`, et
`e2e.sh system reserve-off <code>` au début du parcours d'activation : ce qui reste en Réserve
revient au Magasin par un vrai transfert (service, triggers, audit), puis la Réserve vide est
fermée, sans rien effacer du journal. Les cinq parcours passent ainsi dans n'importe quel ordre
et sur une base déjà servie. L'historique des transferts montre un article par ligne (un
transfert de plusieurs articles débordait à 360 px : `numeric` interdit le retour à la
ligne). L'alerte
elle-même n'a pas de parcours e2e (l'API des parcours tourne sans worker) : elle est prouvée
par la suite backend (`test_stock_locations_screens.py`) et par Vitest (lien et action).

## Amendement du propriétaire (2026-12-17), dans F2

Ajout seulement ; les décisions ci-dessus restent vraies sous leurs anciens noms.

1. **Mots affichés** : « En boutique » / « Au dépôt » (« Boutique » et « Dépôt » seuls
   seulement côte à côte, sens d'un transfert et pastilles) ; réglage « Activer le dépôt »,
   alerte « À sortir du dépôt », « Seuil en boutique », refus de vente « Il n'en reste plus
   en boutique. 12 sacs au dépôt. ». Les codes (`store`, `reserve`), les tables, les routes,
   le nom rangé en base (`stock_locations.name`, jamais affiché : l'écran dit le lieu par son
   `kind`) et les ADR ne changent pas. Deux tests l'imposent :
   `frontend/lib/depot-vocabulary.test.ts` (libellés et chaînes des écrans) et
   `backend/tests/unit/test_depot_vocabulary.py` (chaînes du serveur hors docstrings), avec
   leurs exceptions commentées (« réserves » d'un bon de livraison, « magasin
   d'applications »). `FEATURE_LABELS.physical_inventory` devient « Inventaire du stock
   (bientôt) ».
2. **La vue d'un lieu** (point 4) : `GET /inventory/stock?location=` rend `place_qty`,
   `place_status` (en boutique contre `store_reorder_point`, sinon `reorder_point` ; au dépôt,
   vide ou pas) et `place_level` (quantité du lieu sur le même plus haut des 90 jours) ;
   `status` filtre et trie sur le lieu ; `status` de la ligne garde l'état du total. Chaque
   ligne d'une boutique avec dépôt porte `to_move` (la règle de l'alerte). La vue « En
   boutique » liste aussi les articles vides en boutique que le dépôt garde (`to_move`),
   pour que la pastille de l'onglet et ses lignes « Sortir du dépôt » se correspondent ;
   « Au dépôt » ne liste que ce qu'il contient. `GET /inventory/stock/summary?location=`
   rend le résumé du lieu (`product_count`, `place_qty`, `stock_value` = quantité du lieu ×
   coût moyen, masquée comme la valeur totale, ADR 0137) ; sans `location`,
   `to_move_count` (`null` sans dépôt).
3. **Boutique Pro** (point 5) : bloc « Dépôt » des réglages avec le badge « Business » et
   « Passer à Business » vers « Mon abonnement » ; carte « Vous avez un dépôt ? » sur le
   Stock, gérant seulement, masquée 30 jours (`coges:depot-pro-card`, navigateur) ;
   `plan_feature_required` toujours dit « Disponible avec Business. » (`errorMessage`).
4. **Onglets** (point 6) : `StockPlaceTabs` (`role="tablist"`, flèches, Début, Fin,
   `aria-selected`, nom accessible avec le nombre d'articles et l'alerte), sous le titre,
   collée en haut ; boutique en couleur principale (jetons `ventes-*`), dépôt en teinte
   terre (jetons `stock-*`), toujours icône et mot ; le panneau contient l'en-tête du lieu,
   les raccourcis, la recherche, les puces et la liste. Choix dans l'adresse (`place`) et
   dans le navigateur (`coges:stock-place`). Sans dépôt actif : aucun onglet.

5. **Retouches après les captures** (propriétaire, 2026-12-17) : dans « En boutique », les
   articles `to_move` viennent en tête (le serveur les trie d'abord) sous le titre « À
   sortir du dépôt (N) » ; N est le nombre de la pastille tant que ni recherche ni puce ne
   restreint la liste. Dans la vue d'un lieu, la liste suit le bandeau : les grands
   raccourcis de « Tout » deviennent une rangée compacte sous la liste, le bandeau tient le
   résumé sur une ligne (« … · Valeur 21 600 F »), la recherche et les écarts se
   resserrent, les puces tiennent sur une rangée qui défile ; à 360 px, le nom du premier
   article se voit sans défiler (e2e). Avec un dépôt actif, la ligne sous le titre dit « Au
   total (boutique + dépôt) : 7 articles · 31 200 F » ; sans dépôt, rien ne change.

Tests : `test_stock_locations_screens.py` (vue d'un lieu, résumé, sans dépôt), Vitest de
l'écran Stock, du réglage et du vocabulaire, e2e `depot-reserve.spec.ts` (onglets à 360 px
en clair et en sombre avec axe et captures `docs/design/captures/prompt-49/`, réception
vue dans « Au dépôt », boutique Pro sans gêne, repassée sur Pro). Le nom des boutiques de
parcours devient « Parcours dépôt » (`e2e.sh`).

## Amendement du propriétaire (2026-12-17, fin) : une page Dépôt au lieu des onglets

Le point 7 du prompt **remplace les onglets (point 4 ci-dessus) et la vue d'un lieu « En
boutique » sur l'écran Stock (points 2 et 5 en partie)**. `StockPlaceTabs`, la clé
`coges:stock-place` et la rangée compacte de raccourcis sont retirés.

1. **L'écran Stock est la boutique** (boutique avec dépôt actif ; sans dépôt, l'écran
   d'avant F2) : étiquette « Boutique » à côté du titre, grandes cartes de raccourcis en
   haut, ligne « Au total (boutique + dépôt) ». La liste est `GET /inventory/stock?location=store`,
   qui rend désormais **tous les articles** (non suivis compris, `_in_place`) : chiffre
   principal « En boutique : 8 sacs », « + 30 au dépôt » en petit, état, barre et puces
   (résumé `?location=store`) lus sur la boutique, groupe « À sortir du dépôt (N) » en tête.
2. **La carte Dépôt** : sous « Nouvel article », au-dessus des raccourcis, la seule carte
   colorée de l'écran ; tout entière un lien vers `/inventory/depot` (« Dépôt : 3 articles,
   1 à sortir, ouvrir »), résumé `?location=reserve` (valeur masquée comme la valeur totale,
   ADR 0137) et `to_move_count`.
3. **Couleur du dépôt** : jetons dédiés `depot`, `sur-depot`, `depot-teinte`,
   `depot-encre`, `depot-anneau` (`globals.css`), un ambre à 41° de teinte contre 17° pour
   l'orange `stock` des boutons principaux ; texte sur fond plein 9:1 en clair, 8,5:1 en
   sombre ; encre 7:1 sur la carte. Réservés au dépôt : carte, page, « + N au dépôt »,
   fiche article (`PlaceFigures`), groupe « À sortir du dépôt », bandeau d'une boutique
   repassée sur Pro, icônes du dépôt. La boutique garde `ventes-*`.
4. **La page Dépôt** (`/inventory/depot`, `inventory:read`) : en-tête ambre (« ← Stock »,
   « Dépôt », résumé), « Transférer vers la boutique » en bouton principal, « Recevoir au
   dépôt » et « Corriger le dépôt » qui ouvrent la réception et la correction avec « Au
   dépôt » déjà choisi (`?place=reserve`) ; liste `?location=reserve` (seulement ce que
   contient le dépôt), « Au dépôt : 30 sacs » en grand et « En boutique : 8 » en vert,
   recherche, tri par quantité (défaut) ou par nom : nouveau paramètre `sort=qty|status`
   de `GET /inventory/stock` (`qty` : quantité du lieu dans sa vue, la plus grande
   d'abord). État vide « Le dépôt est vide » + « Recevoir au dépôt ». Repassée sur Pro : la
   page reste, seul le transfert est proposé, avec le bandeau. Place réservée pour
   « Exporter en PDF » (F3).
5. **Liens** : les écrans ouverts depuis le dépôt portent `?from=/inventory/depot`
   (ADR 0082, « ← Dépôt ») ; un transfert lancé de là revient à
   `/inventory/depot?transfert=ok` avec le message, les chiffres relus (clés du stock
   invalidées). La fiche article montre « En boutique 8 · Au dépôt 30 · Total 38 » avec
   icône et couleur de chaque lieu, et son retour suit `?from=`.

6. **Carte plus petite** (point 7.6, après les captures ; unités et valeur y reviennent,
   ADR 0155) : elle se place sur la ligne de
   « Nouvel article », à sa droite et de sa hauteur (60 px), à sa largeur naturelle (sous
   le bouton si la place manque, jamais pleine largeur) : icône carton, « Dépôt », « 2
   art. », et le nombre d'articles à sortir en pastille ronde, au style de la pastille des
   alertes (`aria-hidden`, le nom accessible dit tout). Unités et valeur ne sont plus que
   dans l'en-tête de la page Dépôt. Sur cette page, « Recevoir au dépôt » et « Corriger le
   dépôt » sont côte à côte, sur une ligne, du même style.

Tests : `test_stock_locations_screens.py` (la boutique liste tout, tri par quantité,
`sort` refusé hors liste), Vitest de l'écran Stock, de la page Dépôt, du transfert (retour
au dépôt), de la livraison et de la correction préréglées ; e2e `depot-reserve.spec.ts` à
360 px en clair et en sombre avec axe : Stock → carte Dépôt → page Dépôt → Transférer vers
la boutique → retour, chiffres à jour ; captures `stock-boutique`, `stock-boutique-liste`, `page-depot`,
`page-depot-vide`, `fiche-article-lieux`, `stock-pro`.

## Complément F3 (2026-12-17)
Les rapports et la saisie par lieu sont décidés par l'ADR 0149 : états du stock par lieu
(PDF et Excel), historique des transferts exporté, « Où ranger ce stock ? » dans « Nouvel
article », colonne « Lieu » de l'import, doublons signalés avant d'enregistrer (toutes les
offres). Le bloc « Pour votre comptable » de la page Dépôt occupe la place réservée.
