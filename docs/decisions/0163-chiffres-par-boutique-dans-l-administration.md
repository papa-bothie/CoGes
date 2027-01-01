# 0163 — Chiffres par boutique dans l'administration : articles, photos, dernière vente

- **Date** : 2027-01-01
- **Phase** : prompt 58, bloc B (amende 0089, complète 0091, 0093, 0162)
- **Statut** : acceptée
- **Décideur** : utilisateur (prompt 58, puis conversation du 2027-01-01)

## Contexte
L'équipe ne sait ni quelles boutiques approchent de la limite d'articles (ADR 0162), ni
lesquelles ont cessé de se servir de CoGes. L'ADR 0089 tenait hors de l'administration toute
donnée commerciale, même agrégée : le rôle `coges_app_platform` ne lit aucune table de vente
ni d'article. Le prompt demandait aussi le nombre de ventes du mois.

## Options envisagées
1. **La date de la dernière vente confirmée, sans aucun nombre de ventes (retenue)** : elle
   suffit à repérer une boutique arrêtée, et le propriétaire n'a pas l'usage du reste.
2. Nombre de ventes du mois, seul ou avec le mois précédent : écarté par le propriétaire.

## Décision
- Par boutique : articles actifs (avec la limite s'il y en a une), nombre de photos, date de la
  dernière vente **confirmée** (`sales.status = 'confirmed'` : ni brouillon, ni vente annulée).
- À côté de la date : « aujourd'hui », « il y a 1 jour », « il y a N jours », en jours du
  calendrier de la boutique. **« jamais »** pour une boutique sans vente confirmée.
- La liste se trie par dernière vente, **les plus inactives en premier** : « jamais », puis la
  date la plus ancienne. Elle se trie aussi par nombre d'articles.
- Une fonction dédiée rend ces trois valeurs, et rien d'autre. `coges_app_platform` peut
  l'appeler ; il ne lit toujours aucune table commerciale.

## Conséquences
- L'ADR 0089 est amendé sur ce seul point : deux nombres et une date par boutique.
- Aucun nombre ni montant de ventes n'est calculé, rendu par l'API ou affiché.
- `company_usage(uuid[])` appartient à `coges_billing` (NOLOGIN, sans BYPASSRLS) : elle passe d'une
  boutique à l'autre en posant `app.company_id`, puis rend à l'appelant son contexte. La RLS reste
  la barrière ; `coges_app` n'a pas le droit de l'appeler. Aucun rôle nouveau sur Neon.
- Les chiffres se calculent à la lecture. Trier par usage lit toutes les boutiques qui répondent
  à la recherche ; un test borne la lecture de 500 boutiques à une seconde. Au-delà, un relevé de
  nuit sera à décider.
- La politique de confidentialité ne mentionne pas encore ces chiffres : à ajouter au bloc T.
