# 0139 — Bon de livraison en plusieurs fois, comme le bordereau papier

- **Date** : 2026-12-07
- **Phase** : suite du lot 45 (devis et bons de livraison)
- **Statut** : acceptée ; amende 0136 (« un seul bon vivant par vente »)
- **Décideur** : utilisateur (via AskUserQuestion)

## Contexte

Le bon de livraison de l'ADR 0136 reprenait toutes les lignes de la vente, un seul bon
vivant par vente (`delivery_notes_sale_uq`). Le bordereau papier des commerçants livre en
plusieurs fois : colonnes « Description », « Qté commandée », « Qté livrée », « Reste à
livrer », « Observations », des réserves écrites par le client et deux cadres de visa.
Le propriétaire a demandé :

- plusieurs bons par vente, chacun avec ses quantités, jamais plus que le reste ;
- l'état de livraison de la vente dans sa fiche et dans la liste, et « Livrer le reste » ;
- les réserves saisies au passage à « livré » ;
- l'e-mail de la boutique en tête des documents A4.

Le bon reste un document : aucun effet sur le stock, déjà sorti à la vente.

## Options envisagées

État de livraison de la vente (Sales est sous Deliveries et ne lit jamais les bons) :
1. **Colonne `sales.delivery_state` tenue par la base (retenue)** : des triggers la
   rafraîchissent (comme `pa_sale_rollup`, ADR 0062). Sales la lit sans connaître
   Deliveries, et un filtre reste possible plus tard.
2. Lecture groupée côté Deliveries, composée par le front : aucune colonne, mais une
   requête de plus par page de ventes.

Bons créés avant ce lot (sans lignes) :
1. **Tout livré d'un coup (retenue)** : la migration leur crée une ligne par article, au
   vendu moins rendu.
2. Les laisser sans lignes : on aurait pu refaire un bon pour la même marchandise.

« Qté commandée » et retours :
1. **Vendu moins rendu (retenue)** : un article rendu n'est plus à livrer. Un retour
   n'est jamais bloqué ; si le déjà-livré dépasse, le reste est borné à 0.
2. Vendu seulement.

Quantités après la création :
1. **Modifiables tant que le bon est ouvert (retenue)** : « à livrer » ou « en cours »,
   même contrôle du reste, figées une fois livré ou annulé.
2. Figées à la création : annuler et refaire, un numéro consommé à chaque erreur.

## Décision

Révision **0051** :

- **`delivery_note_lines`** : ce qu'un bon livre de chaque ligne de la vente
  (`company_id`, `delivery_note_id`, `sale_item_id`, `qty_delivered` ≥ 0,
  `observation` de 300 caractères au plus).
  - Une ligne par article et par bon, clés étrangères composites, RLS FORCE, aucun accès
    pour `coges_analytics`, aucun DELETE.
  - `delivery_note_lines_guard` vérifie que la ligne appartient à la vente du bon (`CG066`)
    et que le bon est ouvert (`CG064`).
  - Le même trigger **verrouille la vente** (`FOR UPDATE`), puis refuse une quantité qui
    monte au-delà de vendu − rendu − les autres bons non annulés (`CG065`).
- **`delivery_notes_sale_uq` retiré**, remplacé par un index simple. La descente annule
  les plus anciens bons vivants d'une même vente, puis remet l'index.
- **`delivery_notes.reservations`** (500 caractères), et **`companies.email`** (254, format
  vérifié en base et par Pydantic).
- **`sales.delivery_state`** : `not_delivered`, `partial`, `delivered`, ou `NULL` sans bon
  vivant.
  - Calculé par `sale_delivery_state()` d'après les seuls bons **livrés**, contre vendu
    moins rendu.
  - Rafraîchi à la création et au changement de statut d'un bon, et à chaque ligne de
    retour.

Service et API :

- `POST /delivery-notes` : lignes facultatives ; sans lignes, chaque article reçoit son
  reste.
  - La vente est verrouillée d'abord : deux bons simultanés passent l'un après l'autre.
  - Un bon qui ne livre rien est refusé (409 `delivery_nothing_to_deliver`) : il n'y a
    plus de bon possible quand tout est livré ou prévu.
  - Dépassement du reste : 409 `delivery_qty_exceeds_remaining`, avec le reste permis.
  - Ligne étrangère à la vente : 422 `delivery_line_not_in_sale`.
- `PATCH` accepte `lines` (seules les lignes envoyées changent).
- `POST …/status` accepte `reservations` au passage à « livré » seulement.
- Nouvelle route `GET /delivery-notes/remaining?sale_id=` : de quoi préremplir un bon et
  décider de « Livrer le reste ».
- Le « reste à livrer » imprimé sur un bon compte ce bon et les bons non annulés créés
  avant lui : un bordereau ne change pas quand le suivant arrive.
- Prix montrés : montant livré = total figé de la ligne au prorata de la quantité livrée.

PDF :

- Colonnes Description · Qté commandée · Qté livrée · Reste à livrer · Observations, plus
  Prix unitaire et Montant si le bon montre les prix. Les lignes à 0 ne s'impriment pas.
- Cadres « Visa du client » (Reçu le, Signature, Réserves : le texte saisi, sinon trois
  lignes en pointillé) et « Visa du fournisseur » (Livré le, Signature).
- E-mail de la boutique sous le téléphone et l'adresse, à pastille enveloppe, et dans le
  bloc « De ». Pour toutes les pièces A4, par `A4Shop.email`.

Front :

- Tableau des lignes à quantités et observations modifiables sur la fiche du bon.
- Réserves dans la fenêtre « Livré », puis affichées sur la fiche.
- Puce d'état sur la fiche et dans la liste des ventes.
- Sur la fiche de vente : une tuile par bon vivant, puis « Bon de livraison » ou « Livrer
  le reste ».
- Champ e-mail dans Réglages → Ma boutique, et e-mail en tête de la facture à l'écran.

## Conséquences

- Tests :
  - en base : dépassement refusé, ligne étrangère à la vente, quantité négative ;
  - deux bons simultanés, par l'API et par la base seule ;
  - un bon annulé rend le reste, un retour baisse le reste ;
  - isolation entre entreprises (RLS et route `remaining`) ;
  - par le PDF : colonnes, ligne à 0 absente, réserves, pointillés, e-mail ;
  - e2e 100 → 60 → 40 à 360 px avec axe.
- Registres : `READ_ROUTES` gagne une classe `BY_ID` (lecture qui exige l'identifiant d'une
  ressource, essayée avec celui de A et celui de B), `HOSTILE_FILTERS` et le registre des
  droits d'offre gagnent la route `remaining`.
- `delivery_note_exists` disparaît, remplacé par `delivery_nothing_to_deliver`.
- Rien n'est préparé au-delà : aucune livraison partielle ne touche le stock, aucune
  tournée ni aucun livreur comme entité.
