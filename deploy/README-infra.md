# Infrastructure — CoGes

Répartition des composants : Diagramme 2 de
`docs/architecture/pdf/architecture-technique-v1.1.pdf`. Hébergement : **ADR 0083**
(tout sur un VPS sauf la base ; remplace l'ADR 0040). Sécurité et observabilité :
ADR 0042. Guides : `docs/runbooks/vps.md`, `docs/runbooks/deploiement.md`,
`docs/runbooks/workers.md`.

| Composant | Production (VPS) | Préproduction | Fichier |
|---|---|---|---|
| HTTPS, routage `/api/v1` | **Caddy 2.10**, certificats Let's Encrypt | même Caddy, `preprod.<domaine>` | `deploy/vps/Caddyfile` |
| Front Next.js | conteneur `front` (standalone) | projet `coges-preprod`, arrêté par défaut | `frontend/Dockerfile` |
| API FastAPI | conteneur `api` (uvicorn, 2 processus) | idem | `backend/Dockerfile.api` |
| Worker, beat, relais, ML | conteneurs `worker`, `beat`, `relay` | idem | `backend/Dockerfile.worker` |
| Redis 7 | conteneur `redis`, réseau interne, `noeviction` | son propre Redis | `deploy/vps/docker-compose.yml` |
| PostgreSQL 18 | **Neon** offre payante (Francfort, `coges-prod-eu`), `sslmode=require` | branche Neon de préprod | `deploy/postgres/init/01-roles.sql` |
| Images | `ghcr.io/papa-bothie/coges/{front,api,worker,bundle}` (lisibles sans compte, constaté le 2026-11-16) | mêmes images | `.github/workflows/deploy.yml` |
| Migrations Alembic | job « Déployer » de GitHub Actions (`coges_owner`) | idem | `.github/workflows/deploy.yml` |
| Système du VPS | Ubuntu 24.04, ufw, fail2ban, Docker | même machine | `deploy/vps/bootstrap.sh` |
| Erreurs | Sentry (offre Developer) | idem | `app/core/observability.py` |

Transition : la préproduction historique (API et front sur Vercel, workers sur le poste,
`deploy/docker-compose.worker.yml`) reste en place jusqu'à l'ouverture du VPS ; plus aucun
workflow ne déploie sur Vercel. Le propriétaire supprime les projets Vercel une fois la
production stable.

Aucun service payant n'est ouvert sans accord explicite.

## Installation sur site (ADR 0124)

Tout CoGes sur le PC d'un client, base comprise, sur `http://localhost` : un assemblage
**à part**, qui ne modifie aucun fichier du VPS. Guide : `docs/runbooks/sur-site.md` ; lots :
`docs/prompt-sur-site/README.md`.

| Composant | Sur site | Fichier |
|---|---|---|
| Entrée | Caddy, `http://localhost`, port publié sur `127.0.0.1` seulement, HTTPS automatique coupé | `deploy/onprem/Caddyfile` |
| Application | les images `front`, `api`, `worker` de la production, au registre public | `deploy/onprem/docker-compose.yml` |
| PostgreSQL 18 | conteneur `postgres:18.7-alpine`, volume nommé, aucun port publié, tri intégré `C.UTF-8` | `deploy/onprem/postgres-init/01-roles.sql` |
| Redis 7 | conteneur, `noeviction`, 128 Mo | `deploy/onprem/docker-compose.yml` |
| Réseau | interne, sans sortie ; Caddy seul sur un second réseau | idem |
| Migrations | service ponctuel `migrate` (profil `tools`), seul à recevoir le DSN de `coges_owner` | idem |
| Réglages | `coges.env` hors du dossier du programme, contrôlé par `check_onprem_env.py` | `deploy/onprem/coges.env.example` |
| Vérification | workflow « Sur site », `deploy/onprem-ci/verifier.sh` | `.github/workflows/onprem.yml` |

Le DSN propriétaire sur le poste est une exception au garde-fou 2 de l'ADR 0042, limitée
au sur site. `postgres-init/01-roles.sql` suit `deploy/postgres/init/01-roles.sql` : un
rôle ajouté à l'un s'ajoute à l'autre (test de parité). Les branches `feat/sur-site-*` ne
modifient aucun chemin protégé (`deploy/onprem/check_protected_paths.py`).

## Développement local

```bash
cp .env.example .env     # puis remplacer les valeurs
make up                  # PostgreSQL 18 + Redis 7, avec healthchecks
make migrate             # migrations, rôle propriétaire
make api                 # http://localhost:8000/api/v1/health
```

Le PostgreSQL local suit la version majeure de la production Neon (18, ADR 0095), dans
le volume `coges_pgdata18` monté sur `/var/lib/postgresql` (l'image 18 n'utilise plus
`…/data`). **Poste créé avant ce changement** (volume 16 `coges_pgdata`, que l'image 18 ne
sait pas ouvrir) : au choix

```bash
make db-upgrade-18       # recopie la base 16 dans le volume 18 (pg_dumpall), vérifie
                         # chaque table ligne à ligne ; l'ancien volume est GARDÉ
# ou repartir de zéro :
make up && make migrate && make seed-demo
```

`make db-upgrade-18` arrête le conteneur 16, le relance à part sur l'ancien volume, copie
tout (rôles, bases `coges`, `coges_test`, `coges_e2e`) dans le nouveau, rend à chaque
extension son propriétaire (que `pg_dumpall` ne transmet pas), compare, puis `make up`.
Un poste copié avant ce correctif (extensions à `postgres`, `DROP EXTENSION` refusé au
downgrade des tests) se répare base par base (`coges`, `coges_test`, `coges_e2e`) :
`docker compose exec -T postgres psql -U postgres -d <base> -c "UPDATE pg_extension SET
extowner = 'coges_owner'::regrole WHERE extname <> 'plpgsql'"`. Il refuse si le volume 18 contient déjà des données (un `make up` lancé avant) :
`docker compose down && docker volume rm coges_coges_pgdata18`, puis relancer. L'ancien
volume ne se supprime qu'à la main, une fois sûr : `docker volume rm coges_coges_pgdata`.

Si un PostgreSQL ou un Redis tourne déjà sur la machine, `make up` échoue sur
`address already in use` : changer `POSTGRES_PORT` / `REDIS_PORT` dans `.env` et
reporter le nouveau port dans les DSN.

`deploy/postgres/init/01-roles.sql` ne s'exécute qu'à la **création du volume**. Après un
changement de ce fichier : `docker compose down -v && make up`.

## Rôles PostgreSQL

| Rôle | Connexion | Usage | Privilèges |
|---|---|---|---|
| `coges_owner` | oui | **migrations uniquement** (job de déploiement) | propriétaire du schéma ; membre `WITH INHERIT FALSE` de `coges_auth` et `coges_bus` |
| `coges_app` | oui | API et workers | SELECT/INSERT/UPDATE ; DELETE sur quatre tables seulement ; ni superuser ni BYPASSRLS |
| `coges_relay` | oui | relais de l'outbox | aucun privilège de table ; EXECUTE sur les fonctions du bus |
| `coges_analytics` | oui | agrégats et ML (worker) | seul DELETE : projections reconstruisibles |
| `coges_auth` | **non** | propriétaire d'`auth_lookup` | BYPASSRLS |
| `coges_bus` | **non** | propriétaire des fonctions du relais | BYPASSRLS |
| `coges_ops` | **non** | propriétaire des fonctions de surveillance (ADR 0077) | BYPASSRLS ; n'atteint que `job_runs` |
| `coges_app_platform` | oui | administration de la plateforme, `/api/v1/platform/*` (ADR 0089) | NOBYPASSRLS ; SELECT colonne par colonne sur les métadonnées d'entreprise, UPDATE de `companies.status` ; **aucune** table commerciale |

### `coges_owner` et son risque résiduel

`coges_owner` est membre de `coges_auth` et de `coges_bus`, deux rôles `BYPASSRLS`, pour
que les migrations 0002 et 0010 puissent leur transférer la propriété de fonctions. Un
changement de rôle explicite (`SET ROLE`) lui ouvrirait donc toutes les entreprises.
L'appartenance est **conservée** (décision de la phase 10) ; trois garde-fous la bornent :

1. **Refus au démarrage** (`app/core/role_guard.py`) : tout engine applicatif vérifie à sa
   première connexion que l'utilisateur n'est ni `coges_owner` ni `BYPASSRLS`. Le worker,
   beat et le relais le vérifient avant de consommer quoi que ce soit ; l'API refuse sa
   première requête. Testé par `tests/integration/test_runtime_role_guard.py`.
2. **DSN confiné** : `NEON_OWNER_DSN` n'existe que dans l'environnement GitHub du job de
   migration. `deploy/scripts/check_runtime_env.py` échoue s'il trouve une variable
   `COGES_DATABASE_URL_OWNER`, ou un DSN `coges_owner`, dans les variables Vercel ou dans
   `docker-compose.worker.yml` ; il tourne en CI et avant chaque déploiement.
3. **Surface nommée** : T36 vérifie qu'aucun rôle **connectable** n'a `BYPASSRLS`, que
   `coges_app` n'est pas membre de `coges_auth`, et quelles tables `coges_bus` atteint.

Risque résiduel accepté : quiconque détient le mot de passe de `coges_owner` peut lire
toutes les entreprises. Ce mot de passe se traite donc comme celui d'un administrateur :
secret GitHub d'environnement, jamais sur un poste, rotation à chaque départ d'une personne
qui y a eu accès (`ALTER ROLE coges_owner PASSWORD …` en `neondb_owner`, puis mise à jour
du secret).

## Neon (PostgreSQL)

- **Deux DSN par rôle** : l'hôte `…-pooler…` (PgBouncer en **mode transaction**) pour
  l'API et les workers, avec `COGES_DB_POOLER=transaction` : pool local désactivé
  (`NullPool`) et requêtes préparées côté serveur coupées (`prepare_threshold=None`),
  sans quoi psycopg 3 réutiliserait une requête préparée sur une autre connexion
  physique. L'hôte **direct** (sans `-pooler`) sert seulement aux migrations.
- **Projet de préproduction** : `CoGes-preprod` (`divine-forest-38221389`), PostgreSQL 16,
  `aws-eu-central-1`, branche par défaut `production`. Lien local et politique `neon.ts`
  dans `deploy/neon/` : les commandes `neon` se lancent depuis ce dossier, **toujours avec
  `--no-env-pull`** (sinon la CLI écrit le DSN de `neondb_owner`, BYPASSRLS, dans un `.env`).
- **Amorçage** (fait le 2026-09-26, une fois par projet) : `01-roles.sql` joué en
  `neondb_owner` crée les six rôles ; Neon accepte `NOLOGIN BYPASSRLS`. En PostgreSQL 16,
  `neondb_owner` ne peut pas créer une base appartenant à `coges_owner` sans en être
  membre : la base `coges` se crée donc sous une appartenance **temporaire**
  (`GRANT coges_owner TO neondb_owner WITH INHERIT FALSE, SET TRUE`, `CREATE DATABASE coges
  OWNER coges_owner`, droits du schéma `public` sous `SET ROLE coges_owner`, puis
  `REVOKE coges_owner FROM neondb_owner`). Il ne reste que la délégation d'administration
  automatique, sans `SET` ni `INHERIT`. Pas de `coges_test` sur Neon : les tests tournent
  en local et en CI.
- **Mots de passe** : générés par `openssl rand -hex 24`, jamais affichés. Les trois DSN
  d'exécution sont dans `deploy/.env.preprod` (mode 600, ignoré), **entre guillemets** —
  ils contiennent `&`, et un fichier non protégé chargé par `source` lance chaque ligne en
  tâche de fond et affiche le DSN. Le DSN propriétaire (hôte direct) attend dans
  `deploy/neon/owner-dsn.secret` d'être déposé dans le secret GitHub `NEON_OWNER_DSN`,
  puis détruit (`shred -u`).
- **Préproduction, offre gratuite** : la base s'endort après 5 min d'inactivité ; le
  quota est de 100 CU-heures par mois. Pour laisser la base dormir, le relais espace ses
  passages quand l'outbox est vide, jusqu'à **10 min**
  (`COGES_OUTBOX_IDLE_MAX_SECONDS=600`), puis revient à 1 s dès qu'un événement passe.
  Beat ne planifie que des tâches nocturnes. Conséquence acceptée : après une période
  calme, le premier événement peut attendre jusqu'à 10 min avant d'atteindre les
  agrégats et les alertes.
- **Production, offre Launch** : mise en veille **désactivée**, `COGES_OUTBOX_IDLE_MAX_SECONDS=1`.
- **Sauvegardes** : Neon conserve l'historique pour le PITR, avec une fenêtre qui dépend
  de l'offre (courte en gratuit, 7 jours en Launch). Pas de sauvegarde logique séparée en
  préproduction.

## Redis Cloud

Une base par environnement, à Francfort comme Neon. **Production : TLS obligatoire**
(`rediss://default:<mot-de-passe>@<hôte>:<port>/0`), donc une offre qui le propose.
**Préproduction : sans TLS**, écart accepté le 2026-09-26 (ADR 0040) — l'offre gratuite ne le
propose pas ; mot de passe, messages Celery et cache y passent en clair, ce qui n'est
tolérable qu'avec des données de démonstration. Valeur à coller **seule** et entre
guillemets (`COGES_REDIS_URL="redis://…/0"`), pas la commande `redis-cli -u …` de la console.
Elle porte la file Celery, le cache court du tableau de bord et les compteurs de
limitation de débit. Une panne de Redis ne bloque ni une vente ni un paiement : l'outbox
retient les événements, le cache recalcule, la limitation de débit se désactive.

## Zone B en préproduction : le poste local

```bash
cp deploy/.env.preprod.example deploy/.env.preprod   # puis remplir (fichier ignoré par git)
docker compose --env-file deploy/.env.preprod -f deploy/docker-compose.worker.yml up -d --build
docker compose --env-file deploy/.env.preprod -f deploy/docker-compose.worker.yml logs -f relay
```

**Le relais et le worker de cette zone doivent tourner.** Sans eux, le CA du jour reste
juste (calculé en direct, ADR 0061), mais les jours passés du tableau de bord, la courbe,
les analyses, les alertes et les conseils prennent du retard ; au-delà de deux minutes
d'attente dans l'outbox, le tableau de bord du gérant affiche « Certains chiffres se
mettent à jour, patientez une minute. »

Machine éteinte : les événements s'accumulent dans `business_events` et partent au
redémarrage (au moins une fois, T40) ; les exports restent `pending`, et le balayage
nocturne les renfile. L'API sur Vercel continue de servir.

## Surveillance des workers (ADR 0077)

Objectif : savoir en moins de 10 minutes qu'un worker, beat ou le relais est tombé ou
bloqué, ou qu'une tâche de nuit n'a pas tourné. Quoi faire de chaque alerte :
**`docs/runbooks/workers.md`**.

| Signal | Où | Délai de détection |
|---|---|---|
| Battement Redis `coges:heartbeat:<composant>:<hôte>`, toutes les 30 s | healthcheck Docker → `autoheal` relance le conteneur | ≈ 4 min (3 × 60 s) |
| Passage du relais de plus de 5 min | le relais s'arrête (exit 1), `restart` le relance | 5 min |
| `GET /api/v1/system/workers` (jeton `COGES_OPS_TOKEN`), `make ops-status` | 503 + liste `problems` | à la demande |
| Pings « homme mort » (`COGES_JOB_PING_URLS`) | Healthchecks.io ou Sentry Crons | délai de grâce du check |
| Tâche en échec | Sentry, étiquettes `component`, `job`, `company_id` | immédiat |
| `GET /api/v1/health/ready` (public) : PostgreSQL et Redis | sonde externe, 503 si l'un ne répond pas (ADR 0081) ; sur Neon gratuit, chaque appel réveille la base | intervalle de la sonde |

**Aucun service payant n'est ouvert sans accord** : les comptes se créent à la main, puis
leurs URL passent par les variables ci-dessous.

### Rôle `coges_ops` (révision 0021)

Rôle de cluster : il ne naît pas d'une migration. **Avant** la migration 0021 sur un
cluster existant (Neon préprod, puis prod), en `neondb_owner` :

```sql
CREATE ROLE coges_ops NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT coges_ops TO coges_owner WITH INHERIT FALSE;
```

**Préproduction : fait le 2026-10-15** (projet `CoGes-preprod`, base alors en 0020).
Production : à faire à son ouverture.

En local, sans recréer le volume : même commande par
`docker compose exec -T postgres psql -U postgres`. Un cluster neuf l'a déjà par
`01-roles.sql`.

### Pings « homme mort » (Healthchecks.io, offre gratuite)

Un check par tâche ; l'URL `https://hc-ping.com/<uuid>` reçoit `GET` au succès et
`GET …/fail` à l'échec. Le service alerte quand un ping attendu n'arrive pas.

| Tâche (clé du JSON) | Période | Délai de grâce |
|---|---|---|
| `system.beat_tick` | 5 min | 10 min |
| `reconcile.ensure_audit_partitions`, `system.purge_job_runs`, `reconcile.purge_idempotency_keys`, `exports.sweep_all`, `reconcile.rebuild_stock_all`, `reconcile.rebuild_recent_facts_all`, `ml_features.compute_all`, `ml_infer.infer_all`, `notifications.scan_due_debts_all` | 1 jour (cron `beat.py`, UTC) | 2 h |
| `ml_train.train_all`, `reconcile.check_revenue_all` | 7 jours | 6 h |

Un échec d'entreprise pingue `/fail` au nom de l'éventail. Le succès part à la fin de
l'éventail. **Sentry Crons** (inclus dans l'offre Sentry) : mettre `{status}` dans l'URL de
check-in (`…/cron/<slug>/<clé>/?status={status}`), remplacé par `ok` ou `error`.

