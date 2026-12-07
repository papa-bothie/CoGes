# 0136 — Devis (Business) et bon de livraison (toutes les offres)

- **Date** : 2026-12-02
- **Phase** : prompt 45 (`docs/prompts/45-devis-et-bon-de-livraison.md`)
- **Statut** : acceptée. Elle amende la liste « Hors V1 » de `CLAUDE.md` (devis), l'ADR 0109
  (brouillon d'un devis au-delà du stock) et l'ADR 0132 (droit d'offre `quotes`). Amendée par
  l'ADR 0139 : plusieurs bons par vente, chacun avec ses quantités (bordereau papier).
- **Décideur** : le propriétaire. Le périmètre vient de sa décision du 02/12/2026 :
  - devis réservé à Business et Premium, bon de livraison pour toutes les offres ;
  - pas de remise globale (levé pour le devis le 04/12/2026, voir « Retouches ») ;
  - relance au commerçant seulement ;
  - jamais de vente au-delà du stock ;
  - un seul bon par vente ;
  - ni photo ni GPS.

  Quatre points ont été tranchés par AskUserQuestion le 02/12/2026 : le lien entre la vente
  et le devis, le stock, le client rapide et la navigation.

## Contexte

`CLAUDE.md` rangeait les devis hors V1. Le propriétaire les ouvre pour l'offre Business. Les
commerçants qui vendent en gros chiffrent une commande, la négocient, puis la livrent. Ils le
font aujourd'hui sur papier ou sur WhatsApp. Il faut le faire sans toucher au cycle vente →
stock → argent :

- un devis est une proposition, pas une vente ;
- un bon de livraison est un document, pas un mouvement de stock.

L'architecture impose une contrainte. Le module des ventes est **sous** celui des devis
(dépendances vers le bas). Pourtant, la confirmation d'une vente doit passer le devis en
« transformé » dans **la même transaction**.

## Options envisagées

**Lien entre la vente et le devis (question posée)**
1. **Colonne `sales.quote_id` et trigger (retenue).** « Transformer en vente » ouvre un
   brouillon qui porte le devis. À la confirmation, par la route habituelle, le trigger
   `sale_confirm_converts_quote` passe le devis en `converted`, avec `sale_id` et
   `converted_at`. Il refuse (`CG060` ⇒ 409 `quote_not_convertible`) si le devis a été
   refusé ou a expiré entre-temps. Le précédent est l'ADR 0014 : une règle que le sens des
   dépendances interdit descend en base.
2. Une route `POST /quotes/{id}/confirm-sale` qui appelle la façade des ventes. Il y aurait
   eu deux chemins de confirmation à maintenir et à classer.

**Stock au moment de transformer (question posée)**
1. **Le brouillon reprend les quantités du devis, sans le contrôle du panier (retenue).**
   L'écran de vente marque la ligne « Stock insuffisant : 10 disponibles sur 15 » et propose
   deux choix : baisser la quantité, ou faire une entrée de stock et revenir. La confirmation
   reste l'autorité : `insufficient_stock` (avec `available` et `requested`), puis `CG020` en
   base. Jamais de vente au-delà du stock. C'est un écart assumé à l'ADR 0109 pour ce seul
   brouillon.
2. Plafonner les quantités au stock à la création du brouillon. Le commerçant aurait pu ne
   pas voir qu'il vendait moins que le devis.

**Client rapide (question posée)**
1. **Le devis garde le nom et le téléphone ; la fiche client est créée à la confirmation de
   la vente (retenue, précisée par le propriétaire avant fusion).** « Transformer » pose le
   client rapide en attente sur le brouillon (`sales.pending_customer_name|phone`). À la
   confirmation, dans la même transaction, `customers_service.find_or_create` reprend un
   client vivant au même numéro (9 derniers chiffres, signes ignorés), sinon il crée la
   fiche. Une transformation abandonnée ne crée personne. Un client choisi à la caisse
   remplace le client rapide. Les prospects qui n'achètent pas ne remplissent pas la liste
   des clients.
2. Créer la fiche tout de suite, comme l'écran de vente.

**Navigation (question posée)**
1. **Une barre « Ventes · Devis · Livraisons » en tête de la rubrique Vendre (retenue).**
   Les cinq onglets de la maquette v2 restent inchangés.
2. De nouveaux onglets dans le menu principal.

*Complément du 2026-12-03 (question posée)* : les trois écrans deviennent des
**sous-entrées de « Vendre »** dans `lib/navigation.ts` (`children`, `quotes:read` et
`deliveries:read`, droit d'offre `quotes` pour les devis), seule source de la barre
`SalesTabs`. La barre paraît aussi sur la caisse, où « Vendre » ouvre d'abord : devis et
livraisons à un appui depuis le tableau de bord. Sur Pro, « Devis » reste visible avec le
cadenas et mène à la carte « Disponible avec Business ». « Vendre » s'ouvre sur les devis ou
les livraisons pour qui ne lit qu'eux. Écartés : un menu déroulant sur « Vendre » (deux appuis
pour vendre) et deux onglets de plus (barre basse trop chargée à 360 px).

## Décision

### Devis (révision 0046)

**Tables et numéros**
- `quotes` et `quote_lines` sont en RLS FORCE, avec des FK composites. `coges_analytics` n'y
  a aucun accès.
- Les numéros `DEV-000001` viennent de `document_counters`, sans trou ni réemploi. La largeur
  est de 6 chiffres, comme `V-000123`.
- Le devis porte un client existant **ou** un client rapide (`quotes_customer_check`).
- La validité va de 1 à 365 jours, 30 par défaut (`quotes_validity`).

**Lignes**
- Le libellé, l'unité et le taux sont figés à l'écriture de la ligne.
- Le taux suit la règle des ventes : `sales_service.line_tax_rate`, où le paramètre
  d'entreprise prime.
- Un prix omis est celui du catalogue.
- Les montants sont des colonnes générées, comme `sale_items`.
- Il n'y a pas de remise globale.
- `coges_app` n'a pas de DELETE (T36 inchangé). Une ligne remplacée est donc **retirée**
  (`removed_at`) : `PATCH` avec `lines` remplace toutes les lignes.

**Statuts**
- Le cycle est : brouillon → envoyé → en négociation → accepté | refusé | expiré, puis
  transformé.
- Changements possibles à la main : « envoyé » depuis un brouillon, « en négociation »
  depuis envoyé ou accepté, « accepté » depuis brouillon, envoyé ou en négociation,
  « refusé » depuis tout statut ouvert. Redemander le même statut ne change rien. Chaque
  changement est écrit dans l'audit critique et raconté dans l'historique.
- Le devis se modifie tant qu'il n'est ni transformé, ni refusé, ni expiré. Les triggers
  `quote_lines_guard` (`CG062`) et `quotes_guard` (`CG061`) verrouillent un devis transformé.
- Un devis échu se lit « expiré » tout de suite, sans attendre la nuit (`effective_status`).
  Brouillon, envoyé et en négociation expirent ; un devis accepté n'expire jamais.
- Un devis dont la vente est un **brouillon vivant** n'expire pas, ni à la lecture ni la
  nuit (`sales_service.quotes_with_live_draft`). Transformé le soir, il se confirme encore
  le lendemain. Il n'est pas relancé non plus.

**Transformation**
- `POST /quotes/{id}/convert` part d'un devis envoyé, en négociation ou accepté. Il
  verrouille le devis, puis rouvre le brouillon vivant ou en ouvre un.
- `sales_quote_live_uq` garantit une seule vente non annulée par devis, y compris en
  concurrence (test à 8 appels).
- Une correction de vente (ADR 0119) ne recopie pas `quote_id` : le devis reste relié à la
  vente d'origine.

**Tâche de nuit `quotes.daily_all`** (06 h 10, dans `job_runs`)
- Elle passe en « expiré » les devis échus.
- Elle prévient le **commerçant** (`quote_expiring`, destinataires : `quotes:update`) quand
  un devis envoyé ou en négociation expire dans 3 jours ou moins.
- La relance est faite une seule fois (`reminded_at`, posé dans la même transaction que
  l'alerte). Elle dit « dans N jours », « demain » ou « aujourd'hui » si une nuit a été
  manquée.
- Le client n'est jamais contacté par CoGes.

**Droits par offre et permissions**
- Le code `quotes` entre dans `BUSINESS_FEATURES` et dans `plans.features` de Business et
  Premium. Toutes les routes passent par `require_feature("quotes")` : Pro reçoit 403
  `plan_feature_required` avec `required_plan: business`.
- Les permissions sont `quotes:read|create|update|convert`. Le verbe `convert` s'ajoute au
  vocabulaire de `permissions.action`.
- Le vendeur a les quatre, le comptable la lecture, le gérant tout. La grille des droits
  gagne la ligne « Faire des devis et les transformer en vente », et la lecture rejoint
  « Voir… ». Le support lit les devis (`support_access.PERMISSIONS`).

**PDF A4 « DEVIS »** : le gabarit de la facture est maintenant commun (`app/core/pdf_a4.py`,
tiré de `render_invoice` sans en changer le rendu). Le devis y ajoute :
- le numéro, la date et « Valable jusqu'au … » ;
- les remises par ligne ;
- « TVA non applicable » quand tous les taux valent 0 ;
- « Ce document n'est pas une facture » ;
- un cadre « Bon pour accord ».

**Aucun effet** : un devis n'écrit ni mouvement, ni paiement, ni dette, ni vente, ni
événement d'outbox. Le test compte ces tables avant et après tout le cycle d'un devis.
Aucun nouveau type d'événement n'est créé.

### Bon de livraison (révision 0047)

**Table et numéros**
- `delivery_notes` est en RLS FORCE. Les numéros `BL-000001` viennent de
  `document_counters`.
- Il y a **un seul bon vivant par vente**. `delivery_notes_sale_uq` est un index unique
  partiel, hors bons annulés : un bon annulé se refait. Le test le vérifie en concurrence, à
  6 appels, et sur un bon annulé puis refait. La liste par vente rend le bon vivant
  d'abord.
- Un bon se crée seulement sur une vente confirmée : le service refuse avec
  `delivery_sale_not_confirmed`, et la base aussi (`CG063`).
- Les lignes **ne sont pas recopiées**. Ce sont celles de la vente, lues par
  `sales_service.build_receipt`, la même lecture que le reçu.
- Le récepteur omis est le client de la vente, avec son téléphone.

**Statuts**
- Le cycle est : à livrer → en cours de livraison → livré. « Livré » exige la date et le
  nom de qui reçoit : le schéma le vérifie (422) et la base aussi
  (`delivery_notes_delivered_complete`).
- « Annulé » reste possible tant que le bon n'est pas livré.
- Livré ou annulé, le bon est figé (`CG064`).
- Chaque changement est écrit dans l'audit critique et raconté dans l'historique.

**Retours** : une livraison ratée ou une marchandise renvoyée passe par le retour
existant. Le bon donne un lien « Faire un retour », et rien de nouveau n'est ajouté.

**Droits par offre et permissions**
- Toutes les offres ont droit au bon : les routes passent par le droit commun `documents`,
  dont Pro dispose.
- Les permissions sont `deliveries:read|create|update`. Le vendeur a les trois, le
  comptable la lecture.
- La grille des droits gagne la ligne « Faire les bons de livraison » : elle compte
  maintenant 16 lignes. Le support lit les bons.

**PDF A4 « BON DE LIVRAISON »** : il reprend le même gabarit. Il donne :
- le numéro, la date, la vente et la facture liées, et l'état ;
- deux cadres : « CLIENT » et « LIVRER À » (adresse, quartier, repère, téléphone) ;
- les articles et les quantités, **sans prix** tant que `show_prices` est faux (c'est le
  réglage par défaut) ;
- deux cadres de signature, « Livré par » et « Reçu par », avec la date.

**Écrans**
- La liste « Livraisons » montre les bons « à livrer » en premier. « Partie en
  livraison » s'y fait en un geste.
- La fiche du bon permet de modifier l'adresse et de cocher les prix. Elle porte les
  actions de statut et le partage du PDF.
- Le bouton « Bon de livraison » de la fiche d'une vente crée le bon, ou l'ouvre s'il
  existe déjà.

### Découpage

Le lot tient sur **une seule branche**, `feat/devis-et-livraison`, avec un commit par
partie (devis backend, devis front, bon de livraison). Les PR empilées demandaient de
régénérer `openapi.json` et les deux `types/api.ts` à chaque étage, pour un gain de relecture
faible. Le prompt laissait ce choix (« si utile »).

## Conséquences

- La révision 0046 se fait en ajout seul. Sa descente efface les alertes `quote_expiring` et
  les compteurs `quote`, comme la révision 0029 le fait pour `support_access`.
- Les registres de la CI sont à jour : routes à droit d'offre (préfixe `/api/v1/quotes`
  gardé), écritures face au COMMIT refusé, lectures croisées (les deux boutiques du test
  passent au palier « sur devis »), routes paramétrées, beat.
- Le palier de test « sur devis » se met à jour avec le catalogue (`ON CONFLICT DO UPDATE`).
- `customers_service.find_or_create`, `sales_service.open_draft_for_quote`,
  `live_sale_for_quote`, `sales_of_quotes` et `line_tax_rate` sont des façades nouvelles.
- `content/offres.json` gagne `quotes` dans Business et Premium. Le test du lot B le compare
  à `plans`. La vitrine montre donc « Devis » parmi ce qu'ajoute Business, et
  l'administration peut l'accorder en droit acquis.
- « Nouvelle vente » ne reprend jamais le brouillon d'un devis : `GET /sales` gagne le
  filtre `from_quote`.
- Il n'y a pas d'envoi du devis par CoGes. Le partage passe par le téléphone ou WhatsApp,
  depuis l'écran.

## Retouches du 2026-12-04

Demandées par le propriétaire après la fusion (PR n° 112 et 113). Quatre points tranchés par
AskUserQuestion le 04/12/2026, chaque fois l'option recommandée.

1. **« Imprimer »** à côté de « Télécharger », sur le devis et le bon de livraison
   (`printPdf`, `lib/pdf-share.ts`). Sur un téléphone (pointeur tactile qui sait partager un
   fichier), c'est le partage du système. Ailleurs, le PDF est chargé dans un cadre caché
   en `blob:`, puis `print()` est appelé. Si le navigateur refuse, ou si le lecteur ne se
   charge pas en 15 s, le PDF est téléchargé. La CSP de l'application gagne
   `frame-src 'self' blob:`, sa seule directive nouvelle. La vitrine garde `frame-src 'self'`.
2. **Message de bas de ticket** (`companies.receipt_footer`) : il n'est plus imprimé sur le
   devis ni sur le bon (`A4Shop.receipt_footer=None`). Il reste sur le ticket et la facture.
3. **Remise globale sur le devis seulement** (révision 0048) :
   - Elle est stockée dans `quotes.global_discount_amount` (montant) **ou**
     `quotes.global_discount_rate` (taux, 0,1 = 10 %), jamais les deux
     (`quotes_global_discount_one`, taux entre 0 et 1).
   - Elle porte sur le **hors-taxe des lignes après leurs remises**. Le taux est relu à
     chaque calcul et arrondi au franc ; il ne dépasse jamais le hors-taxe.
   - `quotes/discount.py` (pur) la répartit au prorata, chaque part arrondie au franc
     inférieur. Les francs restants vont sur la dernière ligne, puis remontent ligne par
     ligne si elle n'a plus la place : une ligne ne passe jamais sous zéro.
   - La TVA est recalculée par ligne, avec les arrondis de `sale_items`.
   - Le devis affiche les totaux **après** répartition (`global_discount`,
     `global_discount_total`, `tax_total`, `total`).
   - « Transformer en vente » ajoute la part de chaque ligne à sa remise : la vente n'a pas
     de remise globale, et son total est celui du devis.
   - Un montant au-delà du hors-taxe est refusé (409 `global_discount_exceeds_total`), à
     l'écriture comme à la transformation. Une modification des lignes qui le ferait
     dépasser est refusée aussi.
   - « Dupliquer » remet la remise globale à zéro, comme les remises de ligne.
   - La place d'une ligne est son hors-taxe exact arrondi au centime inférieur, et la TVA se
     calcule sur le hors-taxe exact, comme les colonnes générées : une quantité à décimales
     ne donne ni un centime d'écart avec la vente, ni une remise au-delà de la ligne.
   - Sur la vente, baisser la quantité d'une ligne dont la remise dépasserait alors son
     montant réduit cette remise au prorata de la quantité (`update_item`) : « Baisser à 5 »
     reste possible sur une ligne qui porte sa part de remise globale.
   - Le champ de l'écran lit « 10 % » et « 5 000 F ». Il refuse un autre texte, ou plus de
     deux décimales, au lieu d'effacer la remise.
   - Le PDF montre « Remise globale », suivi de « (10 %) » quand elle est en pourcentage.
4. **« Point de repère »** remplace « Repère » sur l'écran et le PDF du bon, avec l'exemple
   grisé « Ex. : en face de la mosquée, à côté de la pharmacie ».
