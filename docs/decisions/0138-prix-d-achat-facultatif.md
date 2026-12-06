# 0138 — Prix d'achat facultatif : un coût inconnu n'est jamais 0 F

- **Date** : 2026-12-06
- **Phase** : prompt 46, bloc P (`docs/prompts/46-cout-reserve-au-gerant-et-prix-d-achat-facultatif.md`)
- **Statut** : acceptée
- **Décideur** : propriétaire. Les quatre choix ont été tranchés par AskUserQuestion le
  2026-12-05 : « Article en attente », « Un prix pour l'article », « Valeur incomplète » et
  « Nouveau : cost.valued ».
- **Amende** : 0016 (coût d'un ajustement positif), 0066 (prix d'achat exigé pour un stock
  d'ouverture), 0071 et 0106 (livraison et scan), 0137 (registre des champs de coût), § 4.5
  et § 5.1 du modèle (CMP).

## Contexte

Aujourd'hui, une entrée de stock exige un prix d'achat. C'est le cas du stock d'ouverture,
d'une livraison, d'un article créé au scan et d'une entrée manuelle (`unit_cost_required`).
Sur le terrain, la personne qui reçoit la marchandise ne connaît souvent pas ce prix : c'est
le gérant qui a la facture. Elle tape donc 0, ou n'importe quel chiffre, et le bénéfice
devient faux, sans que rien ne le signale.

Le propriétaire a fixé trois règles :

- l'entrée sans prix est permise ;
- un coût **inconnu** ne se confond jamais avec **0 F** ;
- la quantité est toujours juste et le CMP n'est jamais faussé.

Le gérant renseigne le prix plus tard, et le bénéfice se recalcule.

## Décision

### 1. Un coût inconnu est marqué, jamais estimé

La révision 0050 ajoute seulement des colonnes et des fonctions, et reste rétrocompatible
(ADR 0083) :

- `inventory_movements.cost_unknown`, `sale_items.cost_unknown`,
  `sale_return_items.cost_unknown` : la ligne a été enregistrée sans coût connu ;
- `product_stock.cost_pending` : « article en attente ». Le stock contient des unités dont le
  coût est inconnu ;
- `daily_sales_facts.unknown_cost_revenue` : chiffre d'affaires net des lignes à coût inconnu.

Pour une entrée sans prix (`unit_cost` absent), le trigger fait trois choses :

- il la marque `cost_unknown` ;
- il la timbre au CMP du moment, si bien que **le CMP ne bouge pas** ;
- il passe l'article en attente.

Tant que l'article est en attente, chaque sortie hérite de la marque : ventes, pertes,
retours fournisseur et lignes de vente figées à la confirmation. L'attente se lève quand le
prix est renseigné, ou quand le stock revient à 0 (« Article en attente », choix 1). Ensuite,
une entrée au prix connu repart normalement.

Le cas mixte, par exemple 10 unités à 500 F puis 5 sans prix, reste en attente tout entier :
rien ne permet de dire quelle unité est sortie. Le rejeu du point 3 le règle exactement.

Un prix de **0 F tapé** est un vrai prix (un article donné, un échantillon) : il n'est pas
marqué. À l'écran, le champ vide envoie `null` et « 0 » envoie `"0"`.

Un ajustement positif sans coût (ADR 0016) reprend le CMP seulement s'il est connu et que
l'article n'est pas en attente. Sinon, il entre à coût inconnu au lieu d'être refusé.

### 2. Les lignes à coût inconnu sortent du bénéfice

Partout où un bénéfice se calcule, la règle est la même :

**bénéfice = CA net − CA des lignes à coût inconnu − coût des lignes connues**

Cela vaut pour l'écran Argent (« Gagné »), l'aperçu (`gross_margin`), la marge du tableau de
bord, les séries, le classement « Gagné » (un article vendu seulement à coût inconnu n'y
paraît pas) et les marges de l'Intelligence (`margin_7d`, `margin_28d` sur le CA connu).

Le **CA** (« Vendu ») ne change pas : la vente a bien eu lieu. Un retour d'une ligne marquée
porte la même marque et sort du même calcul.

Ce qui s'affiche :

- l'écran Argent montre une case « Vendu sans prix d'achat » dans l'égalité, puis
  « **Bénéfice incomplet : N articles sans prix d'achat** ». Le lien vers la liste ne paraît
  que pour le gérant ;
- `MoneyOverview.unknown_cost_sold` et `unknown_cost_products`,
  `FinanceOverview.unknown_cost_revenue` et `unknown_cost_products`,
  `Dashboard.unknown_cost_products` (`null` sans `analytics:read`, comme la marge) ;
- l'accueil n'affiche aucune marge aujourd'hui, donc pas d'avis : le champ reste prêt dans
  l'API ;
- valeur du stock : un article en attente n'a pas de valeur par ligne (`stock_value` `null`),
  et le total ne le compte pas. `StockSummary.incomplete_count` fait dire
  « **Valeur incomplète** » sur l'écran Stock (« Valeur incomplète », choix 3).

Ces drapeaux et ces comptes ne sont ni un montant ni un coût. Le registre de l'ADR 0137 les
classe dans `COST_FLAGS` : le vendeur voit qu'un prix manque, jamais lequel.

### 3. « Renseigner le prix d'achat » : un prix pour l'article, en une transaction

`POST /api/v1/inventory/products/{id}/purchase-cost` prend `{ "cost_price" }` et exige
`costs:read` + `prices:create`. En pratique, c'est le gérant (« Un prix pour l'article »,
choix 2). Dans **une** transaction :

