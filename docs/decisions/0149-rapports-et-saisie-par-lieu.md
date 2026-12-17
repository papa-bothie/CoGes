# 0149 — Rapports et saisie par lieu (dépôt-réserve, F3)

- **Date** : 2026-12-17
- **Phase** : prompt 49, lot F3 (« Rapports et saisie par lieu », amendement du 17 décembre, point 2)
- **Statut** : acceptée
- **Décideur** : utilisateur (via AskUserQuestion, 17 décembre 2026) ; le reste est tranché par le prompt et l'ADR 0148

## Contexte
F1 a donné au stock deux lieux, la boutique et le dépôt, avec un seul coût moyen par article
(ADR 0148). F2 les a montrés à l'écran. Il restait à :
- faire l'état du stock (ADR 0114) pour un lieu ou pour les deux, en PDF et en Excel ;
- exporter l'historique des transferts ;
- ranger au dépôt le stock de départ d'un nouvel article ou d'un import ;
- éviter les doublons à la création d'un article, pour toutes les offres.

Quatre points n'étaient pas tranchés : la façon de servir l'Excel, la règle du « nom très
proche », l'endroit des exports de transferts et leurs droits.

## Options envisagées
1. **Excel de l'état du stock téléchargé tout de suite (retenue)**, avec les droits du PDF.
   Autre option : par la file des exports, mais un état à l'instant n'y gagne rien.
2. **Doublon = même code-barres, ou même nom normalisé (retenue)** : sans majuscules, accents,
   espaces ni ponctuation. Autre option : ajouter les noms presque pareils (une lettre de
   différence). Elle attraperait plus de doublons, mais alerterait sur « Riz brisé 5 kg »
   contre « 25 kg », deux vrais articles.
3. **Export des transferts sur la page Dépôt et sur l'écran Transférer (retenue)**. Autre
   option : la page Dépôt seule.
4. **Droits des transferts exportés = ceux de l'état du stock (retenue)** : `inventory:read`
   et `analytics:export`. Autre option : `inventory:transfer`, mais le comptable n'aurait pas
   accès à l'historique.

## Décision

**État du stock par lieu.**
- `GET /analytics/stock/pdf?location=store|reserve|all` et `GET /analytics/stock/xlsx` (même
  paramètre, mêmes droits, 10 000 lignes au plus).
- `POST /exports/pdf` accepte `location` pour l'état du stock seulement (422 sinon). Il est
  gardé dans `export_files.params`, sans révision.
- Le titre dit le lieu : « État du stock en boutique », « … au dépôt », « …, boutique et
  dépôt ». Le nom du fichier aussi : `Stock-boutique-…`, `Stock-depot-…`,
  `Stock-boutique-et-depot-…`.
- Valeur d'un lieu = quantité du lieu × coût moyen de l'article, arrondie au franc près. Le
  total du document est celui de l'écran (`stock/summary?location=`). « Tout » a les colonnes
  En boutique, Au dépôt, Total, Coût moyen et Valeur.
- Sans `costs:read`, ni coût moyen ni valeur par article, seulement la valeur totale (ADR 0137).

**Boutique sans dépôt.**
- Sans paramètre, le document est celui d'avant : même titre, même nom de fichier.
- `store` rend ce même document.
- `reserve` et `all` répondent 409 `depot_not_active`.
- Une demande en file dont le dépôt a été fermé depuis échoue avec ce même message.

**Historique des transferts.**
- `GET /analytics/transfers/pdf` et `/xlsx?from=&to=` : jours du fuseau de la boutique, bornes
  comprises, 366 jours au plus, 5 000 transferts au plus (409 `too_many_transfers`).
