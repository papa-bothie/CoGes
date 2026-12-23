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
| Sous-total du ticket (bloc T) | **Avant** remise, puis « Remise », TVA et Total : le calcul se lit ligne à ligne | Après remise, sans ligne « Remise » sur une vente |
| Relire le QR code dans les tests (bloc Q) | `zxing-cpp` dans le groupe `dev` du backend seulement (Apache 2.0) : PNG servi et image du PDF décodés | Lecteur du front (zxing-wasm) ; aucun décodage |
| Pavé du formulaire de dépense (retouche du 23 décembre) | **Masqué sur téléphone** (le champ ouvre le clavier numérique), gardé sur ordinateur à touches de 48 px | Retiré partout ; gardé partout (un écran et demi à faire défiler) |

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

## D — Enregistrer une dépense

**Révision 0062** (ajouts seuls, rétrocompatibles) :

- `expenses.note` (texte, 120 caractères au plus, `NULL` ou non vide, `expenses_note_check`).
  `label` garde le nom du type : les anciennes dépenses ne changent pas, la note est à côté.
- `expense_categories.icon` (clé du catalogue fermé, `^[a-z_]{1,32}$` en base, liste exacte
  dans le schéma `ExpenseIcon`), `hidden_at`, `deleted_at`.
- L'unicité du nom ne porte plus que sur les types vivants : index partiel
  `expense_categories_live_name_uq` à la place de `expense_categories_name_uq`. La descente
  renomme un retiré dont le nom a été repris (« (retiré xxxxxxxx) ») avant de reposer la
  contrainte ; testée en aller-retour.

**Serveur** :

