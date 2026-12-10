# Prompt 48 — Accueil réglable par rôle, et TVA par client entreprise

Branche de départ : `main` à jour (lots 46 et 47 fusionnés et déployés). Testé, fusionné et déployé avant le lot suivant. Une PR par bloc, dans l'ordre T, V, Z.

Constat (lu dans le code le 9 décembre 2026) :
- **Accueil** (`app/(app)/dashboard/dashboard-view.tsx`) :
  - la tuile Caisse ne s'affiche qu'avec `analytics:read`, et le serveur n'envoie `cash_on_hand` qu'avec ce droit (ADR 0087) ;
  - la tuile des dettes clients suit le droit de `/finance/collect` ;
  - le graphique de la semaine (`WeekCard`, `DayBars`) et la carte « À surveiller » (`WatchCard`, avec `watch_debt`) s'affichent sur ordinateur **sans condition de droit**.
  - Aujourd'hui, pour montrer la caisse à un vendeur, il faut lui ouvrir tout « Argent ».
- **TVA** : un seul interrupteur de boutique, « Appliquer la TVA » (prix TTC pour tous), plus le taux de chaque article et le « Taux par défaut d'un nouvel article ». Pour facturer la TVA à un seul client, le gérant doit aujourd'hui modifier les fiches des articles.

Décisions du propriétaire (9 décembre 2026) :
- Le gérant choisit **par rôle**, dans « Qui peut faire quoi », ce que l'accueil montre : la caisse, les dettes clients au total, le graphique en barres.
- La TVA s'attribue **à des clients entreprises précis** (case sur la fiche client). Pour eux, la **TVA s'ajoute en plus** du prix affiché, qui devient hors taxe : un article à 10 000 F leur coûte 11 800 F avec une TVA à 18 %. Les autres clients paient le prix affiché, sans TVA.

