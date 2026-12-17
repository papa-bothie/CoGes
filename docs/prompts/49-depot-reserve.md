# Prompt 49 — Lot F : le dépôt-réserve (Magasin + Réserve), réservé à Business

> Lot F du plan `plan-offres-paiement-et-retouches.md`. Audit sur `main` au commit `7a8bd22` (16 décembre 2026, dernières révisions 0057, dernier ADR 0147). Le lot E (inventaire physique) viendra APRÈS ce lot, pour compter lieu par lieu.
>
> **Décisions du propriétaire (16 décembre 2026), à ne pas rouvrir :**
> 1. **Deux lieux seulement pour l'instant : le Magasin et une Réserve.** Le modèle doit permettre d'en ajouter d'autres plus tard sans refonte, mais aucun écran n'en crée d'autres.
> 2. **On vend depuis le Magasin.** Si le Magasin n'a pas assez de stock et que la Réserve en a, la vente est **bloquée** et CoGes **propose le transfert** en un geste.
> 3. **À chaque réception (livraison fournisseur), on choisit le lieu** : Magasin ou Réserve.
> 4. **Deux seuils d'alerte** : le seuil actuel porte sur le **total** (« À commander ») ; un nouveau **seuil Magasin**, facultatif, déclenche « À sortir de la réserve » quand le rayon se vide alors que la Réserve a du stock.
> 5. **Transférer** : le gérant, et toute personne à qui il donne ce droit (nouveau geste dans la grille « Qui peut faire quoi »).
> 6. **Une boutique qui repasse de Business à Pro** garde sa Réserve : elle peut seulement la **vider vers le Magasin**. Rien n'est perdu, rien n'est déplacé automatiquement.
> 7. **Rapports par lieu** : l'état du stock (PDF et Excel) se fait au choix pour le Magasin, pour la Réserve, ou pour tout (colonnes Magasin, Réserve, Total).
>
> Un dépôt-réserve n'est PAS une seconde boutique : pas de caisse, de ventes ni de vendeurs propres.

Trois PR empilées, dans cet ordre : `feat/depot-f1-modele` (depuis `main` à jour), `feat/depot-f2-ecrans` (depuis F1), `feat/depot-f3-rapports` (depuis F2). Chacune verte en CI avant la suivante.