- Montant borné à `999 999 999 999,99` (au-delà : 422, au lieu d'une erreur de la base) ;
  0 et négatif refusés comme avant. Une note faite de blancs vaut `null`.
- Le nom d'un type est comparé par `fold_text` : « ELECTRICITE » est le même type
  qu'« Électricité » (409 `expense_category_name_taken`).
- `uses_90d` (dépenses vivantes des 90 derniers jours) et `has_expenses` (au moins une
  dépense, supprimées comprises) sur chaque type de la liste, en deux requêtes groupées.
- Un type qui a porté une dépense **se cache** (`PATCH hidden`, audit critique), il ne se
  retire pas (409 `expense_category_has_expenses`). Un type sans dépense se retire
  (`DELETE`, suppression logique, audit critique) et revient par
  `POST /expense-categories/{id}/restore` dans les 10 minutes (ADR 0150 : `restore_conflict`
  si le nom a été repris, `restore_window_closed` après). Les deux sous `expenses:delete`.
- Concurrence : le retrait verrouille le type (`FOR UPDATE`), une dépense le lit
  `FOR SHARE` : aucune dépense ne tombe dans un type retiré.
- La note paraît dans les dernières dépenses (`expenses-summary`) et dans le PDF des
  dépenses (« Libellé · note »).

**Écran** : un seul formulaire (`components/finance/expense-form.tsx`) pour la page Dépenses
et la fenêtre de « Toutes les dépenses » :

1. « Pour quoi ? » : 4 types ou moins en tuiles dans l'ordre de création ; au-delà, les 4
   plus utilisés sur 90 jours (à égalité, le plus ancien) et « Autre type ▾ » ; un type
   caché n'y paraît pas ; « + Nouveau type » le crée et le choisit sur place ;
2. « Combien ? », pavé compris ; 3. « Payé avec », espèces d'abord ; 4. « Quand ? » ;
5. « Note (facultatif) », compteur « 16 / 120 ».

Le bouton dit « Enregistrer 15 000 F » ; grisé, la raison est écrite dessous (« Choisissez
pour quoi. », « Tapez le montant. », « Ce montant est trop grand. »). Après l'envoi :
« Dépense de 15 000 F enregistrée (Électricité) », montant et note vidés, type, moyen et
date gardés. Brouillon en version 2 (avec la note ; les brouillons de version 1 sont
ignorés). « Gérer les types de dépenses » : renommer, icône (13 choix), « Cacher » /
« Remontrer » ou « Retirer » avec « Annuler » (6 s).

Écart à l'ADR 0150 : dans la fenêtre des types, « … retiré » + « Annuler » s'affiche **dans
la fenêtre** (même texte, 6 s), pas en toast : sur téléphone, le toast passait sous la
fenêtre et ne recevait pas l'appui (constaté en e2e à 360 px).

## C — Chercher d'abord : encaisser, payer un fournisseur, corriger le stock

**Encaisser et payer un fournisseur** (`components/finance/settle-screen.tsx`) :

- Une recherche en haut (curseur dedans sur ordinateur, pas sur téléphone pour ne pas
  ouvrir le clavier), servie par la lecture existante `GET /analytics/customers|suppliers
  ?owing=true&search=` : nom sans accent (`fold_text`, prompt 50) ou téléphone, parmi ceux
  qui doivent, 20 résultats. Aucune route nouvelle ; des tests épinglent nom, accents,
  téléphone, « ne doit rien » et l'isolation. Correctif trouvé en e2e : avec une
  recherche, `list_people` reclassait par retard puis par nom et perdait la pertinence du
  Référentiel ; le nom tapé en entier passe maintenant en tête (ADR 0050), le retard
  départage ensuite. Sans recherche, l'ordre de l'écran 13 ne change pas.
- Sous la recherche, tant qu'on n'a rien tapé : « Les plus en retard », 5 au plus, dans
  l'ordre de l'ADR 0140 et 0144 (le plus en retard, puis la plus vieille dette ou
  l'échéance la plus proche), chacun avec ce qu'il doit et son retard ou son échéance.
- Rien n'est choisi d'avance, même avec un seul nom. `?customer=` / `?supplier=` choisit
  directement ; « Changer de client » (ou « de fournisseur ») revient à la recherche. Le
  panneau de règlement (prompt 47) ne change pas.
- Personne ne doit : « Aucune dette à encaisser » (« Aucun fournisseur à payer ») ; aucun
  résultat : « Personne ne vous doit sous ce nom » (« Vous ne devez rien sous ce nom »).
  La liste longue (100 noms) n'est plus affichée ; elle reste lue pour les raccourcis et
  le total en tête.

**Corriger le stock** : `GET /inventory/stock/correction-shortcuts` (`inventory:read`,
coûts masqués comme `/inventory/stock`) rend 5 articles suivis : épuisés puis les plus bas
par rapport à leur seuil (l'ordre de l'accueil, `stock_to_watch`), sinon les derniers
corrigés (`adjustment` ou `loss`, chacun une fois, le plus récent d'abord), avec `kind`
`urgent` · `recent` · `none` pour le titre. La recherche du prompt 50 (nom, référence,
code-barres, scanner, douchette) ne part qu'une fois quelque chose tapé. Aucun article
d'office : « Choisissez un article à gauche. » ; `?product=` et `?place=reserve` comme
avant. Un article jamais reçu n'a pas de ligne de stock : il n'est pas « épuisé ».

Écart à la maquette : les écrans 10, 18 et 19 n'ont plus de liste longue ni d'article ou
de personne choisis d'office (noté dans les écarts de `maquette-check`).

## P — Entrées et sorties par jour, semaine ou mois

- **Un seul calcul.** `GET /api/v1/analytics/cash` accepte `from` et `to` (jours du fuseau
  de la boutique, 31 jours au plus : `period_too_long` ; inversée : `period_inverted`) à
  côté de l'ancien `day`, qui devient une période d'un jour et répond à l'identique. Les
  bornes passent par `_bounds` comme les autres lectures (ADR 0034).
- **Totaux et jours** : entré, sorti, différence et net par moyen sur toute la période,
  par `cash_summary` et `cash_by_method` inchangés ; `days[]` (plus récent d'abord) vient
  de `daily_cash`, même règle (ni compensation, ni annulé, ni annulation). Le total de la
  période est la somme des jours (testé).
- **Lignes par pages** (`page`, `page_size` ≤ 100, 50 par défaut), annulées et annulations
  comprises comme avant ; `total_lines` et `truncated` disent s'il en reste. La limite de
  500 lignes d'un jour disparaît : la page suivante se demande avec « Voir N lignes de plus ».
  Écart assumé : la réponse gagne `period_from`, `period_to`, `days`, `page`, `page_size`,
  `total_lines` ; `day` reste (premier jour de la période).
- **Écran** : « Jour · Semaine · Mois » (3 choix, en puces), « ‹ » et « › » (jamais après
  aujourd'hui, le bouton est désactivé), le nom de la période (« Aujourd'hui », « Mardi 15
  décembre », « Semaine du 14 au 20 décembre » de lundi à dimanche, « Décembre 2026 »),
  « Choisir une date ». En semaine et en mois, les lignes sont groupées par jour local avec
  « Entré … · Sorti … » du jour ; en jour, la liste reste celle de la maquette 21.
  « Annuler » ne change pas.
- **Adresse** : `?period=week&date=AAAA-MM-JJ` (`date` omise pour la période en cours,
  rien pour aujourd'hui). `from` est déjà le lien de retour (ADR 0082) et n'est pas pris.
  L'ancien `?day=` reste lu (`lib/cash-period.ts`).
- **PDF du comptable** : sur cet écran, le journal de caisse suit la période montrée
  (« Période : Semaine du … ») au lieu de redemander des dates ; le PDF lui-même (worker,
  ADR 0114) ne change pas. Les autres écrans gardent leur choix de période.
- Tests : `test_cash_periods.py` (semaine à Dakar avec 23 h 55 la veille et 00 h 05 le
  lundi, mois, 31 jours, période inversée, ancien `day` = période d'un jour, ligne annulée,
  pages) ; Vitest (`lib/cash-period.test.ts`, `cash-view.test.tsx`, PDF à période fixée) ;
  e2e `entrees-sorties-periodes.spec.ts` à 360 px avec axe ; `back-links` et
  `accountant-pdf` adaptés.

## T — Ticket : logo plus grand, Sous-total, TVA et Total toujours

- **Bas de page commun**, une seule fonction de chaque côté : `sales.documents.total_rows`
  (PDF du ticket et de la facture A4) et `lib/vat.ts:totalRows` (écran et impression).
  Toujours, dans cet ordre : « Sous-total » (hors taxe, **avant** remise), « Remise »
  s'il y en a une, « Total HT » pour une vente « Avec TVA » (ADR 0147), puis la TVA :
  « TVA » à 0 F quand il n'y en a pas, sinon une ligne par taux (« TVA (18 %) »), puis le
  total (« TOTAL » sur le ticket, « Total » sur la facture, « Total TTC » avec TVA).
  **Décision du propriétaire (22 décembre 2026)** : le prompt dit « Sous-total après les
  remises de ligne » ; comme chaque ligne affiche déjà son montant remisé, le sous-total
  reste **avant** remise pour que Sous-total − Remise + TVA = Total se lise ligne à ligne
  (c'était déjà la forme du ticket quand il y avait une remise). « Remises » devient
  « Remise ».
- La mention « TVA non applicable. » et la phrase « Dont TVA : … » disparaissent de la
  facture (écran et PDF) **et du devis** (choix du propriétaire), qui prend le même bloc
  (sa « Remise globale » reste à sa place). Les ventes avec TVA gardent leur détail par
  taux, NINEA et RC. Aucun calcul ne change : tout est lu sur les lignes figées.
- **Logo du ticket de vente** : 60 % de la largeur (48 mm sur 80), 25 mm de haut au plus,
  proportions gardées, en niveaux de gris ; jamais agrandi au-delà de 203 points par pouce
  (`pdf.logo(min_dpi=pdf.THERMAL_DPI)`) : un petit logo reste petit plutôt que flou. À
  l'écran : `max-w-[60%] max-h-[25mm]`, une image n'est jamais agrandie au-delà de sa
  taille. Le logo enregistré fait 512 px au plus (ADR 0111), soit 64 mm à 203 points par
  pouce : assez pour les 48 mm. Le bon de retour et le reçu de règlement gardent leur
  petit logo (`ticket_header(large_logo=False)`, `TicketHeader largeLogo`).
- Tests : `test_ticket_totals.py` (sans TVA : TVA 0 F ; remise ; TVA pour tous à deux
  taux ; client entreprise avec Total HT, taux, TTC, NINEA et RC ; devis ; logo large,
  logo très haut, petit logo jamais agrandi, bon de retour inchangé), PDF relus par pypdf ;
  Vitest du ticket et de la facture ; e2e du ticket à 360 px (logo mesuré, axe clair et
  sombre).

## Q — QR code sur le ticket

- **Réglage** : `companies.settings["receipt_qr"]`, sans révision (les réglages sont déjà
  en JSON), vérifié par `app/core/receipt_qr.check_setting` dans `CompanyUpdate` et
  enregistré nettoyé : `{"kind": "none"}` (par défaut), `{"kind": "whatsapp", "number":
  "221771234567"}`, `{"kind": "google_review" | "link", "url": "https://…"}`, avec
  `caption` facultative. Réservé au gérant (`company:update`) ; le changement passe par le
  `PATCH /companies/me` existant, donc par son audit critique des réglages.
- **Liens** : `https://` seulement (ni `http:`, ni `javascript:`, ni `data:`), vers un
  site (un point dans le nom d'hôte), sans espace, caractère invisible, nom ni mot de
  passe, 300 caractères au plus. WhatsApp : le commerçant tape **le numéro seul**
  (indicatif prérempli « +221 »), CoGes fabrique `https://wa.me/<chiffres>` ; 8 à 15
  chiffres sans zéro de tête (E.164). Phrase sous le QR code : 40 caractères au plus,
  imprimée comme du texte (échappée dans le PDF, texte React à l'écran). Les mêmes règles
  sont reprises au front (`lib/receipt-qr.ts`) pour le dire avant d'envoyer ; le serveur
  reste l'autorité.
- **Fabrication** : l'encodeur QR de ReportLab, déjà installé (aucune dépendance
  d'exécution, aucun appel sur Internet), correction d'erreur M, marge de quatre modules,
  PNG noir et blanc à modules entiers. Sur le ticket PDF : environ 25 mm de côté, un nombre
  **entier** de points d'imprimante (203 par pouce) par module, pour rester net.
- **Routes** : `GET /companies/me/receipt-qr` (tout utilisateur de l'entreprise, qui
  imprime des tickets ; 404 `receipt_qr_not_set` sans réglage ; `Cache-Control: private,
  no-cache` et `ETag` tiré du lien : 304 tant qu'il ne change pas) et
  `GET /companies/me/receipt-qr/preview?kind=&number=&url=` (gérant ; aperçu d'un réglage
  pas encore enregistré, rien n'est écrit, 422 `invalid_receipt_qr`). Le reçu
  (`ReceiptCompany`) gagne `qr_url` et `qr_caption`.
- **Où il s'imprime** : en bas du ticket de vente (écran, impression, PDF), au-dessus du
  message de bas de ticket, la phrase dessous. Ni la facture A4, ni le devis, ni le bon de
  retour, ni les reçus de règlement, ni les relevés.
- **Écran** : Réglages → Boutique, « QR code sur le ticket » : « Où mène le QR code ? »
  en quatre puces (`aria-pressed`), champ du numéro ou du lien, « Phrase sous le QR
  code » à compteur, aperçu à scanner avec son téléphone avant d'enregistrer.
- **Tests** : `test_receipt_qr.py` — les QR codes servis, l'aperçu et l'image extraite
  du PDF sont **décodés** par zxing-cpp (groupe `dev` seulement, licence Apache 2.0, jamais
  dans l'image de l'API ; décision du propriétaire), les quatre choix, 14 réglages refusés,
  phrase échappée et placée avant le message de bas de ticket, ticket sans réglage sans
  image, droits (vendeur lit, ne règle pas, pas d'aperçu), audit, chacune son QR code ;
  route classée dans `READ_ROUTES` ; Vitest (`lib/receipt-qr.test.ts`, réglages, ticket) ;
  e2e `ticket-qr.spec.ts` (régler puis voir sur le ticket à 360 px, 25 mm mesurés, axe
  clair et sombre ; lien en http refusé).

## Retouches du 23 décembre 2026 : dépense compacte, prix sans pavé

Demande du propriétaire, après le lot.

- **Formulaire de dépense compact** : carte de 560 px au plus sur ordinateur, le
  récapitulatif du mois reste à droite ; tuiles de type `ChoiceTiles size="compacte"`
  (icône et nom sur une ligne, 48 px, deux par rangée) ; champ montant de 56 px
  (`AmountField size="rendu"`) ; pavé à touches de 48 px (`NumericPad size="cible"`) sur
  ordinateur, masqué sous 640 px ; « Payé avec » étiré sur deux rangées (le nom se coupe
  seulement sur téléphone) et « Quand ? » sur une (`WhenChips stretch`) ; compteur de la note
  sur la ligne de son libellé ; espaces resserrés ; bouton d'envoi de 56 px. Mesures, du haut
  du formulaire au bas du bouton : 1 250 → 696 px à 360 px, 962 → 912 px à 1 280 px (le pavé
  reste). Toutes les cibles gardent 48 px.
- **« Changer le prix » sans pavé** : un seul champ montant, `inputMode="numeric"` ;
  validation, motif facultatif, confirmation du prix à 0 et « Revenir au prix habituel »
  inchangés. Éditeur ouvert : 738 → 472 px de haut à 360 px.
- **Tests** : Vitest (`ticket-line.test.tsx` : champ numérique et aucun pavé ;
  `expense-dialog.test.tsx` : tuiles d'une ligne, pavé masqué sur téléphone, bouton de
  56 px, compteur sur la ligne du libellé) ; écarts notés pour les écrans 02 et 20 de la
  maquette.

## Retouche du 23 décembre 2026 : « Gérer les types de dépenses »

Demande du propriétaire (sa capture : tout était trop grand, et l'ajout caché en bas).

- **Panneau** : 480 px au plus sur ordinateur, plein écran sur téléphone ; plus de zone qui
  défile dedans (la liste suivait `max-h-[50dvh]`) : le panneau entier défile ; colonne
  bornée à sa largeur (`grid-cols-[minmax(0,1fr)]`) ; croix de 48 px même à la souris.
- **Ajouter, en haut** : « Nouveau type » (48 px) et « Ajouter » sur une ligne ; dessous, un
  petit sélecteur Fixe / Variable (`SegmentedControl`) et la phrase « Fixe : revient chaque
  mois, comme le loyer. Variable : change d'un mois à l'autre. » ; « Elle revient » supprimé.
  La grille d'icônes s'ouvre au premier nom tapé. Le type ajouté paraît dans la liste et
  arrive **déjà choisi** dans le formulaire (`ExpenseForm picked`, mis à jour pendant le
  rendu, sans effet). Le message « Type de dépense ajouté. » est dans le panneau (un toast
  passerait dessous).
- **Lignes** de 56 px : icône de 32 px, nom, « Fixe » ou « Variable », crayon de 48 px ; par
  ordre alphabétique sans tenir compte des accents, « Autre » (ou « Autres ») en dernier
  (`sortExpenseTypes`, aussi dans « Autre type ▾ » du formulaire ; les quatre tuiles gardent
  leur ordre d'usage).
- **Icônes** : grille de quinze, au crayon et à la création, dans cet ordre : eau, électricité,
  loyer, repas, transport, salaire, téléphone, réparations, fournitures, impôts, banque,
  publicité, nettoyage, sécurité, autre. `landmark` (banque) et `sparkles` (nettoyage)
  entrent au catalogue fermé du schéma ; la colonne `expense_categories.icon` existait
  (révision 0062) et sa contrainte ne vérifie que la forme de la clé : **aucune révision**.
  L'icône est enregistrée sur le type à la création comme au crayon ; celle tirée du nom
  (`guessExpenseIcon`) n'est plus qu'une valeur de départ (et l'affichage des anciens types
  sans icône).
- **Au crayon** : renommer, changer l'icône, passer de fixe à variable tant que le type n'a
  pas de dépense (sinon « Ce type a des dépenses : il reste comme il est. ») ; « Retirer »
  avec « Annuler » sans dépense, « Cacher » ou « Remontrer » avec.
- **Tests** : `test_a_type_has_an_icon` (banque et nettoyage acceptés) ; Vitest
  (`expense-icons.test.ts`, `expense-form.test.ts`, panneau : ordre, ligne de 56 px, ajout en
  haut, icône proposée puis choisie, fixe ou variable au crayon, type caché) ; e2e
  `depenses.spec.ts` à 360 et 1 280 px (plein écran ou 480 px, liste sans défilement propre,
  ajout avant la liste, icône au crayon, cibles de 48 px, type déjà choisi, axe).
