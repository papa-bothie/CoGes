# Devis et bons de livraison (prompt 45, ADR 0136)

Guide court pour le commerçant. Les devis sont dans l'offre **Business** (et Premium). Le bon
de livraison est dans **toutes** les offres.

Tout se trouve dans **Vendre**, par la barre « Ventes · Devis · Livraisons » en haut de
l'écran. Sur Pro, « Devis » porte un cadenas et propose de passer à Business.

## Faire un devis

1. **Vendre → Devis → Nouveau devis.**
2. **Le client** : choisissez un client déjà enregistré, ou « Nouveau client » avec son nom
   et son téléphone. Le client nouveau n'est pas ajouté à vos clients tout de suite : sa
   fiche n'est créée qu'à l'encaissement de la vente. Si son numéro est déjà connu, CoGes
   reprend la fiche existante.
3. **Les articles** : cherchez-les dans votre catalogue. Pour chaque ligne, vous pouvez
   changer la quantité, le prix et la remise. Le prix laissé vide est celui du catalogue.
4. **La remise globale** (facultative) : en francs ou en %, sur tout le devis, après les
   remises de ligne. Elle ne peut pas dépasser le total. Le PDF la montre sur la ligne
   « Remise globale ».
5. **La validité** : 30 jours par défaut, de 1 à 365 jours.
6. **Enregistrer le devis.** Il reçoit son numéro (`DEV-000001`) et reste en **Brouillon**.

Un devis ne touche ni au stock, ni à la caisse, ni aux dettes, ni aux chiffres de ventes.

## L'envoyer et le suivre

- **Envoyer sur WhatsApp** : sur un téléphone, le PDF se partage directement (WhatsApp est
  proposé). Sur un ordinateur, le PDF se télécharge et WhatsApp s'ouvre avec un court
  message. Un devis en brouillon passe alors en **Envoyé**.
- **Télécharger le PDF** : le devis au format A4. Il indique « Valable jusqu'au … » et
  « Ce document n'est pas une facture ». Le message de bas de ticket de la boutique n'y
  figure pas : il reste sur le ticket et la facture.
- **Imprimer** : sur un ordinateur, la fenêtre d'impression s'ouvre directement. Sur un
  téléphone, le partage du téléphone s'ouvre ; choisissez-y l'imprimante.
- **Les statuts** : En négociation, Accepté par le client, Refusé par le client. Un devis
  se modifie tant qu'il n'est ni refusé, ni expiré, ni transformé.
- **L'expiration** : à la date dépassée, le devis passe **Expiré**, sauf s'il est accepté
  ou si sa vente est en cours (transformé la veille, il s'encaisse encore le lendemain).
  Trois jours avant, CoGes vous prévient (une seule fois) pour relancer votre client.
  CoGes n'écrit jamais au client lui-même.
- **Dupliquer** : un nouveau devis, avec un nouveau numéro, le même client et les mêmes
  articles, aux prix actuels du catalogue. C'est utile pour refaire un devis expiré.

## Le transformer en vente

1. Sur un devis envoyé, en négociation ou accepté : **Transformer en vente**.
2. L'écran de vente s'ouvre **prérempli** : client, articles, prix et remises. Vous pouvez
   tout changer. Une vente n'a pas de remise globale : celle du devis est répartie sur les
   articles, en remises de ligne, au franc près. Le total de la vente est celui du devis.
3. Si un article manque, la ligne l'indique : « Stock insuffisant : 10 disponibles sur 15 ».
   Vous avez deux choix :
   - **Baisser à 10** ;
   - **Faire une entrée de stock**, puis revenir à la vente.

   CoGes ne vend jamais au-delà du stock.
4. **Encaisser** comme d'habitude. Le devis passe alors **Transformé en vente**, et il est
   verrouillé : un devis ne donne qu'une seule vente.

Sur la fiche du devis, le **Suivi** montre tout le chemin : Devis → Vente → Bon de livraison.

## Faire un bon de livraison (en une ou plusieurs fois, ADR 0139)

1. Ouvrez une **vente validée** et touchez **Bon de livraison**. Le bon s'ouvre prérempli
   avec **tout ce qui reste à livrer**.
2. Dans le tableau **Articles** (Description, Qté commandée, Qté livrée, Reste à livrer,
   Observations), changez la **quantité livrée** si tout ne part pas aujourd'hui, ajoutez une
   observation par article si besoin, puis **Enregistrer les quantités**. Un article à 0 ne
   s'imprime pas. CoGes refuse plus que le reste à livrer.
3. Remplissez l'adresse, le quartier, un point de repère (« en face de la mosquée »), la personne qui reçoit et son téléphone
   (c'est le client par défaut), et le livreur si vous voulez.
4. **Les prix sont masqués par défaut.** Cochez « Afficher les prix sur le bon » pour les
   montrer (prix unitaire et montant de ce qui est livré).
5. **Partie en livraison**, puis **Livré** : CoGes demande la date, le nom de la personne
   qui a reçu et, si le client en signale, les **réserves sur la livraison** (colis abîmé,
   article manquant…). Tant qu'il n'est pas livré, le bon peut être **annulé** : ses
   quantités redeviennent à livrer.
6. **Envoyer sur WhatsApp**, **Télécharger le PDF** ou **Imprimer** : le bon A4 suit le
   bordereau papier, avec les cadres « Visa du client » (Reçu le, Signature, Réserves : les
   réserves notées, ou des pointillés pour les écrire à la main) et « Visa du fournisseur »
   (Livré le, Signature).
7. S'il reste de la marchandise, la fiche de la vente propose **Livrer le reste** : un
   nouveau bon, prérempli avec ce qui reste. Quand tout est livré, plus aucun bon ne se fait.

La vente affiche son **état de livraison**, sur sa fiche et dans la liste : « Non livrée »,
« Partiellement livrée » ou « Livrée » (seuls les bons **livrés** comptent). Un article
rendu par un retour n'est plus à livrer.

L'**e-mail de la boutique** (Réglages → Ma boutique) s'imprime en haut de la facture, du
devis et du bon de livraison quand il est rempli.

Le bon ne touche ni au stock ni à la caisse. Si la livraison échoue ou si la marchandise
revient, utilisez **Faire un retour** depuis le bon : le retour gère déjà le stock, le
remboursement ou la dette.

**Vendre → Livraisons** liste les bons, « À livrer » en premier. Sur téléphone, « Partie en
livraison » se touche directement depuis la ligne.