```
Accueil par rôle et TVA par client (depuis main à jour). Règles habituelles : ADR au
prochain numéro libre, tests d'abord (rouge puis vert), aucun service payant, ne jamais
ouvrir ni commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en français à la
fin, questions ouvertes par AskUserQuestion. Migrations : ajouts seuls, rétrocompatibles
(ADR 0083). Une PR par bloc : T, V, Z. Ne fusionne pas toi-même. Le serveur reste
l'autorité : un montant ou un chiffre non permis n'est jamais envoyé, il n'est pas
seulement caché à l'écran.

T. Accueil : ce que chaque rôle voit
- Trois nouvelles lignes dans « Qui peut faire quoi » (ADR 0099), groupées sous
  « Sur l'accueil » :
  · « Voir la caisse du jour » ;
  · « Voir le total des dettes clients » (la tuile ET la carte « À surveiller » quand
    elle nomme un client qui doit) ;
  · « Voir le graphique des ventes de la semaine ».
  Trois droits fins (par exemple `dashboard:cash`, `dashboard:receivables`,
  `dashboard:trend`, à toi de les nommer). Ils ne donnent accès à AUCUN autre écran.
- Le gérant voit toujours tout. Valeurs de départ (révision Alembic) : chaque rôle existant
  garde exactement ce qu'il voit aujourd'hui (le vendeur garde le graphique, sans caisse ni
  dettes ; un rôle qui a `analytics:read` garde la caisse). Rien ne change sans action du
  gérant. Écris le tableau avant/après dans l'ADR.
- Serveur (`GET /api/v1/dashboard`) : `cash_on_hand` est envoyé avec `analytics:read` OU
  le droit « caisse » ; `receivables_open`, `receivables_customer_count` et `watch_debt`
  sont envoyés avec le droit de lire les dettes OU le droit « dettes » ; `revenue_trend` est
  envoyé seulement avec le droit « graphique » (sinon `null`). Les valeurs refusées valent
  `null`, jamais 0.
- Écran : une tuile permise par ce droit seul affiche le chiffre sans être un lien
  (pas d'accès à « Argent » ni à « Encaisser » par ce biais). Le graphique disparaît
  proprement quand il n'est pas permis (la carte « À surveiller » prend la place). Pas de
  tuile vide. Le téléphone suit les mêmes règles.
- Droits rechargés à chaque requête (`_LOAD_IDENTITY`) : un changement du gérant s'applique
  au prochain chargement de l'accueil du vendeur, sans reconnexion.
- Tests : chaque champ envoyé ou `null` selon chaque combinaison de droits, valeurs de
  départ par rôle (révision aller-retour), le gérant voit tout, tuile sans lien, isolation ;
  Vitest de l'accueil ; e2e vendeur (gérant coche → le vendeur voit, décoche → il ne voit
  plus), 360 px, axe.

V. TVA ajoutée pour les clients entreprises
Commence par un inventaire écrit dans l'ADR : où la TVA est calculée aujourd'hui (vente,
prix libre, remise, devis, retour, « Corriger une vente », ticket, facture A4, devis PDF,
bon de livraison, exports, Argent), et comment un taux « non renseigné » se distingue d'un
0 voulu sur l'article. Si ce n'est pas distinguable, pose la question par AskUserQuestion
avant d'écrire la règle du taux.
- Réglages › TVA : l'interrupteur actuel devient un choix en trois options, en mots
  simples :
  · « Pas de TVA » ;
  · « TVA comprise dans les prix, pour tous les clients » (le comportement actuel quand
    l'interrupteur est activé) ;
  · « TVA ajoutée seulement pour les clients entreprises » (nouveau).
  La révision reprend la valeur actuelle : rien ne change pour une boutique existante.
  Le « taux par défaut » reste.
- Fiche client (création et modification) : case « Facturer avec TVA (client entreprise) »,
  plus deux champs facultatifs, NINEA et Registre du commerce du client. Visible
  seulement dans le nouveau mode. Liste des clients : petite mention « TVA » sur ces
  clients. Modification réservée à qui peut modifier un client ; inscrite au journal
  d'audit.
- Vente (mode nouveau) : en choisissant un client coché, la vente passe « Avec TVA » :
  · le prix affiché de chaque ligne est hors taxe ; la TVA de la ligne est calculée sur le
    montant après remise, au taux de l'article, ou, à défaut, au taux par défaut de la
    boutique ; un 0 voulu reste 0 (article exonéré) ;
  · un prix libre tapé à la vente est un prix hors taxe pour ce client ;
  · le récapitulatif montre « Total HT », « TVA (18 %) » (une ligne par taux) et
    « Total TTC » ; c'est le TTC qui est encaissé et qui devient la dette ;
  · arrondi au franc par ligne (écris la règle dans l'ADR, et vérifie que la somme des
    lignes est égale au total) ;
  · une case « Avec TVA » sur la vente, préremplie d'après le client, peut être
    décochée ou cochée pour cette vente seulement ; un client sans la case, ou une vente
    sans client, n'a pas de TVA par défaut ;
  · changer de client recalcule ; le choix entre dans le brouillon (ADR 0101).
- Serveur : il recalcule tout (jamais le total envoyé par l'écran) et fige sur la vente le
  mode « TVA ajoutée », le taux et les montants HT, TVA et TTC de chaque ligne. Une vente
  déjà confirmée ne change jamais si l'on modifie ensuite le client, le taux de l'article
  ou les réglages.
- Partout où la vente est relue :
  · ticket ; facture A4 (HT, TVA par taux, TTC, montant en lettres du TTC, NINEA et RC du
    client s'ils sont renseignés) ;
  · reçu de règlement, relevé ;
  · retour (remboursement au prorata du TTC, TVA du retour déduite) ;
  · « Corriger une vente » (garde le mode d'origine) ;
  · devis : même règle (case préremplie d'après le client, figée sur le devis et reprise
    à la conversion en vente) ;
  · bon de livraison (sans prix : inchangé) ;
  · la TVA collectée dans Argent et dans les exports du comptable, si ces totaux existent
    (sinon, dis-le, sans créer de rapport).
- Le mode « TVA comprise pour tous » et le mode « Pas de TVA » se comportent exactement
  comme aujourd'hui (tests de non-régression).
- Tests :
  · client coché : 10 000 F HT → 1 800 TVA → 11 800 TTC ;
  · remise, prix libre, article exonéré à 0, deux taux dans une même vente ;
  · arrondis ;
  · case décochée sur la vente, client non coché, vente sans client ;
  · vente mixte et à crédit (la dette est le TTC) ;
  · retour partiel, correction, devis converti, figé après changement du taux ou du
    client ;
  · trois modes de réglage, révision aller-retour, droits, isolation ;
  · PDF relus (pypdf) ; Vitest du récapitulatif ;
  · e2e : vente à un client entreprise, facture A4 avec NINEA ; 360 px, axe.

Z. Fin du lot
Suite backend complète, ruff, mypy, make front-check, make maquette-check, e2e des écrans
touchés, tests de fuite inter-tenant, CI verte. ADR, CLAUDE.md §8 et §9. Liste dans le
résumé ce que le propriétaire vérifie après déploiement.
```

## Ce que le propriétaire fait lui-même

Après le déploiement :

1. **Dans « Qui peut faire quoi », rôle Vendeur :**
   - cocher « Voir la caisse du jour », puis vérifier sur le téléphone du vendeur que la tuile apparaît, sans ouvrir « Argent » ;
   - décocher la case, puis vérifier que la tuile disparaît ;
   - faire de même avec les dettes et avec le graphique.
2. **Dans Réglages › TVA**, choisir « TVA ajoutée seulement pour les clients entreprises », puis cocher la case sur la fiche d'un client et renseigner son NINEA.
3. **Vendre à ce client un article à 10 000 F** : le ticket et la facture A4 doivent montrer 10 000 HT, 1 800 de TVA et 11 800 TTC, avec son NINEA.
4. **Vendre le même article à un autre client** : il doit payer 10 000 F, sans TVA.
