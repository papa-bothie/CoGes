# 0137 — Prix d'achat et gain par article : gérant seulement

- **Date** : 2026-12-05
- **Phase** : prompt 46, bloc G (`docs/prompts/46-cout-reserve-au-gerant-et-prix-d-achat-facultatif.md`)
- **Statut** : acceptée
- **Décideur** : propriétaire (décision 1 du prompt 46) ; documents du comptable, accès
  support et valeur totale du stock tranchés par AskUserQuestion le 2026-12-05

## Contexte
La fiche d'un article calculait le **gain par pièce** (prix de vente − coût) et montrait le
**prix d'achat** à toute personne qui l'ouvrait, vendeur compris. Le calcul se faisait dans le
navigateur avec des nombres que l'API renvoyait à quiconque lisait les articles ou le stock :
cacher l'écran ne protégeait rien. Reproduit avant le correctif
(`tests/integration/test_costs_reserved_to_manager.py`, 13 tests rouges) : le vendeur, le
comptable, un rôle à qui le gérant a donné « Voir l'argent » et l'accès support recevaient
`cost_price`, `avg_cost`, `unit_cost`, `stock_value` sur neuf routes, le coût dans le journal
d'activité, le PDF de l'état du stock et la colonne « Prix d'achat » de l'export.

Le propriétaire a décidé : prix d'achat et gain par article **au gérant, sans exception**,
même si « Voir l'argent » est donné à un autre rôle. Les bénéfices **globaux** de l'écran
Argent ne changent pas.

## Inventaire (ce qui exposait un coût ou une marge par article)

| Route, écran ou fichier | Champ | Après ce lot, sans `costs:read` |
|---|---|---|
| `GET /products`, `GET/PATCH/DELETE /products/{id}`, `POST /products`, `PUT/DELETE /products/{id}/photo` | `ProductRead.cost_price` | `null` |
| `GET/POST /products/{id}/prices` | `ProductPriceRead.cost_price` | `null` ; `POST` sans `cost_price` garde le prix d'achat en cours, `cost_price` envoyé ⇒ 403 |
| `GET /inventory/stock` | `StockLine.avg_cost`, `stock_value` | `null` |
| `GET /inventory/stock/summary` | `StockSummary.stock_value` (total) | `null` sauf `analytics:read` (portée « total ») |
| `GET /inventory/movements`, `POST /inventory/movements`, `POST /movements/{id}/reverse` | `MovementRead.unit_cost` | `null` |
| `GET /inventory/products/by-barcode/{code}` (scan) | `avg_cost`, `last_purchase_cost` | `null` : le prix d'achat de la livraison n'est plus prérempli |
| `POST /inventory/products` | `product.cost_price`, `opening_movement.unit_cost` | `null` (saisi, jamais réaffiché) |
| `POST /inventory/deliveries` (et son rejeu idempotent) | `lines[].unit_cost` | `null`, masqué **avant** d'être gardé pour le rejeu |
| `GET /sales/{id}`, `POST /sales`, `PATCH /sales/{id}`, lignes, `confirm`, `cancel`, `correct` | `SaleItemRead.unit_cost` | `null` |
| `POST /sales/{id}/returns`, `GET /sale-returns/{id}`, `refunds` | `SaleReturnItemRead.unit_cost` | `null` |
| `GET /analytics/products?metric=margin` (« Gagné » de Conseils) | gain par article | `items: []`, `unavailable_reason: "costs_reserved"` |
| `GET /insights`, `GET /intelligence/summary`, `PATCH /insights/{id}` | avis `margin_drop` (« X vous rapporte moins », taux de marge par article) | absents des listes et des compteurs ; `PATCH` ⇒ 404 |
| `GET /analytics/stock/pdf` | coût moyen et valeur par ligne | article, rayon, quantité ; valeur **totale** en bas pour qui a `analytics:read` |
| `GET /exports/referentials/products` (CSV, Excel) | colonne « Prix d'achat » | colonne gardée, vide (l'import relit le fichier) |
| `GET /audit-logs` | `cost_price`, `unit_cost`, `avg_cost`, `avg_ecart`, `last_purchase_cost`, `stock_value` d'un `diff` | valeur à `null` |
| `GET /analytics/suppliers/{id}` | articles du fournisseur triés par valeur livrée (un tri par coût) | triés par quantité livrée |
| Fiche de l'article | tuile « Gagné par … », « Acheté … » | absentes ; « Changer les prix » : prix de vente seul |
| Nouvel article | « Vous gagnez … sur chaque … » | absent ; le champ « Prix d'achat » reste en saisie |
| Recevoir une livraison | prix d'achat prérempli | vide, à taper depuis la facture |
| Journal des mouvements | « coût unitaire … » | absent |
| Liste des articles | « votre stock vaut … au prix d'achat » | le nombre d'articles seul, sauf `analytics:read` |
| Conseils, « Vos meilleurs articles » | puce « Gagné » | absente ; « Vendu » par défaut |

