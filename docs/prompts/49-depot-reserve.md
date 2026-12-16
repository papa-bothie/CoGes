# Prompt 49 — Lot F : le dépôt-réserve (Magasin + Réserve), réservé à Business

> Lot F du plan `plan-offres-paiement-et-retouches.md`. Audit sur `main` au commit `7a8bd22` (16 décembre 2026, dernières révisions 0057, dernier ADR 0147). Le lot E (inventaire physique) viendra APRÈS ce lot, pour compter lieu par lieu.
>
> **Décisions du propriétaire (16 décembre 2026), à ne pas rouvrir :**
> 1. **Deux lieux seulement pour l'instant : le Magasin et une Réserve.** Le modèle doit permettre d'en ajouter d'autres plus tard sans refonte, mais aucun écran n'en crée d'autres.
> 2. **On vend depuis le Magasin.** Si le Magasin n'a pas assez de stock et que la Réserve en a, la vente est **bloquée** et CoGes **propose le transfert** en un geste.
> 3. **À chaque réception (livraison fournisseur), on choisit le lieu** : Magasin ou Réserve.
> 4. **Deux seuils d'alerte** : le seuil actuel porte sur le **total** (« À commander ») ; un nouveau **seuil Magasin**, facultatif, déclenche « À sortir de la réserve » quand le rayon se vide alors que la Réserve a du stock.
> 5. **Transférer** : le gérant, et toute personne à qui il donne ce droit (nouveau geste dans la grille « Qui peut faire quoi »).
> 6. **Une boutique qui repasse de Business à Pro** garde sa Réserve : elle peut seulement la **vider vers le Magasin**. Rien n'est perdu, rien n'est déplacé automatiquement.
> 7. **Rapports par lieu** : l'état du stock (PDF et Excel) se fait au choix pour le Magasin, pour la Réserve, ou pour tout (colonnes Magasin, Réserve, Total).
>
> Un dépôt-réserve n'est PAS une seconde boutique : pas de caisse, de ventes ni de vendeurs propres.

Trois PR empilées, dans cet ordre : `feat/depot-f1-modele` (depuis `main` à jour), `feat/depot-f2-ecrans` (depuis F1), `feat/depot-f3-rapports` (depuis F2). Chacune verte en CI avant la suivante.