```
Lot F « Dépôt-réserve » en trois PR empilées (F1 modèle et transferts, F2 écrans, F3
rapports). Règles habituelles : ADR aux prochains numéros libres (0148 au moment de
l'audit), tests d'abord (rouge puis vert), aucun service payant, ne jamais ouvrir ni
commiter .env, deploy/.env.preprod ni backend/.vercel/. Résumé en français à la fin de
chaque PR, questions ouvertes par AskUserQuestion. Migrations rétrocompatibles (ADR 0083 :
ajouts seuls, le code en production les ignore ; une révision par PR au plus).
Lis d'abord : ADR 0004 et 0012 (stock et CMP), 0015 (antidatage), 0016 et 0087 (coût d'un
ajustement), 0064 et 0067 (raisons de correction), 0066 (articles), 0088, 0101
(brouillons), 0106 (entrée par scan), 0109 (article épuisé non vendable), 0119 (corriger
une vente), 0132 (droits par offre : le code stock_locations existe dans
backend/app/core/plan_features.py et ne protège encore rien), 0137 et 0138 (coût réservé,
coût inconnu), 0139 (bon de livraison : sans effet sur le stock), 0114 (exports PDF), 0125
(sur site), et la migration 0004 (inventory_movements append-only, trigger t20_inv_apply,
CHECK qty_on_hand >= 0, fonction rebuild_product_stock) avec ses amendements (0010, 0024,
0050).

Constat (à vérifier) : un seul stock par article (product_stock : qty_on_hand, avg_cost,
stock_value, cost_pending), tenu par la base à l'insertion d'un mouvement. Les mouvements
s'écrivent par inventory_service.record_movement (initial, purchase_in via les livraisons,
supplier_return_out, adjustment, loss), record_sale_out, record_customer_return_in et
reverse_sale_out (annulation et correction d'une vente). Seuil : products.reorder_point.

PRINCIPES (toutes les PR)
- La base reste la seule à calculer le stock. product_stock reste le TOTAL de l'article
  (quantité, coût moyen, valeur) : tous les lecteurs actuels (tableau de bord, analyses,
  Intelligence, exports, alertes) restent justes sans changement.
- UN SEUL coût moyen par article, pour toute la boutique. Un transfert ne change ni le
  total, ni le coût moyen, ni la valeur : c'est un déplacement.
- Invariants, vérifiés par la base et par tests/helpers/invariants.py : pour chaque
  article, la somme des quantités par lieu = product_stock.qty_on_hand ; aucune quantité
  par lieu n'est négative ; rebuild_product_stock retrouve exactement les mêmes chiffres.
- Une boutique sans Réserve (toute boutique Pro, et toute boutique Business tant qu'elle
  n'a pas activé sa Réserve) se comporte EXACTEMENT comme aujourd'hui : écrans, API et
  tests existants inchangés.

F1. Modèle et transferts (backend seulement, rien de visible)
- Table stock_locations (sous RLS, company_id + FK composite comme le reste) : id, name,
  kind (store, reserve), is_active, created_at. Chaque entreprise a exactement UN lieu
  `store` (« Magasin ») ; au plus UN lieu `reserve` actif dans cette version (contrainte
  partielle unique), le modèle restant ouvert à d'autres lieux plus tard. Migration : un
  « Magasin » par entreprise existante ; création automatique avec chaque nouvelle
  entreprise (au même endroit que la création des rôles système, pas de second chemin).
- inventory_movements.location_id (NULL au départ, rempli avec le Magasin pour tout
  l'historique dans la migration, puis NOT NULL côté écriture : chaque nouveau mouvement
  désigne son lieu). Les mouvements restent append-only.
- Quantité par lieu : table product_location_stock (product_id, location_id, qty_on_hand
  >= 0), tenue par la même logique que t20_inv_apply, dans la même transaction. Le coût
  moyen reste sur product_stock.
- Transfert : un nouveau type de mouvement (ou une paire de mouvements liés, à justifier
  dans l'ADR) qui retire d'un lieu et ajoute à l'autre dans UNE transaction, sans toucher
  au total ni au coût. POST /api/v1/inventory/transfers : de, vers, lignes (article,
  quantité), note facultative ; Idempotency-Key obligatoire ; verrous dans l'ordre
  habituel (article puis lieux) ; quantité insuffisante au départ = 409 clair, rien
  d'écrit ; audit ; événement outbox.
- Règles des autres mouvements :
  * vente (record_sale_out) : sort TOUJOURS du Magasin ; Magasin insuffisant = refus
    existant (ADR 0109) avec, en plus, details {in_reserve: N} pour que l'écran propose
    le transfert ;
  * annulation et correction d'une vente : remettent dans le lieu d'où la vente est sortie ;
  * retour client : rentre au Magasin ;
  * livraison fournisseur et stock d'ouverture : lieu choisi par la requête (location_id,
    Magasin si absent : rétrocompatible) ;
  * retour fournisseur, correction (adjustment, loss) : lieu choisi, Magasin par défaut ;
  * import (stock initial) : Magasin.
- Droits : nouvelle permission inventory:transfer, dans un geste « Transférer entre le
  magasin et la réserve » de la grille « Qui peut faire quoi » (gérant d'office ; le
  gérant peut la donner). Offre : stock_locations (Business) exigé pour ACTIVER la Réserve
  et pour tout mouvement vers la Réserve. Sans Business (y compris après un passage de
  Business à Pro), seuls les transferts Réserve -> Magasin restent permis ; la Réserve
  vide reste en base, rien n'est déplacé automatiquement.
- POST /api/v1/inventory/locations/reserve (activer la Réserve, Business, gérant) et
  lecture des lieux. Le stock par lieu apparaît dans les réponses de stock existantes
  (champ ajouté : quantités par lieu), sans changer les champs actuels.
- Seuil Magasin : products.store_reorder_point (facultatif, NULL = pas d'alerte Magasin).
- rebuild_product_stock : recalcule aussi les quantités par lieu ; le contrôle de nuit
  signale tout écart.
- Sur site (ADR 0125) : même comportement selon l'offre de la licence.
- Tests F1 : chaque mouvement dans le bon lieu ; transfert (total, coût et valeur
  inchangés ; refus si insuffisant ; idempotence ; concurrence : deux transferts et une
  vente simultanés ne rendent jamais un lieu négatif) ; vente refusée avec in_reserve ;
  annulation et correction remises au bon lieu ; Pro et ancien Business ; invariants et
  rebuild ; migration (historique au Magasin, totaux identiques avant et après) ; matrice
  des droits ; suite inter-tenant complète (les lieux d'une entreprise ne sont jamais
  visibles par une autre).

F2. Écrans (frontend/, Business ; rien ne change pour une boutique Pro)
- Stock : pour une boutique avec Réserve, chaque article montre « Magasin 8 · Réserve 30
  · Total 38 ». Filtres : Tous / Magasin / Réserve. Réglage « Activer la réserve »
  (gérant, Business), avec une phrase simple sur ce que cela change.
- « Transférer » : nouvel écran (Stock -> Transférer). Sens Réserve -> Magasin par défaut,
  inversable ; plusieurs lignes ; recherche, scan et douchette (même composant que la
  livraison, ADR 0106) ; pour chaque ligne « Réserve 30 -> 25, Magasin 8 -> 13 » avant de
  valider ; brouillon conservé (ADR 0101) ; historique des transferts (qui, quand, quoi).
- Vendre : quand un article manque au Magasin mais existe en Réserve, le message dit « Il
  n'en reste plus au magasin. 12 dans la réserve. » avec le bouton « Transférer 1 et
  continuer » (ou la quantité demandée) pour qui a le droit, sinon « Prévenez le gérant ».
  Le panier n'est jamais perdu. La vente reste bloquée tant que le Magasin ne suffit pas.
- Recevoir une livraison : choix « Où rangez-vous cette livraison ? » Magasin / Réserve
  (le dernier choix est retenu comme proposition) ; le récapitulatif dit le lieu.
- Corriger le stock : choix du lieu.
- Fiche article : quantités par lieu, seuil d'alerte (total) et « Seuil magasin »
  (facultatif, avec une aide en une phrase).
- Alertes : « À sortir de la réserve » (Magasin <= seuil magasin et Réserve > 0) et « À
  commander » (total <= seuil, comme aujourd'hui), deux types distincts, avec leur action
  directe (Transférer / Recevoir une livraison). Pas de doublon d'alertes existantes.
- Boutique repassée sur Pro avec une Réserve non vide : bandeau « Votre réserve contient
  encore N articles : transférez-les vers le magasin », et seul ce transfert est permis.
- Accessibilité : axe 0 violation, 360 px sans défilement horizontal, cibles 44 px.
- Tests F2 : Vitest (écrans, messages, droits), e2e (activer la réserve, recevoir en
  réserve, transférer, vendre avec manque au magasin puis transfert en un geste, alerte
  « À sortir de la réserve », boutique Pro inchangée, boutique repassée sur Pro).

F3. Rapports et exports
- État du stock en PDF (ADR 0114) et en Excel : choix « Magasin », « Réserve » ou
  « Tout » (colonnes Magasin, Réserve, Total, coût moyen, valeur). Le lieu choisi est écrit
  dans l'en-tête. La valeur d'un lieu = quantité du lieu x coût moyen de l'article.
- Historique des transferts exportable (PDF et Excel, période choisie).
- Pour une boutique sans Réserve : exports strictement identiques à aujourd'hui (test).
- Tests F3 : contenu des PDF et Excel par lieu, totaux cohérents avec l'écran, coût
  réservé au gérant respecté (ADR 0137 : sans costs:read, ni coût ni valeur).

Fin de chaque PR
Suite backend complète, ruff, mypy, make front-check, e2e des écrans touchés, tests de
fuite inter-tenant, CI verte. ADR (modèle des lieux, transfert, coût moyen unique,
invariants, droits et offre, ancien Business), amendements des ADR 0004/0012, 0109, 0114 et
0132, openapi.json et types, runbook « activer la réserve, transférer, et ce que voit une
boutique repassée sur Pro », CLAUDE.md §8 et table des ADR.

Hors lot, volontairement : inventaire physique (lot E, qui comptera lieu par lieu), plus
d'une réserve, seconde boutique (caisse et ventes propres), transferts entre boutiques.
```

