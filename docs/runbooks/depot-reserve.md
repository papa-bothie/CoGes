# Le dépôt : l'activer, transférer, et ce que voit une boutique Pro

Pour l'équipe CoGes et le propriétaire. Référence : ADR 0148 (prompt 49, lot F).

> Lot F1 : le modèle et l'API. Lot F2 : les écrans, avec les mots et la page Dépôt de
> l'amendement du 17 décembre 2026. Les rapports et la saisie par lieu (F3) compléteront ce
> guide.

**Les mots affichés** : le lieu d'où l'on vend se dit **« En boutique »**, l'autre **« Au
dépôt »** ; « Boutique » et « Dépôt » seuls seulement côte à côte (sens d'un transfert :
« Dépôt → Boutique »). L'application ne dit plus « magasin » ni « réserve » (un test le
vérifie, côté écran et côté serveur). En interne, rien ne change : les codes `store` et
`reserve`, les tables, les routes (`/inventory/locations/reserve`) et les ADR gardent
« Magasin » et « Réserve ».

## Ce que c'est

Une boutique Business peut ranger son stock à deux endroits : **en boutique**, d'où l'on
vend, et **au dépôt**. Le total d'un article (quantité, coût moyen, valeur) ne change pas :
il est seulement réparti entre les deux. Un seul coût moyen par article pour toute la
boutique : un transfert ne change ni le total, ni le coût moyen, ni la valeur.

Ce n'est pas une seconde boutique : pas de caisse, de ventes ni de vendeurs propres.

## Après le déploiement de F1 : vérifier que rien n'a bougé

La révision 0058 range tout l'historique au Magasin. Avant le déploiement, noter le stock de
deux ou trois boutiques (écran Stock : nombre d'articles, valeur, quelques quantités) ;
après, les mêmes chiffres doivent revenir à l'identique. En base (rôle propriétaire, avec le
contexte de la boutique) :

```sql
SELECT set_config('app.company_id', '<uuid de la boutique>', false);
-- La somme des lieux vaut le total, article par article : aucune ligne attendue.
SELECT s.product_id FROM product_stock s
  LEFT JOIN (SELECT product_id, sum(qty_on_hand) AS q FROM product_location_stock
             GROUP BY product_id) l USING (product_id)
 WHERE s.qty_on_hand <> coalesce(l.q, 0);
```

`make invariants SLUG=<slug>` (base locale) fait les mêmes contrôles, lieux compris.

## Activer le dépôt

Le gérant d'une boutique Business : **Réglages → Boutique → Dépôt → « Activer le dépôt »**
(`POST /api/v1/inventory/locations/reserve`). Tant qu'il ne l'est pas, une carte « Activer
le dépôt » sur l'écran Stock mène à ce réglage. Une seconde demande ne crée rien.

## L'écran Stock avec un dépôt

L'écran Stock reste **la boutique** : l'étiquette « Boutique » à côté du titre, les grands
raccourcis en haut (Recevoir une livraison, Corriger le stock, Gérer les rayons,
Transférer), et tous les articles. Sous le titre, la ligne dit le total des deux lieux :
« Au total (boutique + dépôt) : 7 articles · 31 200 F ».

- Chaque ligne donne en grand la **quantité en boutique** (« En boutique : 8 sacs ») et, si
  le dépôt en a, « + 30 au dépôt » en petit, couleur ambre. L'état, la barre et les puces
  (« À surveiller »…) se lisent au seuil en boutique de l'article, sinon à son seuil
  d'alerte.