- Une ligne par article transféré : date, heure, sens (« Du dépôt vers la boutique » ou
  l'inverse), article, quantité, qui, note. Aucun montant.
- Façade Inventory : `transfers_between`, `locations_by_id`.

**Nouvel article.**
- Avec un dépôt qui reçoit (Business et dépôt actif) et un stock de départ, l'écran demande
  « Où ranger ce stock ? En boutique / Au dépôt » et envoie `location_id`. Le serveur
  l'acceptait depuis F1. Les deux puces prennent l'icône et la couleur de leur lieu
  (`PlaceChip` : vert de la boutique, ambre `depot-*` du dépôt), jamais l'orange des
  boutons du Stock. Le même composant sert partout où l'on choisit un lieu : la livraison
  (« Où rangez-vous cette livraison ? ») et « Corriger le stock ». « Transférer » n'a pas de
  choix de lieu mais un sens qui s'inverse : le départ et l'arrivée y sont montrés par
  `PlaceTag` (icône et couleur du lieu), la phrase « Dépôt → Boutique » restant lue par les
  lecteurs d'écran.
- Créé depuis le scan d'une livraison, l'article naît à zéro et la livraison le range
  (ADR 0106) : la question de la livraison suffit.

**Import des articles.**
- Colonne facultative « Lieu » (alias « emplacement »). Écritures acceptées : boutique, en
  boutique, magasin ; dépôt, depot, au dépôt, réserve, reserve ; vide = en boutique.
- Autre texte : la ligne est refusée (`invalid_place`).
- « Dépôt » sans dépôt qui reçoit (offre Pro, import acquis compris, ou dépôt non activé) :
  la ligne est refusée (`depot_unavailable`), avec « … demande l'offre Business et un dépôt
  activé (Réglages → Boutique) ». Le refus tombe dès la vérification (`dry_run`), et rien
  n'est importé (tout ou rien, ADR 0041).
- La colonne figure au modèle et à l'export des articles **seulement** pour une boutique dont
  le dépôt reçoit. Une boutique Pro ne la voit pas, et l'import la lit quand même si un
  fichier la porte.

**Doublons.**
- `GET /inventory/products/lookalikes?name=&barcode=` (`inventory:read`, toutes les offres,
  5 au plus) : même code-barres d'abord, puis même `normalized_name`. La règle :
  `NFKD`, `casefold`, lettres et chiffres seulement, sans signe diacritique. Elle est comparée
  en Python sur les noms des articles vivants de la boutique, sans extension `unaccent`.
- Chaque article trouvé vient avec son stock par lieu.
- « Nouvel article » la consulte avant d'enregistrer : « Cet article existe déjà : Riz brisé
  25 kg (En boutique 8 · Au dépôt 30) ». Un article qui n'a rien au dépôt montre seulement
  « En boutique 8 », jamais « Au dépôt 0 ». Deux choix :
  - « Ajouter du stock à cet article » ouvre `/inventory/receive?product=&qty=&place=` :
    la livraison reprend la quantité de départ déjà tapée et le lieu choisi ;
  - « Créer quand même ».
- Un code-barres identique n'offre pas « Créer quand même » : le serveur le refuse toujours.
- Une panne de la vérification n'empêche jamais de créer.

## Conséquences
- Pas de révision de base. Nouvelles routes classées :
  - `READ_ROUTES`, avec une classe `XLSX` dont les cellules de A et de B sont comparées ;
  - le registre des champs de coût (`StockLine` inchangé).
- `analytics/spreadsheets.py` (pur) à côté de `documents.py`. `importers.headers_for` décide
  de la colonne « Lieu ».
- Front :
  - `StockExports` (choix Tout / En boutique / Au dépôt, PDF et Excel) dans « Pour votre
    comptable » du Stock et de la page Dépôt ;
  - `TransfersExport` (période) sur la page Dépôt et l'écran Transférer ;
  - `LookalikeWarning` dans « Nouvel article » ;
  - la phrase « Lieu » sur la carte d'import.
- Tests : `test_depot_reports.py` (PDF relus par pypdf, Excel par openpyxl, totaux = écran,
  comptable, boutique sans dépôt, file, transferts, droits, import, règle du nom, doublons,
  isolation), Vitest, e2e `depot-saisie.spec.ts` à 360 px avec axe.
- Repoussé : les doublons au scan d'une livraison (le code inconnu y est déjà vérifié par
  `by-barcode`) et les noms presque pareils.