## Ce que le propriétaire vérifie

1. **Avant le déploiement de F1** : rien de visible ne doit changer. Après le déploiement, comparer les totaux de stock de deux ou trois boutiques avant et après (ils doivent être identiques).
2. **Après F2**, sur une boutique de test passée sur Business : activer la réserve, recevoir une livraison dans la réserve, transférer vers le magasin, tenter de vendre un article absent du magasin (le transfert doit être proposé), vérifier les deux alertes.
3. **Repasser la boutique de test sur Pro** : la réserve doit seulement pouvoir être vidée vers le magasin.
4. **Après F3** : faire les trois PDF « État du stock » (Magasin, Réserve, Tout) et vérifier que les totaux concordent.


## Amendement du propriétaire (17 décembre 2026) : mots et saisie par lieu

**1. Les mots affichés changent : « Boutique » et « Dépôt »** au lieu de « Magasin » et « Réserve ». C'est seulement du texte : les codes internes (`store`, `reserve`), les tables, les routes et les ADR ne changent pas.

- À faire **dans la PR F2** (pas encore fusionnée), pour ne jamais mettre en ligne les anciens mots : libellés de `frontend/lib/labels.ts`, écrans (Stock, Transférer, Vendre, Recevoir une livraison, Corriger le stock, fiche article, Réglages), alertes et notifications (« À sortir du dépôt »), messages d'erreur de l'API (« Il n'en reste plus en boutique. 12 sacs au dépôt. »), bandeau d'une boutique repassée sur Pro, runbook `depot-reserve.md` (vocabulaire affiché), ADR 0148 (complément).
- **Attention à l'ambiguïté** : dans CoGes, « boutique » désigne aussi toute l'entreprise (« code de la boutique », « Ma boutique », « boutique en pause »). Pour le lieu, écrire de préférence **« En boutique » / « Au dépôt »** (« En boutique 8 · Au dépôt 30 · Total 38 », « Où rangez-vous cette livraison ? En boutique / Au dépôt »). Le réglage s'appelle « Activer le dépôt ». Propose la liste complète des libellés avant de coder (AskUserQuestion) s'il reste un cas ambigu.
- Test de vocabulaire : « réserve » et « magasin » ne doivent plus apparaître dans les textes affichés de l'application (liste d'exceptions commentée si besoin).

