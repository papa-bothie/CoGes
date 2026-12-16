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