### Règles d'alerte Sentry à créer

L'intégration Celery est active sur le worker et beat ; chaque événement porte `component`
(`api`, `worker`, `beat`, `relay`), et pour une tâche `job` et, s'il y a lieu, `company_id`
(un identifiant, jamais un nom). Une tâche relancée par `self.retry` ne remonte qu'une
fois ses tentatives épuisées.

1. **Nouvelle erreur en zone B** : *Issue alert*, « A new issue is created », filtre
   `component` dans `worker, beat, relay` → e-mail (ou Slack) immédiat.
2. **Tâches qui échouent en série** : *Issue alert*, « The issue is seen more than 3 times
   in 1 hour », filtre `component:worker` → e-mail.
3. **Relais arrêté par son chien de garde** : *Issue alert* sur le message
   « Passage du relais bloqué », filtre `component:relay` → e-mail immédiat.
4. Si Sentry Crons est choisi à la place de Healthchecks.io : un moniteur par tâche avec
   les périodes et délais de grâce du tableau ci-dessus.

### Ce qui ne doit pas réveiller Neon

Les battements, le tic de beat et les pings passent par Redis ou HTTP, jamais par la base.
`/system/workers` lit la base (outbox, `job_runs`) : en préproduction, ne pas le faire
sonder plus d'une fois par heure par un service externe, sans quoi la base ne s'endort
plus (100 CU-heures par mois). Les pings couvrent le reste.