**2. F3 devient « Rapports et saisie par lieu »** et ajoute, en plus des rapports :

- **Nouvel article avec stock de départ** : pour une boutique avec dépôt, la question « Où ranger ce stock ? En boutique / Au dépôt » (le serveur l'accepte depuis F1 ; l'écran le propose). Même chose pour un article créé depuis le scan d'une livraison.
- **Import Excel/CSV des articles** : colonne facultative **« Lieu »** (« Boutique » ou « Dépôt », écritures usuelles acceptées : boutique, magasin, depot, dépôt, reserve) ; vide = en boutique. « Dépôt » exige l'offre Business et un dépôt activé, sinon la ligne est refusée avec un message clair. Modèle d'import et export des articles mis à jour (la colonne figure dans le modèle seulement pour une boutique avec dépôt, ou toujours avec une note : à justifier).
- **Éviter les doublons à la création d'un article** : dans « Nouvel article », si le code-barres saisi ou scanné existe déjà, ou si le nom est très proche d'un article existant (même nom sans tenir compte des majuscules, accents et espaces ; proposition de règle à justifier dans l'ADR), CoGes l'affiche AVANT l'enregistrement : « Cet article existe déjà : Riz brisé 25 kg (En boutique 8 · Au dépôt 30) », avec **« Ajouter du stock à cet article »** (ouvre « Recevoir une livraison » avec l'article déjà sur la liste) et « Créer quand même » (pour un vrai article différent, nom proche). Un code-barres identique reste refusé comme aujourd'hui. Valable pour toutes les boutiques (Pro comprise).
- Tests : Vitest et e2e (nouvel article rangé au dépôt, import avec colonne Lieu, refus « Dépôt » sans Business, alerte de doublon puis « Ajouter du stock » qui ouvre la livraison préremplie, « Créer quand même ») ; tests backend de l'import ; une boutique Pro sans dépôt ne voit ni la question ni la colonne.

