# Effacer une boutique à la demande de son gérant

Conditions (articles 8 et 9) et politique de confidentialité : après la fin ou la
suspension, les données sont gardées au moins 30 jours, puis supprimées **à la demande du
client**. Cette page dit comment (ADR 0154). Compter 30 minutes ; réponse au client sous
30 jours au plus.

> **C'est définitif.** La base ne garde aucune corbeille. En cas de doute, la boutique en
> pause ne coûte rien : attendre.

Ne concerne pas le **sur-site** : les données y sont sur le PC du client, qui les efface en
désinstallant (`docs/runbooks/sur-site.md`). La commande n'y existe pas.

## Avant la toute première fois

1. Sur Neon, en `neondb_owner`, **avant** de déployer la révision 0063 (sinon la migration
   s'arrête sans rien toucher et nomme ce script) :
   `psql "$NEONDB_OWNER_DSN" -f deploy/sql/create_eraser_role.sql`
2. Ouvrir un **registre des effacements**, hors de CoGes (tableur ou cahier, à côté du
   gestionnaire de mots de passe). Une ligne par effacement, voir l'étape 5.

## 1. Vérifier la demande

- **Qui demande ?** Seul le gérant, pour sa boutique. Une demande par WhatsApp ou par
  téléphone ne suffit pas : la faire confirmer **par écrit** depuis le numéro ou l'adresse
  e-mail de son compte (Administration → la boutique → Personnes).
- **Un doute ?** Rappeler le numéro **du compte**, jamais celui qui vient d'écrire. Un
  vendeur fâché ou un concurrent peut écrire aussi.
- **Plusieurs gérants** : l'accord écrit de chacun.
- **Que dire avant ?** À envoyer, et à garder avec la réponse :

  > Bonjour, vous demandez l'effacement de la boutique « … » (identifiant …). Nous vous
  > remettons d'abord une copie de toutes vos données. Ensuite, ventes, stock, clients,
  > dettes, photos et comptes seront supprimés **définitivement**, sans retour possible.
  > Les conditions prévoient une conservation d'au moins 30 jours après l'arrêt : si vous
  > voulez l'effacement avant, dites-le clairement. Vos obligations comptables et fiscales
  > restent les vôtres : gardez bien la copie. Répondez « Je confirme l'effacement de … ».

- **Moins de 30 jours de pause ?** Possible seulement si le client a écrit qu'il renonce à
  ce délai.

## 2. Mettre la boutique en pause

L'effacement refuse un essai, un abonnement actif ou en retard, et une licence. Si la
boutique n'est pas déjà en pause par les relances, arrêter son abonnement, sur le VPS :

```bash
docker compose -p coges exec worker python -m app.cli suspend-subscription \
  --slug boutique-diallo --reason "Effacement demandé par le client"
```

Le bouton « Suspendre l'entreprise » de l'administration ne suffit pas : il coupe l'accès,
pas l'abonnement. Un mois déjà payé n'est pas remboursé par cette commande : le dire au
client, ou attendre la fin de sa période.

La pause fige les données : l'archive de l'étape 3 est complète et le reste.

## 3. Exporter et remettre les données

Sur le VPS, dans le conteneur du **worker** (lui seul a le compte Cloudinary et les modèles
de prévision) :

```bash
slug=boutique-diallo
umask 077
docker compose -p coges exec worker python -m app.cli export-company \
  --slug "$slug" --output "/tmp/$slug.zip"
docker compose -p coges cp "worker:/tmp/$slug.zip" "./$slug.zip"
docker compose -p coges exec worker rm "/tmp/$slug.zip"
sha256sum "$slug.zip"        # la même empreinte que celle affichée par la commande
```

L'archive contient un CSV par sujet, le logo, les photos et un `LISEZ-MOI.txt`. Ni mot de
passe, ni secret de connexion.

1. L'ouvrir et regarder `LISEZ-MOI.txt` et `ventes.csv`.
2. La remettre au gérant par un lien **privé et qui expire**, ou en main propre. Elle
   contient les noms, téléphones et dettes de ses clients : jamais dans un groupe.
3. Attendre qu'il écrive l'avoir **reçue et ouverte**.
4. Supprimer ensuite les copies du VPS et du poste.

L'export est inscrit au journal de la plateforme avec son empreinte. Il vaut **30 jours**,
et ne vaut plus si la boutique a été rouverte entre-temps : recommencer cette étape.

## 4. Effacer

D'abord l'essai à blanc. Il fait tout le travail puis annule : il compte exactement ce qui
partirait.

```bash
docker compose -p coges exec worker python -m app.cli erase-company --slug "$slug"
```

**Relire le nom de la boutique**, comparer l'empreinte à celle de l'archive remise, puis :

```bash
docker compose -p coges exec worker python -m app.cli erase-company --slug "$slug" --confirm \
  | tee "effacement-$slug.txt"
```

| La commande dit | Que faire |
|---|---|
| « n'est pas en pause » | Étape 2 : arrêter l'abonnement. |
| « Aucun export… » | Étape 3 : jamais fait, plus de 30 jours, ou boutique rouverte depuis. |
| « Cloudinary injoignable… rien n'est effacé en base » | Relancer la même commande plus tard. Des photos peuvent déjà être parties, c'est sans conséquence. |
| « le compte Cloudinary manque ici » | Lancée hors du conteneur `worker`. |
| « Entreprise introuvable » | Faute de frappe, ou déjà effacée. |

## 5. Garder la preuve

1. **Registre des effacements** (hors de CoGes) : date, **identifiant** affiché (« Identifiant »,
   un UUID), numéro de la ligne du journal, empreinte de l'archive, date de la demande. Pas
   de nom : le registre ne doit pas recréer ce qui vient d'être effacé.
2. Dans l'administration, **Journal** : « Les données de … ont été exportées », puis « Une
   boutique a été effacée à la demande du client ».
3. Garder la **demande écrite** et la réponse du client, à part, avec un accès restreint :
   c'est la preuve que l'effacement était voulu.
4. Supprimer `effacement-<slug>.txt` du VPS une fois le registre rempli.
5. Écrire au client :

   > Les données de votre boutique ont été effacées le …. Des copies chiffrées restent dans
   > nos sauvegardes ; elles s'effacent seules, au plus tard dans 13 mois, et ne servent
   > qu'à réparer une panne. Si nous devions en restaurer une, vos données seraient
   > effacées à nouveau.

## Ce qui reste, et combien de temps

| Où | Quoi | Combien de temps |
|---|---|---|
| Base | La fiche de la boutique, anonyme (« Boutique effacée ») ; l'abonnement et les montants payés à CoGes, sans leurs notes | Sans limite : ce sont les recettes de CoGes |
| Base | Le journal de la plateforme : dates et actions, sans nom, motif ni adresse IP ; l'empreinte de l'export et le nombre de lignes effacées par table | Sans limite |
| Sauvegardes chiffrées (Backblaze B2) | **Toutes les données**, telles qu'avant l'effacement | Quotidiennes 7 jours, dimanche 4 semaines, 1er du mois **12 mois**, plus 7 jours de versions masquées : 13 mois au plus |
| Historique de Neon (retour à un instant) | Toutes les données | La fenêtre réglée : Console Neon → projet → *Settings* → *Instant restore* |
| Branches Neon créées à la main | Toutes les données | Jusqu'à leur suppression : en chercher dans *Branches* et les supprimer |
| Images des photos | Copies dans les caches de Cloudinary | Invalidation demandée à la suppression ; quelques heures au plus en général |
| Journaux techniques du VPS, Sentry | Identifiants, sans contenu commercial | Effacés au fur et à mesure |
| Boîtes e-mail et WhatsApp | Les échanges avec le client | À vous de les trier |

On ne retire **pas** une boutique d'une sauvegarde : c'est un fichier chiffré d'un bloc, et
le modifier la rendrait inutilisable.

## Après la restauration d'une sauvegarde

Une sauvegarde d'avant l'effacement **fait revenir la boutique**. Avant de rouvrir le
service sur une base restaurée :

1. Reprendre le registre : chaque effacement plus récent que la sauvegarde.
2. Retrouver chaque boutique par son **identifiant** :
   `SELECT slug, name, status FROM companies WHERE id = '<uuid>'` (Neon, *SQL Editor*).
3. Refaire les étapes 2 à 5. L'archive refaite pour l'occasion n'est pas remise : la
   supprimer. Si une photo manque déjà chez Cloudinary, l'export s'arrête : voir ci-dessous.

**Photos déjà supprimées.** La base restaurée nomme des photos qui n'existent plus, et
`export-company` refuse alors une archive incomplète. Vider d'abord ces références, dans le
*SQL Editor* de Neon, en `coges_owner` :

```sql
BEGIN;
SELECT set_config('app.company_id', '<uuid>', true);
UPDATE products SET photo_public_id = NULL, photo_version = NULL,
       photo_width = NULL, photo_height = NULL
 WHERE company_id = '<uuid>';
COMMIT;
```
