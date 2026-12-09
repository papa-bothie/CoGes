# 0147 — TVA ajoutée pour les clients entreprises

- **Date** : 2026-12-09
- **Phase** : prompt 48, bloc V
- **Statut** : acceptée (complète les ADR 0022, 0066, 0101, 0107, 0119, 0136 ; amende le libellé de Réglages)
- **Décideur** : propriétaire (via AskUserQuestion le 9 décembre 2026 : garder le calcul et corriger le mot ; case « Exonéré de TVA » ; arrondi au franc pour les ventes entreprises seules)

## Contexte
Une seule bascule de boutique, `settings.tax_enabled`, décidait de la TVA pour tout le monde. Pour
facturer la TVA à un seul client entreprise, le gérant devait changer les fiches des articles.

## Inventaire : la TVA avant ce lot
| Endroit | Ce qui se passait |
|---|---|
| Ligne de vente (`sale_items`) | Taux figé sur la ligne ; colonnes **calculées** en base : `net_amount = round(qty × prix − remise, 2)`, `tax_amount = round((qty × prix − remise) × taux, 2)`, `line_total = net + tax`. La TVA **s'ajoute** au prix affiché. |
| Brouillon, ajout d'une ligne | `_line_tax_rate` : taux de l'article si `tax_enabled` (absent = activé), sinon 0. |
| Confirmation | Taux relu et figé (`_tax_rate_for`), puis `sale_items_frozen`. |
| Remise de ligne | TVA sur le montant **après** remise (même formule). |
| Prix libre (ADR 0107) | `unit_price` = prix appliqué ; la TVA s'ajoute dessus. |
| Devis (ADR 0136) | Mêmes colonnes calculées sur `quote_lines`, même taux (`sales_service.line_tax_rate`) ; remise globale répartie en Python (`quotes/discount.py`, même arrondi). |
| Retour | `_refund_amounts` : prorata du hors-taxe, TVA `round(net × taux, 2)`. |
| « Corriger une vente » (ADR 0119) | Brouillon recopié, taux **relus** à la copie. |
| Ticket, facture A4, devis PDF | Ligne « TVA » quand `tax_total > 0`, puis « Dont TVA : … » ou « TVA non applicable ». |
| Bon de livraison | Aucun prix : sans objet. |
| TVA collectée | `analytics/overview.tax_total` (API), export des ventes (colonne TVA), PDF des ventes du comptable (`report.taxes`). Pas de ligne dédiée sur l'écran « Argent ». |
| Réglages | « Appliquer la TVA — Activé : les prix **contiennent** la TVA » : **le mot était faux** (la TVA s'ajoute). |

**Taux « non renseigné » ou 0 voulu ?** Indistinguables (`default_tax_rate` vaut 0 dans les deux
cas). Le propriétaire a choisi une case « Exonéré de TVA » sur l'article (`products.tax_exempt`).

## Décision
### Trois modes (`settings.tax_mode`)
| Mode | Libellé | Effet |
|---|---|---|
| `none` | « Pas de TVA » | Taux 0 partout (comme `tax_enabled = false`). |
| `all` | « TVA ajoutée aux prix, pour tous les clients » | **Inchangé** : taux de l'article, au centime. Le prompt disait « comprise » ; le calcul est gardé et le mot corrigé. |
| `business` | « TVA ajoutée seulement pour les clients entreprises » | Nouveau (ci-dessous). |

La révision 0057 écrit `tax_mode` d'après `tax_enabled` (absent ou vrai ⇒ `all`, faux ⇒ `none`) :
rien ne change pour une boutique existante. Le service tient `tax_enabled` d'accord avec le mode
(`business` ⇒ faux) pour une API plus ancienne (retour arrière sans taxer personne par erreur).
`/auth/me` rend `company.tax_mode`. « Taux par défaut » inchangé.

### Mode « clients entreprises »
- **Client** : `customers.vat_liable` (« Facturer avec TVA (client entreprise) »), `ninea` (30),
  `trade_register` (40). Écrits par qui a `customers:update` (à la création aussi : sinon 403),
  journal d'audit critique à chaque changement. Mention « TVA » dans la liste (`PersonRow.vat_liable`).
  Champs montrés dans ce mode seulement.
- **Vente** : `sales.with_vat` ; prérempli d'après le client (`create`, changement de client),
  modifiable par `PATCH /sales/{id}` `{"with_vat": …}` pour cette vente seulement (422 hors de ce
  mode). Sans client : `false`. Le choix vit sur le brouillon serveur (ADR 0101 : la vente est un
  brouillon en base ; cocher avant le premier article ouvre ce brouillon).
- **Taux d'une ligne** (`app/core/vat.py`, `line_rate`) : vente sans TVA ⇒ 0 ; article exonéré ⇒ 0 ;
  taux de l'article s'il est > 0 ; sinon taux par défaut de la boutique.
- **Prix** : le prix affiché, et un prix libre tapé, sont hors taxe ; la TVA de la ligne porte sur
  le montant après remise.
- **Arrondi au franc par ligne** : `sale_items.tax_whole_franc` / `quote_lines.tax_whole_franc` ;
  les colonnes calculées deviennent `round(…, CASE WHEN tax_whole_franc THEN 0 ELSE 2 END)` (`SET
  EXPRESSION`, PostgreSQL ≥ 17) : seules les lignes « Avec TVA » sont arrondies au franc, aucune
  ligne existante ne change. La TVA de la vente est la **somme des TVA de ligne** (trigger
  existant), donc la somme des lignes est toujours égale au total ; le détail par taux
  (`tax_breakdown`) additionne les mêmes lignes. Ex. 3 × 111 F à 18 % : 59,94 ⇒ 60 F.
- **Serveur** : tout recalculé à la confirmation (mode relu, taux et arrondi figés) ; `with_vat`
  figé ensuite (`sales_with_vat_frozen`, `CG069`) comme les lignes (`sale_items_frozen`). Changer
  plus tard le client, le taux de l'article ou les réglages ne change aucune vente confirmée.
- **Encaissement** : TTC encaissé, mixte compris ; le reste à crédit est une dette TTC.

### Partout où la vente est relue
- Ticket et facture A4 (écran et PDF) : Total HT, « TVA (18 %) » par taux, Total TTC, montant en
  lettres du TTC ; NINEA et RC du client s'ils sont renseignés ; colonne « Total » des lignes en
  hors-taxe ; plus de « Dont TVA » sur ces pièces.
- Reçu de règlement et relevé : montants des dettes, donc TTC, sans changement de code.
- Retour : prorata du hors-taxe, TVA au franc pour ces lignes (`vat.tax_of`), remboursement TTC.
- « Corriger une vente » : le brouillon garde `with_vat` ; les taux suivent la règle.
- Devis : `quotes.with_vat` (case préremplie d'après le client, envoyée par l'écran, `tax_breakdown`,
  PDF HT/TVA/TTC), recopié à la duplication et à la transformation en vente.
- Bon de livraison : sans prix, inchangé.
- TVA collectée : les totaux existants (`overview.tax_total`, export des ventes, PDF des ventes)
  additionnent `sales.tax_total`, qui comprend cette TVA. Aucun rapport créé.

## Conséquences
- Révision 0057, ajouts seuls ; la descente remet l'arrondi au centime sur les lignes au franc
  (écart de moins d'un franc possible) et efface les colonnes : à n'utiliser qu'en secours.
- `SET EXPRESSION` réécrit `sale_items` et `quote_lines` à la migration (verrou le temps de la
  réécriture).
- Mode « pour tous » et « pas de TVA » inchangés (tests de non-régression).

## Tests
`backend/tests/integration/test_vat_business_customers.py` (10 000 HT → 1 800 → 11 800, remise, prix
libre, exonéré, taux par défaut, deux taux, arrondis, case décochée et cochée, sans client, mixte et
crédit, retour partiel, correction, devis converti et PDF, figé et `CG069`, trois modes, révision
aller-retour, droits, isolation, PDF relus par pypdf) ; Vitest `lib/vat.test.ts`,
`components/people/person-form-vat.test.tsx` ; e2e `e2e/tva-client-entreprise.spec.ts`.