1. **`value_unknown_cost(company, product, cost)`**. Cette fonction en base verrouille la
   ligne de stock, puis rejoue le journal de l'article dans l'ordre (`occurred_at`, `id`) :
   - une entrée marquée prend le prix renseigné ;
   - une sortie marquée prend le CMP rejoué à son moment ;
   - une annulation prend le nouveau coût de son origine ;
   - un retour client prend le nouveau coût de sa ligne de vente.

   Elle met à jour les mouvements, les lignes de vente et les lignes de retour, pose le CMP
   final et lève l'attente. Elle renvoie les nombres touchés et les **jours de vente**
   concernés.
2. La fiche prend ce prix d'achat : nouvel intervalle de prix au même prix de vente, audité
   par Products (ADR 0011).
3. Audit critique sur l'article : `after.purchase_cost` = prix, mouvements, lignes de vente
   et lignes de retour.
4. Événement **`cost.valued`**, le **11ᵉ type** (« Nouveau : cost.valued », choix 4).
   - Il est ajouté au CHECK de `business_events` et à `app/core/events/types.py`.
   - Son consommateur réécrit les `daily_sales_facts` des jours touchés (`REBUILD_SALE_DAY`).
   - Son payload contient `product_id`, `cost_price` et `sale_days`.

Deux gérants qui valident en même temps : le second ne trouve plus rien à valoriser et reçoit
409 `cost_already_known`, avec le prix déjà posé dans `details.cost_price`. Rien n'est écrasé.
Un prix déjà connu se change par « Changer les prix », comme avant, et ne touche pas au passé.

**Les triggers restent l'autorité.** Les tables `inventory_movements` (append-only,
`inv_immutable`) et `sale_items` / `sale_return_items` (figées, `sale_items_frozen`)
n'acceptent qu'une exception :

- l'UPDATE a lieu sous `set_config('app.cost_valuation', 'on', true)` (local à la
  transaction) ;
- la ligne passe d'inconnu à connu ;
- toutes les autres colonnes, hormis le coût et la marque, sont **identiques**. La
  comparaison se fait en jsonb ; les colonnes générées des lignes de vente (`net_amount`,
  `tax_amount`, `line_total`) valent NULL dans un trigger BEFORE et sont ignorées, puisqu'elles
  découlent des colonnes comparées.

Un UPDATE hors de cette fonction est refusé, ce que vérifie un test.

`rebuild_product_stock` (`python -m app.cli rebuild-stock`) applique la même règle : il
retrouve le stock, le CMP et l'attente à l'identique, avant comme après la valorisation. Un
test le vérifie (`rebuild_stock(...) == []`).

### 4. Livraison et dette fournisseur

Une livraison peut mêler des lignes avec et sans prix. **Le total, la dette et le paiement ne
couvrent que les lignes au prix connu.** Une livraison sans aucun prix n'ouvre ni dette ni
paiement (`debt_id` `null`) et dit « le prix d'achat reste à renseigner : rien n'est dû pour
l'instant ».

Renseigner le prix plus tard **ne crée pas** de dette après coup. Ce que l'on doit au
fournisseur se saisit à part, par une dette manuelle (ADR 0029) : le prix d'achat sert au
bénéfice, la dette reflète ce qui a été convenu avec le fournisseur.

### 5. Écrans

- **Champ commun.** « Prix d'achat (facultatif) », avec l'aide « Laissez vide si vous ne le
  connaissez pas : le bénéfice sera calculé quand le gérant l'aura renseigné. » Il figure dans
  « Nouvel article » (y compris créé au scan, pendant une livraison), dans chaque ligne de
  « Recevoir une livraison » (avec « Le total ne compte que les articles dont le prix d'achat
  est connu ») et dans l'entrée de stock manuelle.
- **Fiche de l'article.** Le gérant voit un encart « Prix d'achat à renseigner » et le
  formulaire. Le gain n'est plus calculé sur un coût inconnu : la tuile dit ce qui manque.
- **« À compléter »** (`/inventory/a-completer`, `costs:read` + `inventory:read`) liste les
  articles qui ont encore un mouvement à coût inconnu. Les articles revenus à zéro y restent,
  car leurs ventes attendent leur prix. On y arrive par l'écran Stock et par l'avis de l'écran
  Argent.

### 6. Le passé