**3. Ordre de fusion** : F1 (#132) d'abord, déployé et vérifié seul (migration du stock) ; puis F2 ; puis F3. F3 peut être codé avant la fusion de F2 (branche empilée), mais ne se fusionne qu'après lui.

## Amendement du propriétaire (17 décembre 2026, suite) : à corriger dans F2 avant sa fusion

**4. Le filtre « En boutique » / « Au dépôt » doit vraiment montrer le contenu du lieu.** Constat du propriétaire : avec le filtre, les lignes s'affichent exactement comme dans « Tous » ; on ne voit pas ce que contient le lieu.

- Filtre sur un lieu = **vue de ce lieu** : le chiffre principal de chaque ligne est la **quantité du lieu** (« Au dépôt : 30 sacs »), le total de l'article passe en petit (« Total 38 »). Seuls les articles présents dans le lieu sont listés.
- La barre de niveau, la couleur et l'étiquette se calculent sur le lieu : en boutique, par rapport au seuil boutique (sinon au seuil de l'article) ; au dépôt, simplement « Vide » / quantité.
- En tête de la vue : le nom du lieu bien visible (titre ou bandeau coloré propre au lieu, avec son icône) et le résumé du lieu : nombre d'articles, quantité, et la **valeur au dépôt / en boutique** (quantité du lieu × coût moyen ; seulement pour qui voit les coûts, ADR 0137).
- La vue « Tous » garde « En boutique 8 · Au dépôt 30 · Total 38 ».
- Tri et recherche fonctionnent dans la vue du lieu ; le filtre choisi est retenu (préférence locale) et apparaît dans l'adresse de la page pour pouvoir y revenir.
- Tests : Vitest (chiffre principal = quantité du lieu, résumé du lieu, article absent du lieu non listé), e2e (recevoir au dépôt puis filtrer « Au dépôt » : la quantité reçue est le chiffre principal).

**5. Ce que voit une boutique Pro.** Le dépôt est réservé à Business ; une boutique Pro doit le **voir comme une possibilité**, sans être gênée, sur le même modèle que l'import (ADR 0132) :

- **Réglages → Boutique** : le bloc « Dépôt » est visible avec le badge « Business », une phrase sur ce qu'il apporte (« Rangez votre stock en boutique et au dépôt, transférez en un geste »), et le bouton « Passer à Business » (même parcours que pour l'import : vers « Mon abonnement »). Pas de bouton « Activer ».
- **Écran Stock** : une petite carte discrète « Vous avez un dépôt ? Suivez ce qui est en boutique et au dépôt avec Business », masquable (préférence locale, ne revient pas pendant 30 jours). Aucun filtre ni colonne de lieu.
- Aucun autre écran ne change pour une boutique Pro (Vendre, Livraison, Corriger le stock, fiche article) : pas de question de lieu, pas de seuil boutique.
- Une route du dépôt appelée par une boutique Pro répond 403 `plan_feature_required` (existant), traduit à l'écran en « Disponible avec Business », jamais en erreur brute.
- Tests : boutique Pro (bloc Réglages avec badge et bouton, carte masquable sur Stock, aucun autre changement), boutique repassée sur Pro (bandeau « Votre dépôt contient encore N articles », transfert vers la boutique seulement).

