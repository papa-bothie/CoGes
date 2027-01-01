# 0162 — Une limite d'articles actifs par offre, tenue par la base

- **Date** : 2027-01-01
- **Phase** : prompt 58, bloc L (complète 0091, 0125, 0132 ; même mécanisme que le plafond de comptes)
- **Statut** : acceptée
- **Décideur** : utilisateur (prompt 58, puis `AskUserQuestion` et conversation du 2027-01-01)

## Contexte
Pro et Business ne se distinguent que par des fonctions et un nombre de comptes. Le
propriétaire veut 500 articles actifs en Pro, sans limite en Business et Premium, sans rien
retirer aux boutiques déjà au-dessus. Trois points restaient ouverts : la date de départ
(les CGU 1.1 ne parlent pas de limite), un import qui dépasse, et le sur-site, qui n'a pas
d'administration pour accorder une exception.

## Options envisagées
1. **Départ avec les CGU 1.2 (retenue)** : ce bloc installe tout, aucune offre n'a de limite ;
   le bloc T pose 500 par une révision à part. Écartées : dès ce bloc (limite appliquée avant
   d'être écrite au contrat) ; nouvelles boutiques seulement (deux règles durables).
2. **Import au-dessus : tout refusé, avec le compte (retenue)**, comme toute erreur d'import
   (ADR 0041). Écartée : enregistrer les premières lignes.
3. **Sur site : limite de la licence et `--max-products` (retenue)**. Écartées : aucune
   exception ; aucune limite.

## Décision
- `plans.max_products` (NULL = sans limite, partout jusqu'au bloc T) et
  `subscriptions.max_products_override`. Limite d'une boutique = son exception, sinon celle de
  l'offre ; **une offre sans limite le reste**, même si une ancienne exception existe.
- Le trigger `products_plan_limit` (`coges_billing`, sous la RLS, verrou sur l'abonnement)
  refuse par `CG080` tout passage à « actif et non supprimé » de trop : création,
  réactivation, retour d'un article supprimé, quel que soit le chemin. Un article déjà actif
  se modifie toujours.
- L'API rend 409 `plan_product_limit_reached`. Un import annonce une seule fois combien
  d'articles passeraient, et n'écrit rien.
- Passer de Business à Pro au-dessus de la limite est **accepté** (droits acquis), alors que
  le même passage reste refusé pour les comptes (ADR 0091).
- L'exception se pose avec les droits acquis (profil `administrator`, raison, journal de la
  plateforme), ou par `activate-license --max-products` sur site.
- Les commerçants seront prévenus **par e-mail**, par le propriétaire, sans nouvelle
  acceptation des CGU ; l'article 15 sera réécrit en ce sens au bloc T.

## Conséquences
- Révision 0067, ajouts seuls. `coges_billing` lit quatre colonnes de `products` (`id`,
  `company_id`, `is_active`, `deleted_at`), juste de quoi compter.
- Les créations d'une même boutique limitée passent l'une après l'autre (verrou).
- `content/offres.json` porte `maxProducts`, comparé à `plans` par un test : la vitrine ne peut
  pas annoncer une limite que la base n'applique pas.
- Le nombre d'articles d'une boutique n'est pas montré à l'administration ici : c'est l'objet
  du bloc B, par une lecture qui ne rend que des totaux.