- **Les PDF déjà exportés ne changent pas.** Un fichier est un instantané, daté, de ce qui
  était connu au moment de l'export ; `export_files` n'est jamais réécrit. Un PDF refait
  après la valorisation montre le bénéfice complet.
- **Les rapports d'une période passée se recalculent.** Après le prix, les faits des jours
  touchés sont réécrits (`cost.valued`) : le bénéfice d'un mois déjà clos peut **monter ou
  baisser**, puisqu'il comprend désormais des ventes qui en étaient sorties. C'est voulu : le
  rapport dit enfin la vérité, et l'avis « Bénéfice incomplet » prévenait que le chiffre
  n'était pas définitif. Le journal d'activité garde la trace de la valorisation, avec sa date.
- **Les articles au prix connu ne changent pas** : aucune ligne n'est marquée, le CMP et les
  chiffres sont identiques à avant ce lot. Le passage de `unit_cost_required` à l'acceptation
  est le seul changement de contrat visible, dans `test_cmp_formula.py`.

## Conséquences

- **Routes.** Deux routes nouvelles :
  - `GET /inventory/cost-pending`, dans `READ_ROUTES` ;
  - `POST /inventory/products/{id}/purchase-cost`, classée `Critical` dans
    `commit_failure_registry.py`, présente dans `CROSS_TENANT_ROUTES` (404 pour une autre
    entreprise) et dans `COST_ROUTES` (réponse masquée par `costs.mask`).
- **Événement.** Un onzième type, `cost.valued`, est ajouté à la liste fermée du § 4 de
  `CLAUDE.md`.
- **Coût du rejeu.** Le rejeu porte sur le journal d'**un** article : son coût suit le nombre
  de mouvements de cet article, sous son seul verrou.
- **Retour arrière de la migration.**
  - Le downgrade remet les fonctions de la révision 0024 et retire les colonnes.
  - Le CHECK des événements revient en `NOT VALID` : les lignes `cost.valued` déjà écrites
    restent.
  - Les lignes encore à coût inconnu gardent leur coût timbré, c'est-à-dire le CMP du moment,
    souvent 0 : il faut les valoriser **avant** de redescendre.

## Tests

- `tests/integration/test_unknown_purchase_cost.py` (15) :
  - création sans prix ;
  - 0 F voulu ;
  - livraison mixte, et livraison sans aucun prix ;
  - mouvement sans prix ;
  - vente hors du bénéfice (Argent, aperçu, tableau de bord) ;
  - retour marqué puis valorisé ;
  - valorisation complète : stock, CMP, ligne de vente, fiche, Argent, liste vidée, rebuild
    identique, audit, événement, faits réécrits ;
  - rejeu mixte au CMP ;
  - retour à zéro ;
  - prix déjà connu (409) ;
  - concurrence (un 200, un 409) ;
  - droits (403 au vendeur) ;
  - isolation (liste vide et 404) ;
  - UPDATE direct refusé par la base.
- Registres : `test_cost_fields_registry.py` (`COST_FLAGS`, `COST_ROUTES`),
  `test_list_routes_cross_tenant.py`, `test_route_cross_tenant.py`,
  `commit_failure_registry.py` ; cas unitaire remplacé dans `test_cmp_formula.py`.
- Vitest :
  - `new-product-form.test.tsx` : vide = `null`, 0 = `"0"`, aide affichée ;
  - `purchase-cost.test.tsx` ;
  - `delivery-form.test.tsx`.
- e2e : `e2e/costs.spec.ts`. Une personne qui ajoute des articles en crée un sans prix
  d'achat ; le gérant le renseigne dans « À compléter » ; la fiche affiche « Acheté 350 F ».

## Fin du lot (bloc A)

Vérifications sur la pile G → P → A :

- suite backend complète : 3 343 tests, tous verts sauf 5 qui dépendent du `.env` du poste (photos, notifications, `subscriptions_daily`, balayage des photos, mailer STARTTLS), en échec aussi sur `main` ;
- `make lint` (ruff, format, mypy strict) et `make check-generated` : verts ;
- `make front-check` : 705 Vitest, build vert ;
- `make maquette-check` : 41/41 ;
- e2e des écrans touchés (coûts, stock, articles, argent, fournisseurs, scan, commerçant,
  photos, accès, droits, PDF du comptable, pilotage, ventes, retours, accessibilité) :
  60 verts, 6 sautés (conditionnels), 1 échec dans `photos.spec.ts` : le toast de succès de
  sonner (contraste 4,25, défaut connu, hors du lot) encore visible pendant la passe axe ;
  `photos.spec.ts` rejoué seul : vert ;
- fuite inter-tenant et intégrité T1–T40 : vertes en CI sur #115 et #116 ;
- parcours sur site : le libellé « Prix d'achat (facultatif) » y est repris.

Reste en dehors du lot, sans changement : l'**import** d'articles exige toujours un
« Coût unitaire » (ou un « Prix d'achat ») pour un stock initial (`initial_cost_required`).