### Redis : `maxmemory-policy noeviction`

Une politique d'éviction effacerait des tâches en attente quand Redis est plein. Le
worker **refuse de démarrer en production** sans `noeviction` (lu par `INFO memory`) et
avertit seulement en local et en préproduction. Redis Cloud : *Database* → *Configuration*
→ *Data eviction policy* → `noeviction`.

## Administration de la plateforme (ADR 0089)

| Élément | Valeur |
|---|---|
| Application | `frontend-admin/` (Next.js à part), image `ghcr.io/…/admin`, service `admin` du compose (192 Mo) |
| Adresse | `admin.<COGES_DOMAIN>` (pile de production seulement). Porte `COGES_ADMIN_GATE` (ADR 0104, 0105) : `mfa` = enregistrement A « DNS only » vers le VPS, 443 sans filtre d'adresse, double authentification obligatoire (défaut du lancement, `COGES_MFA_ENCRYPTION_KEY` exigée) ; `cloudflare` = route d'un tunnel Cloudflare (CNAME créé par Cloudflare, aucun port public) ; `ip` = enregistrement A « DNS only » vers le VPS ; `ssh` = secours sur `127.0.0.1:8082` du VPS |
| Cloudflare Access (ADR 0104) | Zero Trust Free : application *Self-hosted* `admin.<COGES_DOMAIN>`, règle par e-mail, session 24 h ; `COGES_ACCESS_TEAM_DOMAIN` (`<équipe>.cloudflareaccess.com`) et `COGES_ACCESS_AUD` (API : jeton `Cf-Access-Jwt-Assertion` exigé, 403 `access_required`) ; `COGES_CLOUDFLARE_TUNNEL_TOKEN` (conteneur `cloudflared`, profil `tunnel`, secret). Guide : `deploy/vps/cloudflare-access.md` |
| Filtre d'adresses | `COGES_ADMIN_ALLOWED_IPS` (IP ou CIDR séparées par des espaces) : obligatoire en mode `ip` (403 sinon) ; filet facultatif en mode `cloudflare`, sur l'adresse réelle (`CF-Connecting-IP`) ; ajout d'une adresse : `docs/runbooks/vps.md` |
| API | `/api/v1/platform/*`, servi **seulement** sur `admin.` ; 404 sur le domaine commerçant |
| Base | rôle `coges_app_platform`, DSN `COGES_DATABASE_URL_PLATFORM` (API) |
| E-mails | `COGES_SMTP_HOST`, `_PORT`, `_USERNAME`, `_PASSWORD`, `_FROM` (worker ; `COGES_SMTP_HOST` aussi pour l'API, qui sait ainsi si une invitation part par e-mail) ; `COGES_PLATFORM_ALERT_EMAIL` reçoit les échecs de connexion répétés ; sans hôte, aucun envoi et le lien d'invitation est montré une fois dans l'administration |
| Liens d'invitation | `COGES_ADMIN_URL` (API et worker), posée par le compose à `https://admin.<COGES_DOMAIN>` ; `http://localhost:3200` par défaut en local (ADR 0094) |

**Deux accès, deux usages.** `COGES_OPS_TOKEN` reste la voie **machine à machine**
(`make ops-status`, sonde, futur script) : un jeton unique, sans personne derrière, qui
n'ouvre que `GET /system/workers`. Les comptes `platform_users` sont la voie **humaine**,
pour l'interface : nominatifs, profil `administrator` ou `support`, journal
`platform_audit_logs`. On ne remplace pas l'un par l'autre.

### Rôle `coges_app_platform` (révision 0026)

Rôle de cluster, **avant** la migration 0026 sur Neon (préprod, puis prod), en
`neondb_owner` :

```bash
psql "$NEONDB_OWNER_DSN" -v platform_password="$(openssl rand -hex 24)" \
     -f deploy/sql/create_platform_role.sql
```

Puis `COGES_DATABASE_URL_PLATFORM=postgresql+psycopg://coges_app_platform:<mot de passe>@<hôte du pooler>/<base>?sslmode=require`
dans `/etc/coges/coges.env` (et `preprod.env`). En local, sans recréer le volume :

```bash
docker compose exec -T postgres psql -U postgres \
  -c "CREATE ROLE coges_app_platform LOGIN NOBYPASSRLS PASSWORD 'change-me-platform'"
for db in coges coges_test coges_e2e; do
  docker compose exec -T postgres psql -U postgres -d $db -c "GRANT USAGE ON SCHEMA public TO coges_app_platform"
done
```

et les lignes `COGES_PLATFORM_PASSWORD`, `COGES_DATABASE_URL_PLATFORM`,
`COGES_TEST_DATABASE_URL_PLATFORM` de `.env.example` dans `.env`. Premier compte :
`make create-platform-user EMAIL=… NAME="…" ROLE=administrator`.

## Connexion : freinage et mode dégradé (ADR 0078)

Le freinage par compte (`rl:acct:{sha256(slug|identifiant)}`) et le plafond de connexion
par IP vivent dans Redis. **Si Redis manque**, `/auth/login` (et lui seul) passe sur un
compteur **en mémoire du processus** (10 000 clés au plus, les plus anciennes évincées) ;
les autres routes perdent leur limite, comme avant. L'incident est journalisé et envoyé à
Sentry (« limitation de connexion en mode dégradé », une fois par minute au plus).

Sur Vercel, chaque instance de la fonction a sa propre mémoire, et une instance froide
repart de zéro : c'est un **frein dégradé, pas une garantie**. Une panne de Redis en
production se répare, elle ne s'attend pas. L'alerte « Plusieurs tentatives de connexion
échouées » passe par une tâche du worker : sans Redis, elle se perd (le freinage tient).

## Secrets par environnement

> Tableau de la préproduction **Vercel** actuelle, valable jusqu'à l'ouverture du VPS.
> Sur le VPS, voir « Secrets et variables du VPS » ci-dessous (ADR 0083).

| Où | Variable | Préproduction | Production |
|---|---|---|---|
| Vercel (API) | `COGES_ENV` | `staging` | `production` |
| | `COGES_DATABASE_URL_APP` | DSN `coges_app`, hôte **pooler** | idem, projet Launch |
| | `COGES_DB_POOLER` | `transaction` | `transaction` |
| | `COGES_REDIS_URL`, `COGES_JWT_SECRET`, `COGES_SENTRY_DSN` | propres à la préprod | propres à la prod |
| | `COGES_CORS_ORIGINS` | domaine du frontend de préprod | domaine de prod |
| | `COGES_TRUST_PROXY_HEADERS` | `true` | `true` |
| | `COGES_OPS_TOKEN` | `openssl rand -hex 32` | idem, distinct |
| | `COGES_OPS_OUTBOX_MAX_LAG_SECONDS` | `900` | `600` |
| | `COGES_TEMP_PASSWORD_TTL_HOURS` (ADR 0078) | `48` (défaut, à ne poser que pour changer) | `48` |
| | `COGES_LOGIN_THROTTLE_*` (ADR 0078) | défauts : 5 échecs / 15 min, 30 min au plus, alerte au 10e | idem |
| Poste / hôte workers | `COGES_DATABASE_URL_APP`, `…_RELAY`, `…_ANALYTICS` | hôte pooler | idem |
| | `COGES_OUTBOX_IDLE_MAX_SECONDS` | `600` | `1` |
| | `COGES_JOB_PING_URLS` | JSON des URL de Healthchecks.io (facultatif) | idem |
| GitHub, environnement `preprod` / `production` | `NEON_OWNER_DSN` | DSN `coges_owner`, hôte **direct** | idem |
| | `VERCEL_TOKEN`, `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` (`VERCEL_TEAM_ID`) | projet Hobby | projet Pro |
| | `SMOKE_SLUG`, `SMOKE_EMAIL`, `SMOKE_PASSWORD` | entreprise de fumée | idem |
| | `VERCEL_AUTOMATION_BYPASS_SECRET` | pour les préversions protégées | — |
| GitHub, variable d'environnement | `COGES_PUBLIC_URL` | `https://coges-api.vercel.app` (cible du test de fumée) | domaine de prod |

Jamais de `COGES_DATABASE_URL_OWNER` dans Vercel ni chez les workers (garde-fou 2).
L'approbation obligatoire sur l'environnement GitHub `production` n'existe pas pour un dépôt
privé en offre gratuite (refusée par GitHub le 2026-09-26). Garde-fou en attendant : un
déploiement de production ne part que d'un lancement manuel du workflow (cible
`production`), et cet environnement n'a aucun secret tant que la production n'est pas
ouverte. À activer avec une offre GitHub qui le permet.

