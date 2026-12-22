# 0151 — Listes déroulantes, dépenses, encaisser après recherche, périodes, ticket et QR code

- **Date** : 2026-12-22
- **Phase** : prompt 51 (blocs L, D, C, P, T, Q, Z)
- **Statut** : acceptée
- **Décideur** : utilisateur (via AskUserQuestion, 22 décembre 2026) ; le reste est tranché par le prompt

Une seule décision pour tout le lot : chaque bloc complète sa section à sa PR.

## Décisions du 22 décembre 2026

| Question | Choix retenu | Autre option écartée |
|---|---|---|
| Où ranger la note d'une dépense | Nouvelle colonne `expenses.note` (120 caractères, facultative) ; `label` garde le nom du type | Réutiliser `label` (anciennes et nouvelles valeurs mêlées) |
| « TVA non applicable » sur le devis | Le devis prend le même bloc que la facture (Sous-total, TVA 0 F, Total) | Devis inchangé |
| Livraison du lot | Une PR par bloc, empilées, poussées au fil ; aucune fusion par Claude | Tout en local jusqu'à la fin |
| Groupes de 5 choix ou plus hors du prompt | Question restée sans réponse ; plan validé le même jour : **seuls les filtres des listes** passent en liste déroulante | Raisons de correction, raisons de retour, rôles en listes |

## L — Listes déroulantes

**Composant unique** : `components/kit/dropdown.tsx` (`Dropdown`, `DropdownAction`).

- Bouton qui montre le choix ; nom accessible « Libellé : choix » ; `aria-haspopup="listbox"`
  et `aria-expanded`. Flèche bas ou haut sur le bouton ouvre la liste.
- Liste `role="listbox"`, options `role="option"` + `aria-selected`, option active par
  `aria-activedescendant` ; flèches, Début, Fin, Entrée ou Espace pour choisir, Échap pour
  fermer (focus rendu au bouton par Radix), première lettre : choix suivant qui commence par
  elle, en boucle, sans accent.
- Recherche dès 8 choix (`DROPDOWN_SEARCH_FROM`), par `matchesText` (sans accent ni
  majuscule), sur le chemin complet d'une sous-catégorie (« Boissons › Jus »).
- Sur téléphone (`useIsPhone`, sous 640 px) : panneau du bas (`Sheet`) titré par le libellé,
  lignes de 56 px ; ailleurs, `Popover` à la largeur du bouton.
- `variant="field"` (formulaire : libellé au-dessus, bouton pleine largeur) ou
  `variant="filter"` (pilule teintée quand un choix est posé, croix « Retirer le filtre … »).
- `emptyOption` : le choix `null` en tête (« Sans catégorie », « Toutes ») ; `footer` : une
  action sous la liste qui reçoit `close` (« + Nouvelle catégorie »).
- `CategoryFilter` (prompt 50) repose dessus ; `FilterChips` passe seul en liste
  au-delà de 4 choix (« tout » compris, `MAX_CHIPS`).

**Formulaire d'article** (création et modification) : « Vendu par » liste les 11 unités avec
leurs mots (`labels.products.unitChips`) ; « Catégorie » passe par `CategoryField`
(`components/products/category-field.tsx`), partagé par les deux écrans : sous-catégories
sous leur parent, « Sans catégorie » en tête, « + Nouvelle catégorie » (droit
`categories:create`) qui ferme la liste, ouvre le champ du nom, crée la catégorie et la
choisit sans quitter le formulaire (montrée avant même que la liste soit relue). Le
formulaire de modification prend le libellé « Vendu par » (il disait « Unité »).

**Inventaire** des groupes de puces, tuiles ou boutons alignés qui servent à choisir ou à
filtrer (lu le 22 décembre 2026) :

| Écran | Groupe | Choix | Décision |
|---|---|---|---|
| Nouvel article, Modifier un article | Vendu par | 11 | **Liste** |
| Nouvel article, Modifier un article | Catégorie | variable | **Liste** (`CategoryField`) |
| Stock, Vendre | Catégorie ▾ | variable | **Liste** (déjà, prompt 50 ; sur le composant commun) |
| Ventes | État (Toutes, Payées, Pas encore payées, Avec retour, Annulées) | 5 | **Liste** |
| Ventes | Période (Aujourd'hui, Hier, Semaine, Mois) | 4 | Puces |
| Livraisons | Statut | 5 | **Liste** |
| Devis | Statut | 5 | **Liste** |
| Toutes les dettes | Statut (Tous + 4) | 5 | **Liste** (`FilterChips`) |
| Toutes les dettes | Tiers (Tous, Clients, Fournisseurs) | 3 | Puces |
| Toutes les dettes | En retard seulement | 1 | Puce |
| Stock › Tous les mouvements | Type de mouvement (Tous + 7) | 8 | **Liste** (`FilterChips`) |
| Toutes les dépenses | Type de dépense (Tous + types) | variable | **Liste** au-delà de 3 types (`FilterChips`) |
| Stock | Tous, À surveiller, Bientôt épuisés, Épuisés | 4 | Puces (exemple du prompt) |
| Dépôt | Tri (quantité, état) | 2 | Puces |
| Argent | Aujourd'hui, Semaine, Mois | 3 | Puces |
| Entrées et sorties | Jour | 2 + calendrier | Bloc P |
| Conseils | Classement des meilleurs articles | 4 | Puces |
| Réglages › Fichiers | Période des ventes | 3 | Puces |
| Réglages › Boutique | Format du reçu (2), TVA (3) | ≤ 3 | Puces |
| Réglages › Personnes | Rôle | 3 + rôles créés | Puces (hors règle, plan du 22 décembre) |
| Exports PDF, transferts | Période (Jour, Semaine, Mois, Autre) ; lieu (3) | ≤ 4 | Puces |
| Vente : prix changé | Raison (4) | 4 | Puces |
| Retour | Raison (5) | 5 | Puces (hors règle, plan du 22 décembre) |
| Corriger le stock | Raison (7 tuiles à icône) | 7 | Tuiles (hors règle, plan du 22 décembre) |
| Livraison | Échéance (7, 15, 30 j) | 3 | Puces |
| Livraison | Fournisseur | variable | `SearchList` au-delà de 10 (prompt 50) |
| Types de dépense | Nature (fixe, variable) | 2 | Puces |
| Payer, encaisser, vendre, retour, livraison, dépense | Moyen de paiement | 3 à 6 | Gros boutons à logo (exception du prompt) |
| Dépenses | Pour quoi ? | variable | Bloc D |

Ne sont pas des choix : les puces « + article » des livraisons et des transferts (chacune
ajoute une ligne), les étiquettes d'état.

L'adresse ne change pas (`?state=`, `?status=`, `?type=`, `?category=`), ni les brouillons
(ADR 0101) : la liste écrit la même valeur que la puce qu'elle remplace.

**Tests** : `components/kit/dropdown.test.tsx` (nom accessible, clic, clavier, première
lettre, recherche dès 8 sans accent et sur le chemin, aucun résultat, `null`, filtre et
croix, action du bas, panneau du téléphone) ; formulaire d'article (11 unités, unité et
catégorie choisies, nouvelle catégorie créée et choisie) ; filtres du stock ; e2e
`listes-deroulantes.spec.ts` à 360 px avec axe (nouvel article, ventes, mouvements,
dettes, puces du stock), parcours existants mis à jour.
