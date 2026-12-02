# Prompt 45 — Devis (Business) et bon de livraison (toutes les offres)

> **STATUT : PRÊT** (2 décembre 2026). Décisions du propriétaire : devis réservé à l'offre Business (et Premium) ; bon de livraison pour toutes les offres ; pas de remise globale ; relance du devis = notification au commerçant seulement ; pas de vente au-delà du stock ; un seul bon de livraison par vente ; pas de photo ni de GPS.

Branche `feat/devis-et-livraison`, depuis `main` à jour.

## Prompt à donner à l'agent

```
Lot « Devis et bon de livraison » (branche feat/devis-et-livraison, depuis main à jour).
Règles habituelles : ADR au prochain numéro libre, tests d'abord, aucun service payant,
aucune nouvelle dépendance sans justification dans l'ADR, migrations en ajout seul
(ADR 0083), RLS FORCE sur toute table métier, ne jamais ouvrir ni commiter .env,
deploy/.env.preprod, backend/.vercel/ ni /etc/coges/*. Résumé en français, questions
ouvertes par AskUserQuestion. Lis d'abord CLAUDE.md, les ADR des ventes, des documents PDF
(0112, 0113, 0114) et des droits par offre (0132).

Réutiliser, ne pas recréer : le calcul des lignes de vente (prix, remise par ligne, TVA
figée par ligne depuis companies.default_tax_rate et products.default_tax_rate), le format
des montants (core/display.py, « 25 000 FCFA »), la mise en page A4 de la facture
(sales/documents.py, core/pdf.py), le partage PDF (frontend/lib/pdf-share.ts), le client
rapide de l'écran de vente, les notifications du commerçant, la numérotation sans trou
déjà utilisée pour les ventes.

D. DEVIS (fonction « quotes », offre Business et Premium seulement)
D1. Droits : nouveau code « quotes » dans plan_features (BUSINESS_FEATURES), migration qui
    l'ajoute aux offres business et premium dans plans.features, contrôle serveur par
    require_feature (403 avec required_plan pour Pro), écran qui reflète le bloc plan de
    /auth/me (entrée de menu « Devis » visible avec l'invitation à passer à Business).
    Permissions RBAC : quotes:read, quotes:create, quotes:update, quotes:convert, données
    aux rôles comme pour les ventes (le vendeur crée et transforme, le gérant tout).
D2. Données : quotes (company_id, numéro DEV-0001 par entreprise sans trou ni réemploi,
    client existant OU client rapide nom + téléphone, date d'émission, date de validité,
    note, statut, vente liée, créé par) et quote_lines (article du catalogue, libellé
    figé, quantité, prix unitaire, remise de ligne, taux de TVA figé). Montants en entier
    XOF comme les ventes. Pas de remise globale.
D3. Validité : 30 jours par défaut, modifiable par devis (au moins 1 jour, au plus 365).
D4. Statuts : brouillon → envoyé → en négociation → accepté | refusé | expiré ; transformé
    quand la vente est créée. Expiré posé automatiquement (tâche de beat idempotente,
    inscrite dans job_runs) à la date de validité dépassée, sauf accepté ou transformé.
    Modifiable tant qu'il n'est ni transformé, ni refusé, ni expiré. Transformé = verrouillé.
D5. Aucun effet sur le stock, la caisse, les dettes ni les rapports de ventes.
D6. Relance : notification au COMMERÇANT (pas au client) 3 jours avant l'expiration d'un
    devis envoyé ou en négociation, une seule fois par devis (tâche de beat idempotente).
D7. « Transformer en vente » (statut accepté, envoyé ou en négociation) : ouvre l'écran de
    vente PRÉREMPLI (client, lignes, prix, remises) ; le commerçant peut tout modifier
    avant de valider. Le stock est vérifié à la validation par les règles actuelles : si
    une ligne dépasse le stock, message clair « Stock insuffisant : 10 disponibles sur 15 »
    avec deux choix (baisser la quantité, ou aller faire une entrée de stock et revenir) ;
    JAMAIS de vente au-delà du stock. À la validation, dans la même transaction : vente
    créée, devis « transformé » avec le lien vers la vente, audit. Un devis ne donne
    qu'une seule vente (verrou, test de concurrence).
D8. « Dupliquer » : nouveau devis brouillon, nouveau numéro, mêmes client et lignes, prix
    actuels du catalogue proposés.
D9. PDF A4 « DEVIS » : même gabarit que la facture, numéro, dates d'émission et de
    validité (« Valable jusqu'au … »), lignes, remises, TVA (ou « TVA non applicable »
    si tous les taux valent 0), total, mention « Ce document n'est pas une facture ».
    Partage : sur téléphone, partage du PDF (WhatsApp proposé) avec un court message
    prérempli ; sur ordinateur, téléchargement du PDF puis ouverture de WhatsApp avec le
    message. Envoyer le devis le passe en « envoyé » s'il était brouillon.
D10. Écrans : liste (filtres par statut, recherche client ou numéro, badge « expire dans
    N jours »), fiche, éditeur (même ergonomie que la vente), historique visible :
    DEV-0001 → Vente n° 0123 (sa facture) → BL-0078.

L. BON DE LIVRAISON (toutes les offres, fonction existante « documents » ou « sales »)
L1. Créé DEPUIS une vente validée, un seul par vente (contrainte unique). Il ne touche ni
    au stock ni à la caisse : c'est un document.
L2. Données : delivery_notes (company_id, numéro BL-0001 par entreprise sans trou, vente,
    adresse de livraison, quartier, repère, nom et téléphone du récepteur, livreur
    facultatif, statut, date de livraison, note, afficher les prix oui/non) ; les lignes
    sont celles de la vente (articles et quantités), lues, jamais recopiées à la main.
L3. Statuts : à livrer → en cours de livraison → livré (date et nom du récepteur requis).
    « Annulé » possible tant qu'il n'est pas livré. Une livraison qui échoue ou une
    marchandise renvoyée passe par le RETOUR existant (lien « Faire un retour » depuis le
    bon), qui gère déjà stock, remboursement ou dette : rien de nouveau à ce sujet.
L4. PDF A4 « BON DE LIVRAISON » : en-tête de la boutique, numéro, vente et facture liées,
    client, adresse, quartier, repère, récepteur et téléphone, articles et quantités,
    prix MASQUÉS par défaut (option « afficher les prix » enregistrée sur le bon), deux
    cadres de signature « Livré par » et « Reçu par » avec date. Même partage que le devis.
L5. Écrans : bouton « Bon de livraison » sur la fiche d'une vente (créer ou ouvrir),
    liste « Livraisons » (filtres par statut, « à livrer » en premier), changement de
    statut en un geste sur téléphone.
L6. Permissions : deliveries:read, deliveries:create, deliveries:update, données comme
    les ventes.

T. TESTS (d'abord) ET FIN
- Isolation inter-tenant sur les nouvelles tables (fuite inter-tenant de la CI) ;
  numérotation sans trou et sans réemploi, y compris en concurrence ; Pro reçoit 403 sur
  toutes les routes devis, Business et Premium non ; aucun effet d'un devis sur stock,
  caisse, dettes et rapports ; transformation : vente identique au devis si rien n'est
  modifié, refus propre si stock insuffisant, une seule vente par devis ; expiration et
  relance idempotentes ; un seul bon par vente ; le bon ne bouge pas le stock ; PDF :
  « TVA non applicable » quand tous les taux valent 0, prix masqués par défaut ;
  e2e : devis → envoi → transformation → vente → bon de livraison → livré.
- Registres de la CI à jour (écritures, lectures, routes, beat, droits, permissions),
  contrôles d'intégrité existants verts. Suite complète, ruff, mypy, make front-check,
  Lighthouse sur les nouveaux écrans, CI verte. ADR, CLAUDE.md, guide utilisateur court
  dans docs/guides (faire un devis, le transformer, faire un bon de livraison).
- Découpe en PR empilées si utile (devis backend, devis front, bon de livraison), chacune
  verte.
```

## Après le lot (propriétaire)

1. Relire et fusionner les PR dans l'ordre, puis déployer (Actions → « Déployer » → production, puis `deploy.sh production <version>`).
2. Tester avec une boutique **Business** : créer un devis, le partager sur WhatsApp, le transformer en vente, faire le bon de livraison, le passer à « livré ».
3. Tester avec une boutique **Pro** : le menu « Devis » invite à passer à Business ; le bon de livraison fonctionne.
4. Mettre à jour la vitrine et la grille des offres : « Devis » dans Business, « Bon de livraison » dans toutes les offres.
