# 0145 — Icônes des moyens de paiement

- **Date** : 2026-12-08
- **Phase** : prompt 47, bloc I
- **Statut** : acceptée
- **Décideur** : utilisateur (le prompt fixe les six images) ; choix de détail pris selon la
  recommandation, comme demandé pour ce lot

## Contexte
Les moyens de paiement n'étaient que des mots. Le prompt 47 (bloc I) demande une icône à côté du
nom partout où un moyen s'affiche à l'écran, avec les six images déposées par le propriétaire
dans `frontend/public/payment/`, un cadre commun, un repli générique sans fichier, aucun SVG
avec script ou lien externe, aucune couleur en dur, et le texte seul dans les PDF et les pièces
imprimées.

## Les six fichiers
| Fichier | Moyen | Format | Poids |
|---|---|---|---|
| `especes.png` | `cash` | PNG 150 × 148 | 1 466 o |
| `wave.png` | `wave` | PNG 160 × 148 | 2 323 o |
| `orange-money.png` | `orange_money` | PNG 181 × 148 | 1 258 o |
| `virement.png` | `bank_transfer` | PNG 447 × 447 | 9 913 o |
| `carte.png` | `card` | PNG 447 × 447 | 8 777 o |
| `cheque.png` | `cheque` | PNG 447 × 447 | 4 588 o |

Les noms sont ceux du prompt. Aucun SVG, donc aucun script ni lien externe à refuser ; 38 Ko en
tout, chargés à la demande. Les images sont utilisées telles quelles (ni recadrées ni
recolorées).

## Options envisagées
1. **Composant commun `PaymentMethodIcon` + `PaymentMethodLabel` (retenu)** : un seul cadre
   (bord `border`, fond `bg-card`, coins de 6 px, `object-contain`), l'image décorative
   (`alt=""` dans un `aria-hidden`), le nom toujours écrit à côté. En `compact`, le nom est en
   `sr-only` et en infobulle (`title`).
2. Image dans chaque écran : cadres différents d'un écran à l'autre, et le repli recopié.

## Décision
- `components/kit/payment-method-icon.tsx` : `METHOD_IMAGES` (les six fichiers, testés),
  repli lucide `Smartphone` pour `mobile_money`, `Undo2` pour la compensation (`offset`),
  `Wallet` pour tout autre code ; `next/image` en `unoptimized` (fichiers déjà petits).
- Employé dans : les puces de paiement (caisse, encaisser, payer, livraison, dépense), le
  partage en plusieurs moyens (image à gauche du `<select>`, qui reste natif), le journal de
  caisse (par moyen et par ligne), l'historique du client et du fournisseur (paiements et
  « Ses reçus » / « Pièces de paiement »), la fiche d'une vente, « Dernières ventes ».
- « Dernières ventes » : `SaleRead.payment_methods` (liste seulement, sans changer de règle) :
  moyens encaissés à la confirmation, vivants, sans compensation, un par moyen, dans l'ordre
  des puces (les parts d'une vente ont la même heure, l'ordre de saisie n'est pas lisible) ;
  vide pour une vente à crédit ou corrigée. Icône seule, nom en `sr-only` et en infobulle.
- PDF, reçus, pièces et tickets imprimés : inchangés, le moyen y reste en texte.

## Conséquences
- Aucune migration ; un champ en lecture sur la liste des ventes (`payment_methods`), lu par
  une requête de plus par page (`finance_service.payment_methods_for_sales`).
- Tests : `test_sale_payment_methods.py` (ordre, crédit, correction, isolation) ; Vitest
  (nom accessible de chaque puce, images décoratives, repli sans fichier, mode compact) ; e2e
  `icones-paiement.spec.ts` à 360 px (images chargées, axe sans violation sur la caisse, le
  partage, « Dernières ventes », la fiche de vente, le journal de caisse).
- Une nouvelle image = une ligne de `METHOD_IMAGES` et son test.
