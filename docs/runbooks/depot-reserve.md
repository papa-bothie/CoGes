# Dépôt-réserve : activer la réserve, transférer, et ce que voit une boutique repassée sur Pro

Pour l'équipe CoGes et le propriétaire. Référence : ADR 0148 (prompt 49, lot F).

> Lot F1 (ce document dans sa première version) : le modèle et l'API seulement, **rien de
> visible** dans l'application. Les écrans (F2) et les rapports par lieu (F3) compléteront
> ce guide.

## Ce que c'est

Une boutique Business peut avoir deux lieux de stock : le **Magasin**, d'où l'on vend, et
une **Réserve**. Le total d'un article (quantité, coût moyen, valeur) ne change pas : il est
seulement réparti entre les deux lieux. Un seul coût moyen par article pour toute la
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

## Activer la réserve

Le gérant d'une boutique Business : **Réglages → Boutique → Réserve → « Activer la
réserve »** (`POST /api/v1/inventory/locations/reserve`). Tant qu'elle ne l'est pas, une
carte « Activer la réserve » sur l'écran Stock mène à ce réglage. Une seconde demande ne
crée rien. Une boutique Pro voit « Disponible avec l'offre Business. » et un lien vers les
offres.

Une fois activée : chaque ligne du Stock dit « Magasin 8 · Réserve 30 · Total 38 », les
filtres « Tous / Magasin / Réserve » montrent les articles présents dans le lieu, la
livraison demande « Où rangez-vous cette livraison ? » (le dernier choix est proposé), la
correction demande le lieu, et la fiche article montre les deux quantités et le « Seuil
magasin » (facultatif, réglé dans « Modifier »).

## Transférer

`POST /api/v1/inventory/transfers` : de, vers, articles et quantités, note facultative. Le
gérant d'office ; un autre rôle si le gérant coche « Transférer entre le magasin et la
réserve » dans « Qui peut faire quoi ». Écran **Stock → « Transférer »**
(`/inventory/transfer`) : Réserve → Magasin par défaut, « Inverser le sens » pour l'autre
sens, plusieurs articles (recherche, scan, douchette), et pour chacun ce qui restera de
chaque côté avant de valider. Les derniers transferts (qui, quand, quoi) sont en bas.
Pas assez au départ : refus, rien n'est écrit. Un transfert ne s'annule pas : on fait le
transfert inverse.

## L'alerte « À sortir de la réserve »

Quand le Magasin tombe au seuil magasin de l'article (ou à 0 s'il n'en a pas) et que la
Réserve en a encore, ceux qui peuvent transférer reçoivent « Riz : à sortir de la
réserve » ; son bouton « Transférer » ouvre l'écran avec l'article déjà sur la liste.
« À commander » (le seuil total) ne change pas, et un transfert ne déclenche jamais
« À commander ».

## Vendre quand le magasin est vide

On vend toujours depuis le Magasin. S'il manque et que la Réserve en a, la vente est
refusée avec ce que garde la Réserve (« Il n'en reste plus au magasin. 12 sacs dans la
réserve. »). Qui peut transférer voit « Transférer 3 sacs et continuer » (exactement le
manque, seulement si la Réserve le couvre tout) : le transfert se fait et l'ajout au panier
reprend. Sans ce droit : « Prévenez le gérant ». Le panier n'est jamais perdu.

## Une boutique repassée sur Pro

Elle garde sa Réserve et tout ce qu'elle contient : rien n'est perdu, rien n'est déplacé
automatiquement. Elle peut seulement **vider la Réserve vers le Magasin** par un transfert.
Recevoir une livraison en réserve, y corriger le stock ou y transférer depuis le Magasin
est refusé (« disponible avec l'offre Business »). À l'écran : un bandeau sur le Stock
(« Votre réserve contient encore N articles : transférez-les vers le magasin ») et un
écran de transfert dans le seul sens Réserve → Magasin. Repassée sur Business, tout
redevient permis.

## Sur site

Même comportement, selon l'offre de la licence (`activate-license --plan`).