### Rotation de la clé JWT

`COGES_JWT_SECRET` signe les jetons d'accès (15 min) ; les jetons de rafraîchissement sont
des valeurs aléatoires hachées en base (`auth_sessions`), indépendantes de la clé.

1. Générer une clé : `openssl rand -hex 32`.
2. La remplacer dans Vercel (et chez les workers, qui la lisent pour la configuration),
   puis redéployer.
3. Effet : chaque jeton d'accès en cours est refusé (401). Le frontend rafraîchit alors
   sa session avec le cookie de rafraîchissement, que la rotation n'invalide pas : aucune
   reconnexion n'est demandée. Pour **forcer** la reconnexion de tous (fuite supposée),
   révoquer aussi les sessions : `UPDATE auth_sessions SET revoked_at = now() WHERE revoked_at IS NULL`,
   entreprise par entreprise, sous le contexte tenant.

## Déploiement

Tout est décrit dans `docs/runbooks/deploiement.md`. En bref (ADR 0083) :

1. la **CI** tourne sur chaque push et chaque PR (lint, tests, T1–T40, fuites, analyses de
   sécurité, et le job `vps` : shellcheck, Caddyfile, compose, cinq images sans push) ;
2. le workflow **« Déployer »** part d'un tag `vX.Y.Z` (préprod) ou à la main (préprod ou
   production) : CI, images poussées sur ghcr.io, `alembic upgrade head` sous
   `coges_owner` depuis le job, puis `deploy.sh` sur le VPS par une clé SSH bridée, test de
   fumée (`deploy/scripts/smoke.py` : `/health/ready`, `/login`, connexion, tableau de
   bord) et retour automatique à la version précédente en cas d'échec ;