**6. Le choix du lieu doit se voir : de vrais onglets, pas un simple filtre.** Constat du propriétaire : « En boutique » et « Au dépôt » ressemblent à un filtre parmi d'autres. Pour une boutique dont le dépôt est actif :

- En haut de l'écran Stock, **au-dessus** de la recherche et des filtres, une barre d'onglets pleine largeur : **Tout · En boutique · Au dépôt**. Les deux lieux sont de grands onglets (hauteur ≥ 56 px, cible tactile ≥ 44 px), chacun avec son icône (boutique : vitrine ; dépôt : carton), son nom et son nombre d'articles (« 42 articles »). « Tout » est plus discret.
- **Une couleur par lieu**, tirée des jetons existants (boutique : la couleur principale ; dépôt : une teinte distincte, ambre ou terre), contraste AA en clair et en sombre. Elle colore l'onglet actif, le bandeau d'en-tête du lieu (point 4) et les petites pastilles « Boutique 8 / Dépôt 30 » dans la vue « Tout ». Jamais la couleur seule : toujours icône + mot.
- **Pastille d'alerte** sur l'onglet concerné : « En boutique » affiche le nombre d'articles « À sortir du dépôt » (seuil boutique), « Tout » garde « À commander ».
- La barre reste visible en haut (collante) quand on fait défiler la liste à 360 px ; aucun défilement horizontal.
- Dans l'onglet « Au dépôt », le bouton **« Transférer vers la boutique »** est en évidence dans le bandeau ; dans « En boutique », un lien « Sortir du dépôt » apparaît sur les lignes sous le seuil boutique.
- Le choix est retenu (adresse de la page + préférence locale) ; à la première visite, « Tout ».
- Accessibilité : `role="tablist"` / `tab` / `tabpanel`, flèches gauche/droite, `aria-selected`, nom accessible avec le nombre d'articles.
- Boutique sans dépôt (Pro ou Business non activé) : aucune barre d'onglets, l'écran reste tel qu'aujourd'hui.
- Tests : Vitest (onglets, pastilles, choix retenu), e2e à 360 px en clair et en sombre avec axe, et capture de la barre pour le propriétaire.

## Amendement du propriétaire (17 décembre 2026, fin) : point 7, une page Dépôt au lieu des onglets — à faire dans F2 avant sa fusion

Après essai, le propriétaire ne veut ni des onglets ni des raccourcis repoussés sous la liste. **Le point 7 remplace le point 6 en entier et la partie « vue d'un lieu » du point 4.** Le reste de F2 ne change pas : les mots « En boutique / Au dépôt », le transfert, les seuils, l'alerte, le point 5 (boutique Pro), le calcul côté serveur du résumé d'un lieu (réutilisé ici).

**7.1 L'écran Stock redevient la boutique** (boutique Business avec dépôt actif ; sans dépôt, l'écran reste exactement celui d'avant F2)

- Plus de barre d'onglets « Tout · En boutique · Au dépôt ».
- Les grandes cartes de raccourcis (Recevoir une livraison, Corriger le stock, Gérer les rayons, Transférer) **reviennent en haut, au-dessus de la liste**, dans l'ordre et l'apparence d'avant.
- À côté du titre « Stock », une petite étiquette verte « 🏪 Boutique ». La ligne « Au total (boutique + dépôt) : N articles · X F » reste.
- Liste : tous les articles, comme avant. Le **chiffre principal est la quantité en boutique** (« En boutique : 8 sacs ») ; si l'article a du stock au dépôt, une mention en petit couleur dépôt « + 30 au dépôt ». Niveau, couleur et filtres « À surveiller », etc. se calculent sur la boutique (seuil boutique, sinon seuil de l'article).
- Le groupe « À sortir du dépôt (N) » reste en tête de la liste, avec « Sortir du dépôt » sur chaque ligne.

**7.2 La carte Dépôt : un lieu, pas un raccourci**

