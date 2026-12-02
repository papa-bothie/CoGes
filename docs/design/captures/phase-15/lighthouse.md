# Lighthouse — accessibilité de la vitrine et des écrans de la maquette v2

Mesuré par `make lighthouse` (Lighthouse 13.5.0, Chromium de Playwright, entreprise `maquette`, thème clair ; 390 px pour l'écran 26). Seuil : 95.

| Écran | Page | Score | Audits non réussis |
|---|---|---|---|
| 00 Vitrine (page d'accueil publique) | `/` | 100 | — |
| 00b Vitrine sur téléphone (390 px) | `/` | 100 | — |
| 00c Conditions d'utilisation et de vente | `/conditions` | 100 | — |
| 00d Politique de confidentialité | `/confidentialite` | 100 | — |
| 00e Conditions sur téléphone (390 px) | `/conditions` | 100 | — |
| 25 Connexion | `/login` | 100 | — |
| 01 Accueil | `/dashboard` | 100 | — |
| 02 Nouvelle vente | `/sales/new` | 100 | — |
| 03 Liste des ventes | `/sales` | 100 | — |
| 04 Détail d'une vente | `/sales/{sale}` | 100 | — |
| 05 Reçu | `/sales/{sale}/receipt` | 100 | — |
| 06 Retour d'articles | `/sales/{sale}/returns/new` | 100 | — |
| 07 Liste des articles | `/products` | 100 | — |
| 08 Fiche article | `/products/{product}` | 100 | — |
| 09 Nouvel article | `/products/new` | 100 | — |
| 10 Corriger le stock | `/inventory/adjust` | 100 | — |
| 11 Recevoir une livraison | `/inventory/receive` | 100 | — |
| 12 Rayons | `/products/categories` | 100 | — |
| 13 Clients et fournisseurs | `/customers` | 100 | — |
| 14 Fiche client | `/customers/{customer}` | 100 | — |
| 15 Ajouter une personne | `/customers/new` | 100 | — |
| 16 Fiche fournisseur | `/suppliers/{supplier}` | 100 | — |
| 17 L'argent | `/finance` | 100 | — |
| 18 Encaisser une dette | `/finance/collect` | 100 | — |
| 19 Payer un fournisseur | `/finance/pay` | 100 | — |
| 20 Dépenses | `/finance/expenses` | 100 | — |
| 21 Entrées et sorties | `/finance/cash` | 100 | — |
| 22 Conseils | `/insights` | 100 | — |
| 23 Alertes | `/notifications` | 100 | — |
| 24 Réglages : ma boutique | `/settings` | 100 | — |
| 24b Réglages : personnes | `/settings/people` | 100 | — |
| 24c Réglages : qui peut faire quoi | `/settings/rights` | 100 | — |
| 24d Réglages : historique | `/settings/history` | 100 | — |
| 24e Réglages : fichiers Excel | `/settings/files` | 100 | — |
| 26 Sur téléphone (accueil, 390 px) | `/dashboard` | 100 | — |
| D1 Devis | `/sales/quotes` | 100 | — |
| D2 Nouveau devis | `/sales/quotes/new` | 100 | — |
| D3 Fiche d'un devis | `/sales/quotes/{quote}` | 100 | — |
| L1 Livraisons | `/sales/deliveries` | 100 | — |
| L2 Bon de livraison | `/sales/deliveries/{delivery}` | 100 | — |

Tous les écrans atteignent 95 ou plus.