3. sans clé de déploiement, le workflow s'arrête après les migrations et affiche la
   commande à lancer sur le VPS.

Une migration reste compatible avec la version précédente du code (on ajoute d'abord, on
supprime à la version suivante) : un retour arrière ne touche jamais la base.

### Secrets et variables du VPS (ADR 0083)

| Où | Nom | Contenu |
|---|---|---|
| VPS, `/etc/coges/coges.env` (root:deploy, 0640) | modèle `deploy/vps/coges.env.example` | `COGES_DOMAIN`, `COGES_ACME_EMAIL`, DSN Neon d'exécution (`sslmode=require`, dont `COGES_DATABASE_URL_PLATFORM`), `COGES_REDIS_PASSWORD`, `COGES_JWT_SECRET`, `COGES_OPS_TOKEN`, `COGES_SENTRY_DSN`, `COGES_JOB_PING_URLS`, `COGES_ADMIN_GATE`, `COGES_ACCESS_TEAM_DOMAIN`, `COGES_ACCESS_AUD`, `COGES_CLOUDFLARE_TUNNEL_TOKEN`, `COGES_ADMIN_ALLOWED_IPS`, `COGES_PLATFORM_ALERT_EMAIL`, `COGES_SMTP_*` |
| VPS, `/etc/coges/preprod.env` | même modèle | valeurs de la préprod (branche Neon de préprod) |
| VPS, `/etc/coges/ghcr-user`, `ghcr-token` | jeton GitHub **`read:packages` seulement** | lecture des images |
| GitHub, environnements `preprod` / `production` | secrets `NEON_OWNER_DSN`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`, `SMOKE_SLUG`, `SMOKE_EMAIL`, `SMOKE_PASSWORD` | voir `docs/runbooks/deploiement.md` |
| GitHub, variables d'environnement | `DEPLOY_HOST`, `DEPLOY_PORT`, `COGES_PUBLIC_URL` | adresse SSH du VPS, `https://<domaine>` |