- Placée **sous « Nouvel article » et au-dessus des raccourcis**, pleine largeur.
- **Fond ambre plein** (la seule carte colorée de l'écran ; les raccourcis restent blancs), grande icône carton, titre « DÉPÔT », chevron ›.
- Contenu à jour : « 3 articles · 16 unités · Valeur 9 600 F » (la valeur seulement pour qui voit les coûts, ADR 0137), et « ⚠ 1 article à sortir » s'il y en a.
- Toute la carte est un lien vers la page Dépôt (`/inventory/depot` ou nom équivalent), nom accessible complet (« Dépôt : 3 articles, 1 à sortir, ouvrir »), cible tactile pleine.
- **Couleur dépôt distincte de l'orange des boutons principaux** (« Nouvel article », « Transférer vers la boutique » ne doivent pas se confondre avec le dépôt) : un jeton dédié, ambre ou terre, contraste AA en clair et en sombre. Cette couleur est réservée au dépôt partout (carte, page, « + 30 au dépôt », fiche article, transferts).
- Boutique Pro : pas de carte Dépôt, seulement la petite carte du point 5.

**7.3 La page Dépôt**

- En-tête **ambre sur toute la largeur** : « ← Stock », titre « Dépôt », résumé (articles · unités · valeur).
- Bouton principal **« Transférer vers la boutique »** ; à côté, plus discrets : « Recevoir au dépôt » (ouvre la réception avec le lieu « Au dépôt » déjà choisi) et « Corriger le dépôt » (ouvre la correction avec « Au dépôt » déjà choisi).
- Liste : **seulement les articles présents au dépôt**. Chiffre principal « Au dépôt : 30 sacs », en petit et en vert « En boutique : 8 ». Recherche et tri. Toucher une ligne ouvre **la même fiche article** que depuis Stock.
- État vide : « Le dépôt est vide » + « Recevoir au dépôt ».
- Boutique repassée sur Pro avec un dépôt non vide : la page reste accessible, seul « Transférer vers la boutique » est proposé (règle F1), avec le bandeau existant.
- F3 y ajoutera « Exporter en PDF » pour le dépôt seul (prévoir la place).

**7.4 Liens entre les deux**

- Fiche article : « En boutique 8 · Au dépôt 30 · Total 38 », chaque lieu avec son icône et sa couleur.
- Après un transfert lancé depuis la page Dépôt, retour à la page Dépôt avec le message de confirmation ; les chiffres de la carte Dépôt et de Stock sont à jour au retour.

**7.5 Tests et captures**

- Vitest : étiquette « Boutique », carte Dépôt (chiffres, alerte, lien, absente en Pro et sans dépôt), chiffre principal = boutique et « + N au dépôt », page Dépôt (liste limitée au dépôt, état vide, boutons préremplis).
- e2e à 360 px, clair et sombre, avec axe : Stock → carte Dépôt → page Dépôt → Transférer vers la boutique → retour, chiffres à jour ; boutique Pro ; boutique repassée sur Pro.
- Captures pour le propriétaire : stock-boutique.png, page-depot.png, page-depot-vide.png, fiche-article-lieux.png, stock-pro.png (clair et sombre).

**7.6 Correction après captures (17 décembre) : carte Dépôt plus petite.** Le propriétaire la trouve trop grosse. Elle ne prend plus toute la largeur :
- Elle se place **sur la même ligne que « Nouvel article »**, à sa droite, dans l'espace restant (à 360 px, elle tient à côté du bouton ; si l'espace manque, elle passe juste en dessous, à sa largeur naturelle, jamais pleine largeur).
- Même hauteur que le bouton « Nouvel article ». Contenu : icône carton, « Dépôt », le nombre d'articles en petit (« 2 art. ») et une pastille ronde avec le nombre d'articles à sortir s'il y en a (comme la pastille des notifications). Chevron facultatif.
- Elle garde le fond ambre (jetons depot-*), seule de l'écran. Unités et valeur ne sont plus sur la carte : elles restent dans l'en-tête de la page Dépôt.
- Nom accessible complet (« Dépôt : 2 articles, 1 à sortir, ouvrir »), cible tactile ≥ 44 px.
- Captures stock-boutique.png à refaire (clair et sombre).
