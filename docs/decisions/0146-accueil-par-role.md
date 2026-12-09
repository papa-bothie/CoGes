# 0146 — Accueil réglable par rôle : caisse, dettes clients, graphique

- **Date** : 2026-12-09
- **Phase** : prompt 48, bloc T
- **Statut** : acceptée (complète les ADR 0087 et 0099)
- **Décideur** : propriétaire (décisions du 9 décembre 2026 ; via AskUserQuestion : droit partagé avec la ligne la plus large)

## Contexte
L'accueil montrait la caisse à qui avait `analytics:read`, les dettes clients à qui avait `debts:read`,
et le graphique de la semaine à tout le monde, sans droit. Pour montrer la caisse à un vendeur, le
gérant devait lui ouvrir tout « Argent ».

## Décision
### Trois droits fins, qui n'ouvrent aucun écran
| Droit | Ce qu'il donne sur l'accueil | Ligne de la grille (groupe « Sur l'accueil ») |
|---|---|---|
| `dashboard:cash` | `cash_on_hand` | « Voir la caisse du jour » (`home_cash`) |
| `dashboard:receivables` | `receivables_open`, `receivables_customer_count`, `watch_debt` | « Voir le total des dettes clients » (`home_receivables`) |
| `dashboard:trend` | `revenue_trend` | « Voir le graphique des ventes de la semaine » (`home_trend`) |

- Verbes `cash`, `receivables`, `trend` ajoutés à `permissions_action_check` (comme `convert` en 0046).
- Serveur (`dashboard/service.py`, `RESTRICTED_FIELDS` à droits alternatifs) : `cash_on_hand` avec
  `analytics:read` **ou** `dashboard:cash` ; les trois champs des dettes avec `debts:read` **ou**
  `dashboard:receivables` ; `revenue_trend` avec `dashboard:trend` seul (sinon `null`, le schéma
  devient `list | null`). Un chiffre refusé vaut `null`, jamais 0, et n'est pas envoyé.
- Droits relus à chaque requête (ADR 0099) : un changement du gérant vaut au chargement suivant.
- Le support (lecture seule, ADR 0092) reçoit les trois, comme toute lecture.

### Droit partagé avec la ligne la plus large (choix du propriétaire)
« Voir l'argent » contient aussi `dashboard:cash` et `dashboard:receivables` ; « Encaisser une dette »
contient `dashboard:receivables`. Tant que la ligne large est cochée, la case de l'accueil l'est aussi
et ne se décoche pas (le mécanisme des droits partagés de l'ADR 0103) : la grille ne promet jamais de
cacher ce que l'accueil montre. L'intertitre le dit : « « Voir l'argent » les donne déjà ».
`AbilityRead.group` (`home`) range les trois lignes ; l'écran nomme le groupe.

### Valeurs de départ (révision 0056, données seulement)
Pour **chaque** rôle existant, système ou sur mesure, avec une ligne d'audit critique
(`diff.source = "0056"`, `added`) :

| Le rôle avait… | il reçoit… | parce qu'aujourd'hui il voyait… |
|---|---|---|
| `dashboard:read` | `dashboard:trend` | le graphique (sans condition) |
| `analytics:read` | `dashboard:cash` | la caisse |
| `debts:read` | `dashboard:receivables` | les dettes (« À surveiller », tuile) |
| gérant système | les trois | tout |

| Rôle par défaut | Avant (accueil) | Après (accueil) |
|---|---|---|
| Gérant | caisse, dettes, graphique | caisse, dettes, graphique (verrouillé : il voit tout) |
| Vendeur | graphique | graphique (`home_trend` coché) ; caisse et dettes à cocher |
| Comptable | caisse, dettes, graphique | les trois cochées (et données aussi par « Voir l'argent ») |

La matrice de l'ADR 0007 gagne `dashboard:trend` pour le vendeur et les trois droits pour le
comptable : chacun reste une somme exacte de lignes. Le retour arrière retire les trois droits et le
verbe ; le journal garde la trace.

### L'écran
- Tuile « Dans la caisse » : affichée dès que le serveur envoie le chiffre ; c'est un lien vers
  « Argent » seulement si cet écran est permis. Même règle pour « Les clients vous doivent » (lien vers
  « Encaisser » seulement si permis ; sans lien, le détail ne dit plus « · Encaisser »).
- Pas de tuile vide : un chiffre `null` ne donne pas de tuile. Le graphique disparaît quand il n'est
  pas permis ; la carte « À surveiller » prend la place. Le téléphone suit les mêmes règles.
- Écart assumé : un rôle sur mesure qui avait `debts:read` sans pouvoir encaisser voyait la dette dans
  « À surveiller » mais pas la tuile ; il voit désormais aussi la tuile, sans lien.

## Conséquences
- Tests : `tests/integration/test_dashboard_rights.py` (32 combinaisons de droits, gérant, rôles par
  défaut, effet sans reconnexion pour chaque ligne, ligne large qui garde sa case, aucun autre écran
  ouvert, isolation, révision aller-retour avec valeurs de départ et audit) ; Vitest
  `dashboard-view.test.tsx` et `rights-groups.test.tsx` ; e2e `accueil-par-role.spec.ts`
  (gérant coche puis décoche, vendeur à 360 px, axe).
- `e2e/rights.spec.ts` rétablit le comptable avec les trois lignes de l'accueil.