Vérifiés sans coût par article, donc inchangés : `GET /analytics/overview`, `/money`, `/cash`,
`/timeseries` (marge **globale**), `GET /dashboard` (`estimated_margin_month`, déjà réservé à
`analytics:read` par l'ADR 0087), le reçu, le ticket et la facture (prix appliqués seuls),
`GET /analytics/products/{id}/history` (quantités), l'historique en phrases (prix de vente
seul), les devis et bons de livraison, les notifications et le texte des notifications sur le
téléphone (aucun montant, ADR 0120), le rapport d'import (codes d'erreur seuls), les exports de
ventes et le journal de caisse (montants encaissés).

## Options envisagées
1. **Masquer dans le router, à partir d'une marque dans le schéma (retenue)** : le champ de coût
   porte `ARTICLE_COST` ou `TOTAL_COST` (`app/core/costs.py`), passée dans l'OpenAPI
   (`x-coges-cost`) ; `costs.mask(réponse, ctx)` met à `null` ce que le lecteur ne doit pas lire,
   à toute profondeur. Explicite, visible dans chaque router, vérifiable par un registre.
2. Masquer à la sérialisation (sérialiseur Pydantic lisant une variable de contexte) : automatique,
   mais une variable posée dans une dépendance exécutée dans un fil de travail n'atteint pas la
   sérialisation de FastAPI ; une fuite silencieuse au premier changement d'exécution.
3. Deux schémas par réponse (avec et sans coût) : double chaque modèle, et un oubli de choix
   renvoie le mauvais.

Pour les documents du comptable (question posée au propriétaire) :
1. **Totaux seulement (retenue)** : l'état du stock en PDF garde articles et quantités, et la
   valeur totale ; le classement « Gagné » et l'avis de baisse de marge sont réservés au gérant.
2. Réservés au gérant en entier (PDF refusé) : le comptable perdrait aussi la valeur totale.
3. Comptable inchangé : contraire à « gérant sans exception ».

Accès support : **masqué** comme un rôle sans le droit (retenu), plutôt qu'une exception.
Valeur totale du stock : comparée avant et après une vente ou une livraison, elle donne le coût
d'un article ; **réservée à qui voit déjà les bénéfices** (`analytics:read`, retenu), plutôt que
laissée au vendeur ou réservée au seul gérant.

## Décision
- **Droit `costs:read`** (révision 0049, données seules, ajout seul) : entré au catalogue, donné
  au rôle système `gerant` de chaque entreprise existante avec une ligne d'audit critique
  (`roles`, `update`, auteur NULL, `diff.source = "0049"`) ; les nouvelles entreprises le
  reçoivent par la matrice (le gérant a tout le catalogue). Réservé comme `company:update` et
  `system:read` (`rbac.service._MANAGER_ONLY_CODES`) : refusé (422 `reserved_permissions`) à un
  rôle sur mesure, dans aucune ligne de la grille « Qui peut faire quoi » (garde
  `set_role_abilities` : un droit hors grille n'est jamais retiré au gérant). Absent du rôle
  `support_readonly`.
- **Portées** : `article` (prix d'achat, coût moyen, coût d'un mouvement ou d'une ligne, valeur
  d'une ligne de stock) au seul `costs:read` ; `total` (valeur totale du stock) à `costs:read` ou
  `analytics:read`.
- **Écriture** : saisir un coût reste permis à qui crée l'article, reçoit la livraison ou entre
  du stock (il connaît la facture) ; la réponse ne le rend pas. Changer le prix de vente sans
  `costs:read` reprend le prix d'achat de l'intervalle en cours ; envoyer `cost_price` est refusé
  en 403 `permission_denied` (`details.permission = "costs:read"`).
- **Registre** (`tests/architecture/test_cost_fields_registry.py`) : tout champ de réponse dont le
  nom évoque un coût ou une marge est marqué ou classé « global » avec sa raison
  (`GLOBAL_FIGURES`) ; toute route dont la réponse contient un champ marqué est dans
  `COST_ROUTES`, et le source de son router appelle `costs.mask(`. Les lectures sont vérifiées
  pour cinq lecteurs (gérant, comptable, vendeur, rôle sur mesure avec « Voir l'argent »,
  support) par `COST_READS`.
- **Front** : `lib/costs.ts` (`COSTS_READ`, `articleCost`, `visibleRanks`) ; l'écran retire
  la tuile ou la ligne au lieu d'afficher un tiret. Le registre des écrans (`lib/access.ts`) ne
  change pas : aucun écran entier n'est réservé.

## Conséquences
- Contrat OpenAPI : les champs marqués deviennent facultatifs (`… | null`) ; types du front et de
  l'administration régénérés. Un ancien front reçoit `null` et affichait déjà « — » ou rien.
- Ancienne API pendant le déploiement : la révision 0049 n'ajoute qu'un droit, l'API précédente
  l'ignore et sert les coûts comme avant ; rien ne casse dans les deux sens.
- Limites connues, assumées : les **dettes fournisseur** et le total d'une livraison restent
  visibles à `debts:read` (c'est l'argent à payer, pas un coût d'article ; une livraison d'un seul
  article en laisse déduire le coût) ; les **bénéfices globaux** d'une journée où un seul article
  s'est vendu en laissent déduire la marge à qui a `analytics:read`, comme le propriétaire l'a
  voulu (« les bénéfices globaux ne changent pas »).
- Le journal d'activité garde les coûts en base (append-only) : seule la lecture les retire.