`check_runtime_env.py --require-vps` refuse un fichier de secrets qui contient un DSN
propriétaire, un DSN sans `sslmode=require`, un Redis externe, un domaine avec schéma,
des secrets de moins de 32 caractères ou, en production, une administration sans
protection (ADR 0104) : en mode `cloudflare`, domaine d'équipe, AUD ou jeton du tunnel
absents ou mal formés ; en mode `ip`, une liste `COGES_ADMIN_ALLOWED_IPS` vide ; hors
`cloudflare`, des variables Access encore posées ; partout, une liste illisible ou ouverte
à tous. `deploy.sh` le lance avant chaque démarrage.

### Registre d'images (ADR 0083, 0087)

Une version pèse ≈ 490 Mo compressés (worker ≈ 320 Mo, API ≈ 95 Mo ; Pillow et ReportLab du
groupe 2, ADR 0111 et 0113, y comptent pour ≈ 31 Mo, mesuré par `docker save | gzip`). Les
paquets sont **publics** : leur stockage est gratuit et le quota de 500 Mo des paquets privés
ne s'applique pas (ADR 0131, qui amende 0087 ; s'ils redevenaient privés, revoir le nombre de
versions gardées).

| Gardée | Comment on la reconnaît |
|---|---|
| celle qui tourne en production | étiquette **`production`**, posée par le job `deploy` après la fumée de production, ou par le workflow **« Marquer la production »** après un déploiement à la main (ADR 0159) |
| la précédente (retour arrière, reconstruction du VPS) | étiquette **`production-previous`**, déplacée au même moment |
| celles des PC sur site | étiquette ou digest cité par `deploy/onprem/canal/stable.json` ou `test.json` **sur `main`** |
| les trois plus hautes `vX.Y.Z` | ordre des numéros, pas des dates (installation et retour arrière sur site, préproduction) |
| les trois derniers SHA | les plus récentes des versions sans étiquette `vX.Y.Z` (ADR 0159) |

Tout le reste est supprimé par le job `cleanup` (`deploy/scripts/registry_cleanup.py`) ;
une version sans étiquette n'est jamais touchée, et un canal illisible arrête le job sans rien
supprimer. Sur le VPS, les mêmes versions se lisent
dans `/opt/coges/state/<pile>.version` (en service) et `<pile>.previous` (précédente),
écrits par `deploy.sh`. Après un `deploy.sh production rollback` lancé à la main, les
étiquettes du registre ne bougent pas : les deux images restent protégées.

Une version `vX.Y.Z` se construit **depuis son étiquette git**, qui doit exister. Si elle
est déjà dans le registre, son image est réutilisée telle quelle quand c'est celle du même
commit (préproduction puis production), et refusée sinon : on ne repousse jamais du code
différent sous une étiquette existante. Un SHA (préproduction) se reconstruit toujours.

### Protections des environnements GitHub (à régler par le propriétaire, ADR 0088)

Les workflows ne lisent les secrets de déploiement et de sauvegarde que depuis `main` ou
une étiquette `v*` (condition `if:` des jobs `migrate`, `deploy`, `backup`, `purge`).
GitHub doit le doubler, dans **Settings → Environments** :

| Environnement | Branches et étiquettes autorisées | Relecteur obligatoire |
|---|---|---|
| `production` | `main`, étiquettes `v*` | **oui** (le propriétaire) |
| `preprod` | `main`, étiquettes `v*` | non |
| `backup` | `main` | non |
| `backup-purge` | `main` | non |

Réglage : « Deployment branches and tags » → « Selected branches and tags » → ajouter
`main` et le motif d'étiquette `v*` ; pour `production`, cocher « Required reviewers ».
Les actions tierces sont figées par condensat (`@<sha> # vN`) : pour les mettre à jour,
résoudre la nouvelle version (`gh api repos/<éditeur>/<action>/commits/<étiquette> --jq
.sha`) et remplacer le condensat ; `tests/unit/test_workflows.py` refuse une étiquette
seule.

### Rôle `coges_billing` et abonnements (révision 0028, ADR 0091)

Rôle de cluster NOLOGIN, **avant** la migration 0028 sur Neon (préprod, puis prod), en
`neondb_owner` — aucun mot de passe, personne ne s'y connecte :

```bash
psql "$NEONDB_OWNER_DSN" -f deploy/sql/create_billing_role.sql
```

Il possède les deux règles d'abonnement posées en trigger (essai Premium de 30 jours à la
création d'une entreprise, plafond d'utilisateurs de l'offre). Le **worker** reçoit
désormais `COGES_DATABASE_URL_PLATFORM` (même valeur que l'API) : la tâche de nuit
`platform.subscriptions_daily` (06 h 30 UTC) suspend les essais échus sous
`coges_app_platform`. Aucune nouvelle variable : la durée d'essai vit dans la fonction
`companies_start_trial()`. En local, sans recréer le volume :

```bash
docker compose exec -T postgres psql -U postgres -c "CREATE ROLE coges_billing NOLOGIN NOBYPASSRLS" \
  -c "GRANT coges_billing TO coges_owner WITH INHERIT FALSE"
# puis, dans chaque base (coges, coges_test, coges_e2e) :
#   GRANT USAGE ON SCHEMA public TO coges_billing;
```

### Accès support encadré (révision 0029, ADR 0092)

Aucun rôle nouveau, aucun prérequis Neon : la révision 0029 crée `support_sessions`, dont
`coges_app` lit cinq colonnes (sa seule entreprise) et que `coges_app_platform` ouvre et
ferme. Le conteneur `admin` reçoit `COGES_MERCHANT_URL=https://<COGES_DOMAIN>` par le
compose (« Voir l'entreprise ») ; rien à ajouter dans `/etc/coges/coges.env`. Le beat
ferme chaque nuit (01 h 30 UTC) les sessions échues restées ouvertes
(`platform.support_sessions_close`). Procédure : `docs/runbooks/acces-support.md`.

### Rôle `coges_eraser` et effacement d'une boutique (révision 0063, ADR 0154)

Rôles de cluster, **avant** la migration 0063 sur Neon, en `neondb_owner`, sur la
**préproduction d'abord, puis la production** (sans eux, la migration s'arrête avant de
rien toucher et nomme ce script). Un seul passage par branche, dans la base `neondb` ;
rien à lancer dans la base de CoGes, où tous les droits, `USAGE` sur `public` compris,
viennent de la migration :

```bash
psql "$NEONDB_OWNER_DSN" -f deploy/sql/create_eraser_role.sql
```

`coges_eraser` (NOLOGIN) possède `erase_company(uuid)`. Le même script crée **`coges_cli`** (LOGIN, NOBYPASSRLS),
seul rôle qui peut l'appeler : ni `coges_app`, ni `coges_app_platform`. Il ne sert qu'à
`suspend-subscription`, `export-company` et `erase-company`. Son DSN,
`COGES_DATABASE_URL_CLI`, est facultatif et ne va que dans le conteneur `worker` : l'API
refuse de démarrer avec, et `check_runtime_env.py` refuse un compose qui le donne ailleurs.
Mot de passe et procédure : `docs/runbooks/effacement-boutique.md`. Absents du sur-site.

En local, `make up` les crée : par `deploy/postgres/init/` sur un volume neuf, par
`deploy/scripts/local_roles.sh` sur un volume existant.

### Rôle `coges_signup` et inscription libre-service (révision 0039, ADR 0118)

Rôle de cluster NOLOGIN, **avant** la migration 0039 sur Neon, en `neondb_owner`, sur la
**préproduction d'abord, puis la production** (sans lui, la migration s'arrête avant de
rien toucher et nomme ce script) :

