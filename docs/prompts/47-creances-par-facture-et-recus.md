# Prompt 47 — Créances par facture, reçus de règlement, relevé, relances, retards, fournisseurs, icônes de paiement

Branche de départ : `main` à jour. Testé, fusionné et déployé avant le lot suivant. Une PR par bloc, dans l'ordre S, M, R, A, E, I, Z.

Constat (lu dans le code le 7 décembre 2026) :
- Côté serveur, tout existe : chaque vente à crédit a sa **dette rattachée à sa facture** (`debts.sale_id`), et `POST /api/v1/payments` accepte des `allocations` dette par dette (montant par facture, refus au-delà du solde ou du versement, ADR 0055).
- Côté écran, « Encaisser » (`components/finance/settle-screen.tsx`) **répartit tout seul** le montant sur les dettes les plus anciennes (`lib/allocation.ts`, `splitAcrossDebts`) : on ne choisit pas les factures. Aucun document ne récapitule un règlement.

Décisions du propriétaire (7 décembre 2026) : retenus — choisir les factures réglées, reçu de règlement, relevé de compte du client, relance WhatsApp, retard visible, même chose pour les fournisseurs, icônes des moyens de paiement. Écartés pour l'instant : plafond de crédit visible, avance (trop-perçu) du client.

```
Créances par facture et reçus (depuis main à jour). Règles habituelles : ADR au prochain
numéro libre, tests d'abord (rouge puis vert), aucun service payant, ne jamais ouvrir ni
commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en français à la fin,
questions ouvertes par AskUserQuestion. Migrations : ajouts seuls, rétrocompatibles
(ADR 0083). Une PR par bloc : S, M, R, A, E, I, Z. Ne fusionne pas toi-même. Le serveur reste
l'autorité sur chaque montant (affectation ≤ solde de la dette, somme = versement) ; rien
de ce lot ne change la règle de calcul d'une dette, d'une caisse ou d'un bénéfice.

S. Encaisser : choisir les factures réglées, et voir les retards
- Sous le client choisi, la liste de ses factures non soldées (dettes ouvertes ou
  partiellement payées) : case à cocher, « Facture n° », date, montant de la facture,
  déjà payé, reste, et le RETARD (« en retard de 12 jours », texte + couleur, jamais la
  couleur seule) quand la date promise est dépassée ; « à payer le 15 déc. » sinon.
  Triée de la plus en retard à la plus récente.
- Par défaut (pour ne pas ralentir la caisse) : toutes cochées et le comportement actuel
  (plus anciennes d'abord). Cocher / décocher met à jour le montant proposé (somme des
  restes cochés). Montant tapé inférieur : il se répartit sur les factures COCHÉES dans
  l'ordre affiché, et chaque ligne montre ce qu'elle reçoit ; un lien « Ajuster » permet
  de taper le montant facture par facture (somme vérifiée avant l'envoi, refus clair
  sinon). Montant supérieur au total coché : refus clair (pas de trop-perçu).
- Envoi : `POST /payments` existant avec les `allocations` choisies, clé d'idempotence ;
  brouillon de saisie (ADR 0101) : les factures cochées et les montants ajustés entrent dans
  la liste blanche `settle-customer` / `settle-supplier`.
- Liste des clients qui doivent (gauche de l'écran) et fiche client : afficher le plus
  grand retard (« 12 jours de retard ») et trier par défaut sur le retard.
- Tests : choix d'une facture sur deux, montant partiel réparti sur les cochées, ajustement
  ligne par ligne, somme fausse refusée, trop-perçu refusé, retard calculé dans le fuseau
  de la boutique (aujourd'hui, hier, date passée), brouillon retrouvé, isolation ; e2e.

M. Paiement mixte (plusieurs moyens pour un même règlement)
Constat : la confirmation d'une vente n'accepte qu'UN moyen (`SaleConfirm.paid_amount` +
`method`) ; « Encaisser » et « Payer un fournisseur » aussi (un seul `POST /payments`).
- Vente : à l'encaissement, « Payer avec plusieurs moyens » ouvre des lignes moyen +
  montant (par exemple 5 000 F en espèces + 12 500 F par Wave), « Reste » mis à jour en
  direct, « Ajouter un moyen », 4 lignes au plus, un moyen une seule fois. La somme peut être
  inférieure au total : le reste devient la dette, comme aujourd'hui (client exigé). Jamais
  supérieure au total, sauf la monnaie rendue en espèces (la « somme donnée » existante ne
  vaut que pour la part en espèces).
- Serveur : `SaleConfirm` accepte une liste `payments: [{method, amount}]` en plus de la forme
  actuelle (rétrocompatible : un ancien front qui envoie `paid_amount` + `method` marche
  toujours) ; chaque part devient un paiement réel, dans la MÊME transaction, sous la même
  clé d'idempotence ; montants positifs, moyens distincts, somme ≤ total ; refus clairs.
- Encaisser une dette et payer un fournisseur : mêmes lignes moyen + montant ; chaque part
  est un paiement réel, réparti sur les factures choisies (bloc S) ; un SEUL reçu (bloc R)
  pour l'ensemble, qui détaille les moyens. Dis dans l'ADR comment le reçu regroupe
  plusieurs paiements (identifiant de règlement commun ou numéro de reçu partagé).
- Tout ce qui lit les paiements reste juste : journal de caisse et caisse du jour par moyen,
  tableau de bord, ticket et facture (« Payé (espèces) 5 000 F », « Payé (Wave) 12 500 F »,
  déjà prévu par `_paid_by_method`), PDF des ventes, plafond de remboursement d'un retour
  (ADR 0097), annulation et « Corriger cette vente » (groupe 5 : TOUTES les parts sont
  annulées ensemble), brouillon de saisie (lignes moyen + montant dans la liste blanche
  `sale-payment` et `settle-*`).
- Tests : vente mixte comptant, vente mixte avec reste à crédit, somme supérieure refusée,
  moyen en double refusé, monnaie rendue sur la part espèces seulement, ancien format
  accepté, caisse par moyen exacte, retour remboursé après une vente mixte, correction d'une
  vente mixte, encaissement mixte d'une dette avec un seul reçu, paiement fournisseur mixte,
  isolation ; e2e à 360 px.

R. Reçu de règlement
- Chaque encaissement lettré sur des factures client donne un REÇU DE RÈGLEMENT numéroté
  (« Reçu n° RG-000001 », compteur par entreprise de l'ADR 0021, type de document ajouté au
  CHECK de `document_counters`), attribué dans la transaction de l'encaissement. Choisis et
  justifie où le numéro vit (colonne sur `payments` ou petite table liée sous RLS).
- Contenu : en-tête de la facture verte (logo, nom, adresse, téléphone, NINEA, RC) ; client ;
  date et heure ; moyen de paiement ; montant reçu ; tableau des factures concernées
  (« Facture n° », date, montant, déjà payé AVANT ce règlement, payé aujourd'hui, reste) ;
  reste dû TOTAL du client après ce règlement ; reçu par (prénom) ; pied de reçu. Les
  montants sont lus tels qu'ils étaient au moment du règlement (un reçu réimprimé plus tard
  ne change pas parce qu'un autre paiement a suivi) : explique comment dans l'ADR.
- Écran de succès de « Encaisser » : « Voir le reçu », « Télécharger le PDF », « Partager »
  (mêmes mécanismes que le groupe 2 : PDF serveur, Web Share avec fichier, repli WhatsApp).
  Ticket 80 mm (noir et blanc) et A4 (vert), selon le format choisi dans Réglages.
- Fiche du client : liste de ses reçus, réimpression. Un encaissement annulé (ADR 0038) :
  son reçu porte « ANNULÉ » en tête, et il reste consultable.
- Droits : voir et télécharger un reçu = `payments:read` ; accès support en lecture seule
  permis. Isolation entre entreprises.
- Tests : numéro sans trou (sauf ROLLBACK), deux encaissements simultanés, contenu figé après
  un autre règlement, reçu d'un encaissement annulé, PDF relu (pypdf), droits, isolation.

A. Relevé de compte du client et relance WhatsApp
- Relevé (fiche client → « Relevé de compte ») : période choisie (par défaut : depuis la
  plus ancienne facture non soldée), solde au début, puis chaque mouvement daté (facture,
  règlement avec son numéro de reçu, retour et compensation, dette abandonnée), solde à la
  fin. PDF vert à télécharger ou partager. Les chiffres sont EXACTEMENT ceux de l'écran et
  des dettes (test qui compare). Droit : `debts:read`.
- Relance WhatsApp (fiche client et liste des clients qui doivent) : bouton « Relancer sur
  WhatsApp » qui ouvre WhatsApp avec un message prérempli et MODIFIABLE avant l'envoi :
  « Bonjour Moussa, il reste 43 000 F à régler chez Boutique Keur Fatou : facture n° 42
  (25 000 F, en retard de 12 jours) et facture n° 57 (18 000 F). Merci. » Mots simples
  (ADR 0069), numéro du client normalisé (indicatif du Sénégal par défaut), aucun lien
  vers CoGes dans le message. Sans téléphone : bouton absent, avec une phrase qui le dit.
  Noter la date de la dernière relance sur la fiche (« relancé le 3 déc. ») : propose-moi
  comment (événement d'audit ou colonne), sans en faire un rappel automatique.
- Tests : relevé (soldes début et fin, chaque type de mouvement, période vide), message de
  relance (montants, retards, sans téléphone), e2e.

E. Même chose pour les fournisseurs
- « Payer un fournisseur » : mêmes choix ligne par ligne sur ses dettes (livraisons reçues à
  crédit), retards s'il y a une date promise, mêmes règles d'ajustement.
- Pièce de paiement fournisseur (« Paiement n° PF-000001 ») : document interne à garder ou à
  envoyer au fournisseur, même contenu (livraisons concernées au lieu des factures). Droits
  existants (`payments:update` pour payer un fournisseur, ADR 0103).
- Relevé du fournisseur (ce que la boutique lui doit) en PDF. Pas de relance WhatsApp.
- Tests : mêmes cas que S et R, côté fournisseur.

I. Icônes des moyens de paiement
- Remplacer, à l'écran, le texte seul « Espèces », « Wave », « Orange Money », « Virement »,
  « Carte », « Chèque » par une ICÔNE accompagnée de son nom (dans les puces de choix
  `components/kit/payment-method-chips.tsx`, les listes de paiements, le journal de caisse,
  l'historique d'un client, les dernières ventes, le paiement mixte du bloc M). Le nom reste
  visible en petit sous l'icône, ou au moins lu par le lecteur d'écran et visible en
  infobulle là où la place manque : une icône seule ne suffit pas (accessibilité,
  commerçants qui ne reconnaissent pas un logo).
- Les SIX images sont fournies par moi dans `frontend/public/payment/` : `especes`,
  `virement`, `carte`, `cheque`, `wave`, `orange-money` (en `.svg` ou `.png` : lis ce qui
  est présent, et dis-moi si un nom diffère). Utilise-les telles quelles, sans les
  redessiner, recolorer ni déformer (taille et marges homogènes par un cadre commun). Tant
  qu'un fichier manque, la puce affiche une icône générique de lucide-react (déjà utilisée :
  billet, banque, carte, chèque, téléphone) avec le nom. Ne télécharge aucun logo sur
  Internet. Vérifie le poids de chaque image (léger pour les connexions lentes) et qu'aucun
  SVG ne contient de script ni de lien externe (sinon, refuse-le et dis-le-moi).
- « Mobile money » générique (`mobile_money`, s'il est encore proposé) : icône générique de
  téléphone avec son nom.
- Documents imprimés et PDF (ticket, facture, reçu, relevé) : le moyen reste écrit en TEXTE
  (impression noir et blanc, lisibilité) ; pas d'icône.
- Garde-fou des couleurs : les logos officiels sont des images, pas des couleurs en dur ;
  aucune couleur ajoutée ailleurs.
- Tests : Vitest (nom accessible de chaque puce, repli sans fichier), e2e axe 0 violation,
  360 px, maquette-check (écarts notés).

Z. Fin du lot
Suite backend complète, ruff, mypy, make front-check, make maquette-check, e2e des écrans
touchés, tests de fuite inter-tenant, CI verte. ADR, CLAUDE.md §8. Liste dans le résumé ce
que le propriétaire vérifie après déploiement.
```

## Ce que le propriétaire fait lui-même

1. **Les six images des moyens de paiement**, déposées dans `frontend/public/payment/` sous les noms `especes`, `virement`, `carte`, `cheque`, `wave`, `orange-money` (en `.svg` ou `.png`). Pour Wave et Orange Money, prendre les logos officiels de leurs kits destinés aux marchands, en respectant leurs règles d'usage. Sans un fichier, CoGes affiche une icône générique pour ce moyen.
2. Répondre à la question de l'agent sur la façon de noter la dernière relance.
3. Après le déploiement :
   - vendre en payant une partie en espèces et une partie par Wave ; vérifier le ticket et la caisse du jour par moyen ;
   - encaisser un client qui a deux factures en ne cochant que la plus récente ; vérifier le reçu (PDF, partage WhatsApp) et le reste dû ;
   - ouvrir son relevé de compte et l'envoyer ;
   - relancer un client sur WhatsApp ;
   - payer un fournisseur livraison par livraison.
