# Prompt 46 — Prix d'achat et gain réservés au gérant ; article enregistré sans prix d'achat

Branche de départ : `main` à jour. Deux corrections demandées par le propriétaire le 5 décembre 2026. Une PR par bloc, dans l'ordre G, P, A. Testé, fusionné et déployé avant le lot suivant.

Constat (lu dans le code le 5 décembre 2026) :
- La fiche d'un article (`frontend/app/(app)/products/[id]/product-detail-view.tsx`) calcule et affiche le **gain par pièce** (`gain = prix de vente − coût`) et le **prix d'achat** (« acheté … ») à toute personne qui ouvre la fiche, vendeur compris. Le calcul est fait dans le navigateur avec `avg_cost` (ligne de stock) ou `cost_price` (prix de l'article) : ces deux nombres sont **renvoyés par l'API** à qui lit les articles ou le stock (`ProductRead.cost_price`, `StockLine.avg_cost`, `ScannedProduct.avg_cost`, `MovementRead.unit_cost`…). Cacher l'affichage ne suffit donc pas.
- Un article se crée déjà sans prix d'achat **si son stock d'ouverture est 0**. Le prix d'achat est exigé dès qu'il y a une quantité : stock d'ouverture (ADR 0066), livraison (`DeliveryLineCreate.unit_cost`, écran qui refuse 0), scan d'un article inconnu (ADR 0106), entrée de stock (`MovementCreate` : « une entrée exige un coût unitaire »).

Décisions du propriétaire :
1. Le gain par pièce et le prix d'achat d'un article ne sont visibles que par le **gérant, sans exception** (même si le gérant donne « Voir l'argent » à un autre rôle). Les bénéfices globaux de l'écran Argent ne changent pas.
2. On peut enregistrer un article, son stock d'ouverture et une livraison **sans prix d'achat**. Le bénéfice manque tant que le prix n'est pas connu, puis **se rétablit**, ventes passées comprises, dès que le gérant renseigne le prix.

```
Prix d'achat réservé au gérant, prix d'achat facultatif (depuis main à jour). Règles
habituelles : ADR au prochain numéro libre, tests d'abord (rouge puis vert), aucun service
payant, ne jamais ouvrir ni commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en
français à la fin, questions ouvertes par AskUserQuestion. Migrations : ajouts seuls,
rétrocompatibles (ADR 0083). Une PR par bloc : G, P, A. Ne fusionne pas toi-même.

G. Le prix d'achat et le gain par article : gérant seulement
- Droit : un nouveau droit (par exemple `costs:read`) RÉSERVÉ au gérant, comme `users:*`,
  `roles:*`, `company:update`, `system:read` (ADR 0099) : dans aucune ligne de la grille
  « Qui peut faire quoi », refusé à tout rôle sur mesure (422), donné au rôle gérant de toutes
  les entreprises existantes par une migration de données auditée, et aux nouvelles par la
  matrice. Test-registre mis à jour.
- Inventaire d'abord : liste dans l'ADR CHAQUE route, champ et écran qui expose un coût ou
  une marge PAR ARTICLE : prix d'achat de l'article, coût moyen, coût d'un mouvement, coût
  d'une ligne de livraison, coût d'une ligne de vente, gain par pièce, valeur du stock par
  article, imports et exports (Excel, CSV, PDF), recherche, scan, historique d'un article,
  journal d'activité (diff qui contient un coût), notifications, aperçus « Conseils ».
- Côté SERVEUR (c'est la vraie protection) : sans `costs:read`, ces champs ne sont pas
  renvoyés (absents ou `null`, contrat OpenAPI régénéré), et les exports ou filtres qui en
  dépendent les omettent. Aucun calcul ne doit permettre de les retrouver (par exemple
  « valeur du stock » d'un seul article, tri par coût, filtre par marge).
- Côté ÉCRAN : fiche de l'article sans « gain par pièce » ni « acheté … » pour les autres
  rôles ; « Changer les prix » montre le prix de vente seul ; le formulaire de livraison et
  de nouvel article garde le champ « Prix d'achat » en SAISIE (celui qui réceptionne connaît
  la facture du fournisseur) mais ne préremplit jamais un coût existant et ne le réaffiche
  pas après l'enregistrement.
- À trancher avec moi AVANT de coder (AskUserQuestion, avec ta recommandation) : les
  documents destinés au comptable qui ont besoin d'un coût par article (état du stock en
  PDF : coût moyen et valeur par ligne ; marge par article dans Conseils ou Argent s'il y en
  a). Options : réservés au gérant aussi ; ou totaux seulement pour les autres (valeur
  totale du stock sans le détail par article).
- Écran Argent (bénéfices globaux, marge estimée du mois) : inchangé pour qui a déjà le
  droit aujourd'hui.
- Tests : pour gérant, comptable par défaut, vendeur, rôle sur mesure avec « Voir l'argent »,
  accès support (lecture seule) : chaque route de l'inventaire renvoie ou masque les champs
  comme prévu ; e2e de la fiche pour chaque rôle ; test qui échoue si une nouvelle route ou un
  nouveau champ de coût apparaît sans être classé (registre).

P. Enregistrer sans prix d'achat ; le bénéfice se rétablit quand le prix est renseigné
- Permis partout où le prix d'achat est aujourd'hui exigé : nouvel article avec stock
  d'ouverture, livraison (ligne par ligne), article créé depuis le scan, entrée de stock.
  Le champ devient « Prix d'achat (facultatif) » avec une aide : « Laissez vide si vous ne le
  connaissez pas : le bénéfice sera calculé quand le gérant l'aura renseigné. »
- Modèle (à justifier dans l'ADR, la plus petite modification sûre) : une entrée « coût
  inconnu » est marquée comme telle (jamais confondue avec un vrai coût de 0 F, qui reste
  possible pour un don ou un échantillon) ; la quantité en stock est TOUJOURS juste ; le
  coût moyen pondéré (ADR 0004, 0016, 0087) n'est jamais faussé par un coût inconnu.
  Explique le cas mixte (une partie du stock à coût connu, une partie inconnue).
- Ventes : une ligne vendue sur un stock à coût inconnu est marquée « coût inconnu ». Son
  bénéfice N'EST PAS compté comme si le coût valait 0 (jamais de bénéfice gonflé) : il est
  exclu des bénéfices et des marges, et les écrans qui affichent un bénéfice le disent
  (« Bénéfice incomplet : 3 articles sans prix d'achat »), avec un lien vers la liste.
  Retours d'une telle ligne : même marque.
- Le gérant renseigne le prix : « Renseigner le prix d'achat » sur la fiche (et une liste
  « À compléter » des articles sans prix d'achat, visible par le gérant seul, accessible
  depuis Stock et depuis l'avis « Bénéfice incomplet »). À la validation, en UNE transaction,
  sous les verrous habituels :
  * le stock à coût inconnu prend ce coût, et le coût moyen se recalcule ;
  * les lignes de vente passées marquées « coût inconnu » prennent ce coût : leur bénéfice
    réapparaît dans Argent, les rapports et les exports (décision : RÉTROACTIF) ;
  * trace complète : audit critique (article, prix renseigné, nombre de lignes et de
    mouvements valorisés, par qui), et un événement pour recalculer les agrégats
    (ADR 0032) ; aucune réécriture silencieuse ;
  * le recalcul de nuit du stock (`rebuild_product_stock`) donne exactement le même résultat
    (test) ;
  * droit : `costs:read` + le droit de changer les prix (gérant).
  Dis dans l'ADR ce qui change pour un PDF déjà exporté (il garde ses anciens chiffres) et
  ce qu'affiche un rapport d'une période passée après coup.
- Rien d'autre ne change : une entrée avec un prix d'achat connu se comporte exactement comme
  aujourd'hui (tests existants verts sans modification ; si l'un doit changer, justifie-le).
- Tests (rouge d'abord) : article créé avec stock et sans prix ; livraison mixte (une ligne
  avec prix, une sans) ; vente d'un article à coût inconnu (bénéfice exclu, avis affiché) ;
  prix renseigné ensuite (stock, coût moyen, lignes passées, bénéfice du jour et du mois
  rétablis, exports, recalcul de nuit identique) ; coût 0 volontaire distinct de
  « inconnu » ; stock mixte ; retour ; deux validations simultanées du prix (une seule
  passe, l'autre voit le prix déjà renseigné) ; isolation entre entreprises ; e2e du
  vendeur qui crée un article sans prix et du gérant qui le complète.

A. Fin du lot
Suite backend complète, ruff, mypy, make front-check, make maquette-check, e2e des écrans
touchés, tests de fuite inter-tenant, CI verte. ADR, CLAUDE.md §8. Liste dans le résumé ce
que le propriétaire vérifie après déploiement.
```

## Ce que le propriétaire fait lui-même

1. Répondre à la question de l'agent sur les documents du comptable qui contiennent un coût par article (état du stock en PDF).
2. Après le déploiement :
   - se connecter avec un compte **vendeur** : la fiche d'un article ne montre plus ni gain par pièce ni prix d'achat ;
   - créer un article **avec du stock et sans prix d'achat**, le vendre : le bénéfice du jour affiche « Bénéfice incomplet » ;
   - en **gérant**, renseigner le prix d'achat de cet article : le bénéfice de la vente précédente réapparaît dans Argent.