```bash
psql "$NEONDB_OWNER_DSN" -f deploy/sql/create_signup_role.sql
```

Il possède les neuf fonctions `SECURITY DEFINER` qui lisent et écrivent les demandes
d'inscription, appelées sous `coges_app` (qui n'a aucun droit direct sur ces tables).
pg_dump ne sauvegarde pas les rôles : une restauration sur un projet neuf exige ce script
d'abord (`docs/runbooks/sauvegarde.md`). L'inscription reste **éteinte** tant que
`COGES_SIGNUP_ENABLED` ne vaut pas `true` ; ouverte, elle exige `COGES_SIGNUP_IP_HASH_KEY`
(`openssl rand -hex 32`) et `COGES_PLATFORM_ALERT_EMAIL` (ADR 0135), contrôlées par
`check_runtime_env.py`. Ouvrir ou fermer :
`docs/runbooks/inscriptions.md` ; traiter les demandes : `docs/runbooks/demandes-inscription.md` ;
e-mails (SPF, DKIM, DMARC) : `docs/runbooks/emails.md`. En local, sans recréer le
volume :

```bash
docker compose exec -T postgres psql -U postgres -c "CREATE ROLE coges_signup NOLOGIN NOBYPASSRLS" \
  -c "GRANT coges_signup TO coges_owner WITH INHERIT FALSE"
# puis, dans chaque base (coges, coges_test, coges_e2e) :
#   GRANT USAGE ON SCHEMA public TO coges_signup;
```

## Notifications sur le téléphone (Web Push, ADR 0120)

Facultatives : sans `COGES_VAPID_PUBLIC_KEY`, `COGES_VAPID_PRIVATE_KEY` et
`COGES_VAPID_SUBJECT`, aucun bouton « Activer les notifications », rien ne part. Les trois
ensemble (contrôlé par `check_runtime_env.py`), tirées une fois par
`uv run --directory backend python -m app.cli generate-vapid-keys`, posées dans
`/etc/coges/coges.env` ; `api` et `worker` les reçoivent. La clé privée est un secret ; la
changer désabonne tous les téléphones. Le worker poste chez les services de push des
navigateurs (Google, Mozilla, Apple, Microsoft) par le réseau `jobs`, qui sort déjà sur
Internet. Révision 0041 (`push_subscriptions`), sans rôle nouveau. Guide :
`docs/runbooks/notifications.md`.

## Photos des articles (Cloudinary, ADR 0121)

Facultatives : sans `COGES_CLOUDINARY_CLOUD_NAME`, `COGES_CLOUDINARY_API_KEY` et
`COGES_CLOUDINARY_API_SECRET` (les trois ensemble, `check_runtime_env.py`), la photo est
indisponible, sans erreur. `api` (dépôt) et `worker` (suppression, balayage de nuit à
04 h 45) les reçoivent ; le worker sort par `jobs`, l'API par le réseau `edge`. Le navigateur
lit les images de `https://res.cloudinary.com`, seul hôte ajouté à `img-src`. Révision 0042
(colonnes `photo_*` sur `products`). Les images ne sont **pas** dans la sauvegarde chiffrée.
Guide : `docs/runbooks/photos.md`.

## Sauvegarde externe chiffrée (ADR 0084)

Guide complet : `docs/runbooks/sauvegarde.md`. Chaque nuit à 02 h 15 UTC, GitHub Actions
(`backup.yml`) fait `pg_dump` sous `coges_backup`, chiffre en tube avec `age` (clé
publique seulement) et dépose `coges-AAAA-MM-JJ-HHMM.dump.age` + `.sha256` sur un stockage
objet hors Neon et hors VPS. Purge (`backup-purge.yml`) avec un compte distinct.

| Où | Nom | Contenu |
|---|---|---|
| Neon, chaque cluster, **avant la migration 0023** | `deploy/sql/create_backup_role.sql` | rôle `coges_backup` LOGIN BYPASSRLS, lecture seule |
| GitHub, environnement `backup` | secrets `BACKUP_DATABASE_URL` (coges_backup, `sslmode=require`), `BACKUP_AGE_RECIPIENT` (age1…), `BACKUP_S3_ACCESS_KEY_ID`, `BACKUP_S3_SECRET_ACCESS_KEY` (écriture + liste), `BACKUP_PING_URL` | — |
| | variables `BACKUP_S3_PROVIDER`, `BACKUP_S3_ENDPOINT`, `BACKUP_S3_REGION`, `BACKUP_REMOTE_PATH` | bucket/préfixe |
| GitHub, environnement `backup-purge` | secrets `BACKUP_PURGE_S3_ACCESS_KEY_ID`, `BACKUP_PURGE_S3_SECRET_ACCESS_KEY` (liste + suppression) ; mêmes variables | — |
| Chez le propriétaire seulement | clé PRIVÉE age | gestionnaire de mots de passe + copie hors ligne |