```
Lot F « Dépôt-réserve » en trois PR empilées (F1 modèle et transferts, F2 écrans, F3
rapports). Règles habituelles : ADR aux prochains numéros libres (0148 au moment de
l'audit), tests d'abord (rouge puis vert), aucun service payant, ne jamais ouvrir ni
commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en français à la fin de
chaque PR, questions ouvertes par AskUserQuestion. Migrations rétrocompatibles (ADR 0083 :
ajouts seuls, le code en production les ignore ; une révision par PR au plus).
Lis d'abord : ADR 0004 et 0012 (stock et CMP), 0015 (antidatage), 0016 et 0087 (coût d'un
ajustement), 0064 et 0067 (raisons de correction), 0066 (articles), 0088, 0101
(brouillons), 0106 (entrée par scan), 0109 (article épuisé non vendable), 0119 (corriger
une vente), 0132 (droits par offre : le code stock_locations existe dans
backend/app/core/plan_features.py et ne protège encore rien), 0137 et 0138 (coût réservé,
coût inconnu), 0139 (bon de livraison : sans effet sur le stock), 0114 (exports PDF), 0125
(sur site), et la migration 0004 (inventory_movements append-only, trigger t20_inv_apply,
CHECK qty_on_hand >= 0, fonction rebuild_product_stock) avec ses amendements (0010, 0024,
0050).

Constat (à vérifier) : un seul stock par article (product_stock : qty_on_hand, avg_cost,
stock_value, cost_pending), tenu par la base à l'insertion d'un mouvement. Les mouvements
s'écrivent par inventory_service.record_movement (initial, purchase_in via les livraisons,
supplier_return_out, adjustment, loss), record_sale_out, record_customer_return_in et
reverse_sale_out (annulation et correction d'une vente). Seuil : products.reorder_point.

PRINCIPES (toutes les PR)
- La base reste la seule à calculer le stock. product_stock reste le TOTAL de l'article
  (quantité, coût moyen, valeur) : tous les lecteurs actuels (tableau de bord, analyses,
  Intelligence, exports, alertes) restent justes sans changement.
- UN SEUL coût moyen par article, pour toute la boutique. Un transfert ne change ni le
  total, ni le coût moyen, ni la valeur : c'est un déplacement.
- Invariants, vérifiés par la base et par tests/helpers/invariants.py : pour chaque
  article, la somme des quantités par lieu = product_stock.qty_on_hand ; aucune quantité
  par lieu n'est négative ; rebuild_product_stock retrouve exactement les mêmes chiffres.
- Une boutique sans Réserve (toute boutique Pro, et toute boutique Business tant qu'elle
  n'a pas activé sa Réserve) se comporte EXACTEMENT comme aujourd'hui : écrans, API et
  tests existants inchangés.

F1. Modèle et transferts (backend seulement, rien de visible)
- Table stock_locations (sous RLS, company_id + FK composite comme le reste) : id, name,
  kind (store, reserve), is_active, created_at. Chaque entreprise a exactement UN lieu
  `store` (« Magasin ») ; au plus UN lieu `reserve` actif dans cette version (contrainte
  partielle unique), le modèle restant ouvert à d'autres lieux plus tard. Migration : un
  « Magasin » par entreprise existante ; création automatique avec chaque nouvelle
  entreprise (au même endroit que la création des rôles système, pas de second chemin).
- inventory_movements.location_id (NULL au départ, rempli avec le Magasin pour tout
  l'historique dans la migration, puis NOT NULL côté écriture : chaque nouveau mouvement
  désigne son lieu). Les mouvements restent append-only.
- Quantité par lieu : table product_location_stock (product_id, location_id, qty_on_hand
  >= 0), tenue par la même logique que t20_inv_apply, dans la même transaction. Le coût
  moyen reste sur product_stock.
- Transfert : un nouveau type de mouvement (ou une paire de mouvements liés, à justifier
  dans l'ADR) qui retire d'un lieu et ajoute à l'autre dans UNE transaction, sans toucher
  au total ni au coût. POST /api/v1/inventory/transfers : de, vers, lignes (article,
  quantité), note facultative ; Idempotency-Key obligatoire ; verrous dans l'ordre
  habituel (article puis lieux) ; quantité insuffisante au départ = 409 clair, rien
  d'écrit ; audit ; événement outbox.
- Règles des autres mouvements :
  * vente (record_sale_out) : sort TOUJOURS du Magasin ; Magasin insuffisant = refus
    existant (ADR 0109) avec, en plus, details {in_reserve: N} pour que l'écran propose
    le transfert ;
  * annulation et correction d'une vente : remettent dans le lieu d'où la vente est sortie ;
  * retour client : rentre au Magasin ;
  * livraison fournisseur et stock d'ouverture : lieu choisi par la requête (location_id,
    Magasin si absent : rétrocompatible) ;
  * retour fournisseur, correction (adjustment, loss) : lieu choisi, Magasin par défaut ;
  * import (stock initial) : Magasin.
- Droits : nouvelle permission inventory:transfer, dans un geste « Transférer entre le
  magasin et la réserve » de la grille « Qui peut faire quoi » (gérant d'office ; le
  gérant peut la donner). Offre : stock_locations (Business) exigé pour ACTIVER la Réserve
  et pour tout mouvement vers la Réserve. Sans Business (y compris après un passage de
  Business à Pro), seuls les transferts Réserve -> Magasin restent permis ; la Réserve
  vide reste en base, rien n'est déplacé automatiquement.
- POST /api/v1/inventory/locations/reserve (activer la Réserve, Business, gérant) et
  lecture des lieux. Le stock par lieu apparaît dans les réponses de stock existantes
  (champ ajouté : quantités par lieu), sans changer les champs actuels.
- Seuil Magasin : products.store_reorder_point (facultatif, NULL = pas d'alerte Magasin).
- rebuild_product_stock : recalcule aussi les quantités par lieu ; le contrôle de nuit
  signale tout écart.
- Sur site (ADR 0125) : même comportement selon l'offre de la licence.
- Tests F1 : chaque mouvement dans le bon lieu ; transfert (total, coût et valeur
  inchangés ; refus si insuffisant ; idempotence ; concurrence : deux transferts et une
  vente simultanés ne rendent jamais un lieu négatif) ; vente refusée avec in_reserve ;
  annulation et correction remises au bon lieu ; Pro et ancien Business ; invariants et
  rebuild ; migration (historique au Magasin, totaux identiques avant et après) ; matrice
  des droits ; suite inter-tenant complète (les lieux d'une entreprise ne sont jamais
  visibles par une autre).

F2. Écrans (frontend/, Business ; rien ne change pour une boutique Pro)
- Stock : pour une boutique avec Réserve, chaque article montre « Magasin 8 · Réserve 30
  · Total 38 ». Filtres : Tous / Magasin / Réserve. Réglage « Activer la réserve »
  (gérant, Business), avec une phrase simple sur ce que cela change.
- « Transférer » : nouvel écran (Stock -> Transférer). Sens Réserve -> Magasin par défaut,
  inversable ; plusieurs lignes ; recherche, scan et douchette (même composant que la
  livraison, ADR 0106) ; pour chaque ligne « Réserve 30 -> 25, Magasin 8 -> 13 » avant de
  valider ; brouillon conservé (ADR 0101) ; historique des transferts (qui, quand, quoi).
- Vendre : quand un article manque au Magasin mais existe en Réserve, le message dit « Il
  n'en reste plus au magasin. 12 dans la réserve. » avec le bouton « Transférer 1 et
  continuer » (ou la quantité demandée) pour qui a le droit, sinon « Prévenez le gérant ».
  Le panier n'est jamais perdu. La vente reste bloquée tant que le Magasin ne suffit pas.
- Recevoir une livraison : choix « Où rangez-vous cette livraison ? » Magasin / Réserve
  (le dernier choix est retenu comme proposition) ; le récapitulatif dit le lieu.
- Corriger le stock : choix du lieu.
- Fiche article : quantités par lieu, seuil d'alerte (total) et « Seuil magasin »
  (facultatif, avec une aide en une phrase).
- Alertes : « À sortir de la réserve » (Magasin <= seuil magasin et Réserve > 0) et « À
  commander » (total <= seuil, comme aujourd'hui), deux types distincts, avec leur action
  directe (Transférer / Recevoir une livraison). Pas de doublon d'alertes existantes.
- Boutique repassée sur Pro avec une Réserve non vide : bandeau « Votre réserve contient
  encore N articles : transférez-les vers le magasin », et seul ce transfert est permis.
- Accessibilité : axe 0 violation, 360 px sans défilement horizontal, cibles 44 px.
- Tests F2 : Vitest (écrans, messages, droits), e2e (activer la réserve, recevoir en
  réserve, transférer, vendre avec manque au magasin puis transfert en un geste, alerte
  « À sortir de la réserve », boutique Pro inchangée, boutique repassée sur Pro).

F3. Rapports et exports
- État du stock en PDF (ADR 0114) et en Excel : choix « Magasin », « Réserve » ou
  « Tout » (colonnes Magasin, Réserve, Total, coût moyen, valeur). Le lieu choisi est écrit
  dans l'en-tête. La valeur d'un lieu = quantité du lieu x coût moyen de l'article.
- Historique des transferts exportable (PDF et Excel, période choisie).
- Pour une boutique sans Réserve : exports strictement identiques à aujourd'hui (test).
- Tests F3 : contenu des PDF et Excel par lieu, totaux cohérents avec l'écran, coût
  réservé au gérant respecté (ADR 0137 : sans costs:read, ni coût ni valeur).

Fin de chaque PR
Suite backend complète, ruff, mypy, make front-check, e2e des écrans touchés, tests de
fuite inter-tenant, CI verte. ADR (modèle des lieux, transfert, coût moyen unique,
invariants, droits et offre, ancien Business), amendements des ADR 0004/0012, 0109, 0114 et
0132, openapi.json et types, runbook « activer la réserve, transférer, et ce que voit une
boutique repassée sur Pro », CLAUDE.md §8 et table des ADR.

Hors lot, volontairement : inventaire physique (lot E, qui comptera lieu par lieu), plus
d'une réserve, seconde boutique (caisse et ventes propres), transferts entre boutiques.
```

## Ce que le propriétaire vérifie

1. **Avant le déploiement de F1** : rien de visible ne doit changer. Après le déploiement, comparer les totaux de stock de deux ou trois boutiques avant et après (ils doivent être identiques).
2. **Après F2**, sur une boutique de test passée sur Business : activer la réserve, recevoir une livraison dans la réserve, transférer vers le magasin, tenter de vendre un article absent du magasin (le transfert doit être proposé), vérifier les deux alertes.
3. **Repasser la boutique de test sur Pro** : la réserve doit seulement pouvoir être vidée vers le magasin.
4. **Après F3** : faire les trois PDF « État du stock » (Magasin, Réserve, Tout) et vérifier que les totaux concordent.
