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

Le gérant d'une boutique Business : `POST /api/v1/inventory/locations/reserve` (écran
« Activer la réserve » en F2). Une seconde demande ne crée rien. Une boutique Pro reçoit
« Cette fonction est disponible avec l'offre Business. »

## Transférer

`POST /api/v1/inventory/transfers` : de, vers, articles et quantités, note facultative. Le
gérant d'office ; un autre rôle si le gérant coche « Transférer entre le magasin et la
réserve » dans « Qui peut faire quoi ». Pas assez au départ : refus, rien n'est écrit. Un
transfert ne s'annule pas : on fait le transfert inverse.

## Vendre quand le magasin est vide

On vend toujours depuis le Magasin. S'il manque et que la Réserve en a, la vente est
refusée avec ce que garde la Réserve (« Il n'en reste plus au magasin. 12 sacs dans la
réserve. ») : il faut transférer d'abord (en un geste à l'écran, en F2).

## Une boutique repassée sur Pro

Elle garde sa Réserve et tout ce qu'elle contient : rien n'est perdu, rien n'est déplacé
automatiquement. Elle peut seulement **vider la Réserve vers le Magasin** par un transfert.
Recevoir une livraison en réserve, y corriger le stock ou y transférer depuis le Magasin
est refusé (« disponible avec l'offre Business »). Repassée sur Business, tout redevient
permis.

## Sur site

Même comportement, selon l'offre de la licence (`activate-license --plan`).