| Sauvegarde | Gardée | Restauration |
|---|---|---|
| Quotidienne (02 h 15 UTC) | 7 jours, toujours | `restore_backup.sh` puis `verify_restore.py` |
| Celle du dimanche | 4 semaines | idem |
| Celle du 1er du mois | 12 mois | idem |
| PITR de Neon | fenêtre de l'offre | console Neon (branche à un instant) |

## Restauration

**Testée en local** par `deploy/scripts/restore-check.sh` (après `make up`) : sauvegarde
`pg_dump` de `coges`, restauration dans une base neuve, puis contrôles — révision Alembic,
nombre de lignes des tables clés, RLS FORCE sur toutes les tables, propriétaire
d'`auth_lookup`, et `coges_app` sans contexte qui ne voit rien.

**Sur Neon (PITR)** :

1. Console Neon → *Branches* → *Create branch* → *Point in time*, à l'instant voulu
   (avant l'incident). La branche est une copie complète, rôles compris.
2. Vérifier la branche : `SOURCE_DB` / connexion vers la branche, puis
   `alembic current` et les contrôles de `restore-check.sh` à la main.
3. Basculer : soit *Restore* de la branche principale sur ce point (Neon garde une
   sauvegarde de l'état remplacé), soit pointer les DSN de Vercel et des workers vers
   la branche, puis redéployer.
4. Rejouer le test de fumée. Les événements de l'outbox postérieurs au point de
   restauration sont perdus avec leurs données : relancer les batchs nocturnes
   (`reconcile.*`) pour réaligner stock et agrégats.

À rejouer une fois ensemble sur la préproduction, puis une fois par trimestre.

## Provisionnement de la préproduction (fait le 2026-09-27)

En ligne : **`https://coges-api.vercel.app`** (Vercel, équipe CipherOne, projet `coges-api`,
Hobby). Premier déploiement vert par le workflow, test de fumée compris, et chaîne
asynchrone vérifiée (outbox → relais → Redis → worker en ~10 s). Écarts rencontrés : ADR 0044.

1. **Neon** : projet `CoGes-preprod`, rôles et base amorcés (section Neon) ; migrations
   jouées par le workflow.
2. **Redis Cloud** : base gratuite, sans TLS (écart préprod, ADR 0040).
3. **Sentry** : DSN dans Vercel et `deploy/.env.preprod`.
4. **Vercel** : `vercel link` depuis `backend/` (lien `.vercel/` ignoré). Variables posées
   **par l'API avec `type: "encrypted"`**, pas par `vercel env add`, qui les rend
   *sensitive* et aveugle le garde-fou 2 (ADR 0044).
5. **GitHub, environnement `preprod`** : secrets `NEON_OWNER_DSN`, `VERCEL_TOKEN`,
   `VERCEL_ORG_ID`, `VERCEL_TEAM_ID`, `VERCEL_PROJECT_ID`, `SMOKE_*` ; variable
   `COGES_PUBLIC_URL`.
6. **Entreprise de fumée** : slug `fumee`, gérant `fumee@example.com`, mot de passe
   aléatoire connu du seul secret `SMOKE_PASSWORD` (le réinitialiser par
   `users.service.change_password` en cas de perte).
7. **Zone B** : `up -d --build` sur le poste (section ci-dessus).

## Frontend de préproduction (fait le 2026-09-29)

Projet Vercel **`coges-web`** (équipe CipherOne, Hobby), lié depuis `frontend/` (lien
`.vercel/` ignoré), configuré par `frontend/vercel.json` (Next.js, `cdg1`, déploiements Git
désactivés). Variable `COGES_API_URL=https://coges-api.vercel.app` (preview et production),
lue **au build** par la réécriture `/api/v1/*` (ADR 0047).

**Depuis le 2026-10-01 (ADR 0058)**, le front se déploie avec l'API à chaque push sur `main`,
par le workflow « Déploiement », en production Vercel du projet : adresse stable et
**publique** **`https://coges-app.vercel.app`** (la connexion CoGes reste exigée). Ce domaine est
attribué au projet `coges-web` ; l'adresse générée `coges-web-cipher-one1.vercel.app` reste
derrière la protection Vercel (seuls les domaines attribués échappent à la protection standard).
Environnement GitHub `preprod` : secret `VERCEL_WEB_PROJECT_ID`, variable
`COGES_WEB_PUBLIC_URL`. Le garde-fou 2 contrôle aussi les variables de `coges-web`.

Piège rencontré au premier déploiement (2026-10-01) : `COGES_API_URL` avait été posée par
`vercel env add`, donc **sensible** ; `vercel pull` sur GitHub la récupère alors sous la forme
`[SENSITIVE]` et `next build` refuse la réécriture (« Invalid rewrite found »). Les préversions
manuelles passaient, car construites sur les serveurs de Vercel. Comme pour l'API (ADR 0044),
la variable est posée **par l'API Vercel avec `type: "encrypted"`** (production et preview).

Préversion manuelle d'une branche, toujours possible :

```bash
cd frontend && vercel deploy --scope cipher-one1
```

Les préversions sont derrière la protection Vercel : ouvrir l'URL dans un navigateur connecté
à un compte de l'équipe, ou `vercel curl <url>/api/v1/health --scope cipher-one1`. Une cible
`preview` du workflow a besoin du secret `VERCEL_WEB_AUTOMATION_BYPASS_SECRET` (jeton de
contournement du projet `coges-web`) pour son test de fumée.
Entreprise de test du front : slug `demo-front`, gérant `gerant@demo-front.example.com`
(créée par `create-company` ; mot de passe transmis hors dépôt).

Piège rencontré : le job de déploiement lit les secrets de l'**environnement** GitHub
`preprod`, qui priment sur ceux du dépôt. Un `VERCEL_TOKEN` se remplace donc par
`gh secret set VERCEL_TOKEN --env preprod`, avec un jeton Vercel de portée **CipherOne**
(un jeton de portée « Personal Account » reçoit `403 invalidToken`).

Reste ouvert : la production (Neon Launch, Vercel Pro, hôte de la zone B), l'environnement
`preview` (`VERCEL_AUTOMATION_BYPASS_SECRET`), et l'exercice de restauration PITR à rejouer
ensemble.