- Les articles à sortir du dépôt sont groupés en tête sous « À sortir du dépôt (N) », avec
  « Sortir du dépôt » (le transfert, l'article déjà sur la liste).
- **La carte Dépôt**, petite et ambre, à droite de « Nouvel article » et de sa hauteur :
  « Dépôt », le nombre d'articles (« 2 art. ») et, en pastille ronde, le nombre d'articles
  à sortir s'il y en a. Toute la carte ouvre la page Dépôt, où sont les unités et la
  valeur.

L'ambre est la couleur du dépôt et de lui seul : il se distingue de l'orange des boutons
principaux (« Nouvel article », « Transférer vers la boutique »).

## La page Dépôt

`/inventory/depot` : en-tête ambre (« ← Stock », « Dépôt », articles · unités · valeur),
**« Transférer vers la boutique »** en évidence, puis, côte à côte, « Recevoir au dépôt » et
« Corriger le dépôt », qui ouvrent la réception et la correction avec « Au dépôt » déjà choisi. La liste
ne montre que ce que contient le dépôt : « Au dépôt : 30 sacs » en grand, « En boutique :
8 » en petit et en vert ; recherche, tri par quantité ou par nom. Toucher une ligne ouvre la
fiche de l'article (son lien de retour ramène au dépôt). Après un transfert lancé d'ici, on
revient sur la page avec « Transfert enregistré : le dépôt est à jour. ». Dépôt vide : « Le
dépôt est vide » et « Recevoir au dépôt ».

Ailleurs : la livraison demande « Où rangez-vous cette livraison ? En boutique / Au dépôt »
(le dernier choix est proposé), la correction demande le lieu, et la fiche article montre
les deux quantités (« En boutique 8 · Au dépôt 30 · Total 38 », chaque lieu avec son icône et
sa couleur) et le « Seuil en boutique » (facultatif, réglé dans « Modifier »).

## Rapports, import et nouvel article (F3, ADR 0149)

- **Stock → Imprimer la situation du stock** (ADR 0160) : avec un dépôt, choisir « Tout »,
  « En boutique » ou « Au dépôt », puis les catégories, l'état et les valeurs, et enfin
  « Exporter en PDF » ou « Exporter en Excel ». Le titre et le nom du
  fichier disent le lieu (`Stock-boutique-…`, `Stock-depot-…`, `Stock-boutique-et-depot-…`).
  Les totaux sont ceux de l'écran ; le comptable ne voit ni coût moyen ni valeur par article.
- **Page Dépôt → Pour votre comptable** : le dépôt seul, et l'« Historique des transferts »
  sur une période (aussi sous « Derniers transferts » de l'écran Transférer). Droits :
  lire le stock et exporter.
- **Nouvel article** : avec un dépôt et un stock de départ, « Où ranger ce stock ? ».
  Avant d'enregistrer, CoGes cherche un article au même code-barres ou au même nom (sans
  majuscules, accents, espaces ni ponctuation) : « Cet article existe déjà », puis « Ajouter
  du stock à cet article » (la livraison s'ouvre avec la quantité et le lieu déjà saisis) ou
  « Créer quand même ». Toutes les offres.
- **Import des articles** : colonne « Lieu » (« Boutique » ou « Dépôt », vide = en
  boutique), présente au modèle seulement quand le dépôt reçoit. « Dépôt » sans dépôt ou
  sur Pro : la vérification refuse la ligne, rien n'est importé.

## Ce que voit une boutique Pro

Le dépôt est une possibilité, jamais une gêne :

- **Réglages → Boutique** : le bloc « Dépôt » avec le badge « Business », « Rangez votre
  stock en boutique et au dépôt, transférez en un geste » et « Passer à Business » (vers
  « Mon abonnement »). Pas de bouton « Activer ».
- **Stock** : une petite carte « Vous avez un dépôt ? » pour le gérant, masquable (elle ne
  revient pas pendant 30 jours, dans ce navigateur). Ni carte Dépôt ni quantités par lieu.
- Aucun autre écran ne change. Une route du dépôt appelée quand même répond 403
  `plan_feature_required`, que l'écran dit « Disponible avec Business. ».

## Transférer

`POST /api/v1/inventory/transfers` : de, vers, articles et quantités, note facultative. Le
gérant d'office ; un autre rôle si le gérant coche « Transférer entre la boutique et le
dépôt » dans « Qui peut faire quoi ». Écran **Stock → « Transférer »**
(`/inventory/transfer`) : Dépôt → Boutique par défaut, « Inverser le sens » pour l'autre
sens, plusieurs articles (recherche, scan, douchette), et pour chacun ce qui restera de
chaque côté avant de valider. Les derniers transferts (qui, quand, quoi) sont en bas.
Pas assez au départ : refus, rien n'est écrit. Un transfert ne s'annule pas : on fait le
transfert inverse.

## L'alerte « À sortir du dépôt »

Quand la boutique tombe au seuil en boutique de l'article (ou à 0 s'il n'en a pas) et que
le dépôt en a encore, ceux qui peuvent transférer reçoivent « Riz : à sortir du dépôt »
(« En boutique 0 · Au dépôt 10 ») ; son bouton « Transférer » ouvre l'écran avec l'article
déjà sur la liste. « À commander » (le seuil total) ne change pas, et un transfert ne
déclenche jamais « À commander ».

## Vendre quand la boutique est vide

On vend toujours depuis la boutique. S'il en manque et que le dépôt en a, la vente est
refusée avec ce que garde le dépôt (« Il n'en reste plus en boutique. 12 sacs au
dépôt. »). Qui peut transférer voit « Transférer 3 sacs et continuer » (exactement le
manque, seulement si le dépôt le couvre tout) : le transfert se fait et l'ajout au panier
reprend. Sans ce droit : « Prévenez le gérant ». Le panier n'est jamais perdu.

## Une boutique repassée sur Pro

Elle garde son dépôt et tout ce qu'il contient : rien n'est perdu, rien n'est déplacé
automatiquement. Elle peut seulement **vider le dépôt vers la boutique** par un transfert.
Recevoir une livraison au dépôt, y corriger le stock ou y transférer depuis la boutique est
refusé (« Disponible avec Business. »). À l'écran : un bandeau sur le Stock et sur la page
Dépôt (« Votre dépôt contient encore N articles : transférez-les vers la boutique »), une
page Dépôt qui ne propose plus que « Transférer vers la boutique », et un écran de transfert
dans le seul sens Dépôt → Boutique. Repassée sur Business, tout redevient permis.

## Sur site

Même comportement, selon l'offre de la licence (`activate-license --plan`).
