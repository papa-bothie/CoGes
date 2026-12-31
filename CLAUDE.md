# CLAUDE.md — Règles du projet CoGes

> Lu au début de chaque session. **Il prime sur tes habitudes par défaut.**
> Il ne contient que des règles permanentes : l'avancement et les décisions s'écrivent dans
> `docs/historique/`, le détail dans `docs/` (§ 7). Garde-le sous 40 000 caractères.

## 1. Le projet

CoGes est un **logiciel de gestion pour PME ouest-africaines** (pas un ERP), centré sur le cycle
**vente → stock → argent → décision**. Ce qui n'est pas nécessaire à ce cycle est hors V1.

- **Backend** : monolithe modulaire **FastAPI + SQLAlchemy 2 (synchrone, psycopg 3) + Alembic + PostgreSQL 18** (version majeure de la production Neon, suivie par la CI, le poste et la sauvegarde, ADR 0095).
- **Asynchrone** : outbox transactionnelle `business_events` → relais → **Redis** → **Celery** (Docker).
- **Frontend** : **Next.js (App Router) + TypeScript**, qui n'appelle **que** l'API REST `/api/v1`.
- **Administration de la plateforme** : application à part, `frontend-admin/` (ADR 0089).
- **Déploiement** : tout sur un **VPS** Hetzner en Docker (Caddy, front, API, Redis, worker, beat, relais) ; PostgreSQL chez **Neon** (ADR 0083).
- **Sur site** : une installation autonome sur le PC d'un client, `deploy/onprem/` (ADR 0124).
- **Multi-tenant** : isolation par `company_id` avec **3 barrières** (FK composites, repository, RLS FORCE).
- **Langue** : interface en **français**, code et schéma en **anglais**, devise par défaut **XOF (FCFA)**.

## 2. Sources de vérité (dans cet ordre)

1. `docs/architecture/pdf/modele-donnees-v1.1.pdf` — **Modèle de données V1.1** (fait autorité)
2. `docs/architecture/pdf/architecture-technique-v1.1.pdf` — **Architecture technique V1.1**
3. Ce fichier `CLAUDE.md`
4. `docs/decisions/` — décisions prises en cours de projet (ADR)
5. Le code existant

- Les PDF ont des extraits texte découpés dans `docs/architecture/*.txt`.
- **Commence toujours par `docs/architecture/README.md`** : il donne les numéros de ligne de chaque section.
- Lis seulement les sections utiles (offset/limit), pas les fichiers entiers.
- Si le code contredit l'architecture, c'est le code qui a tort, sauf si une décision de `docs/decisions/` dit le contraire.

## 3. Protocole de travail — OBLIGATOIRE

1. **Une phase à la fois.** Les prompts sont dans `docs/prompts/`. Ne commence jamais une phase dont les prérequis (`docs/historique/avancement.md`) ne sont pas terminés.
2. **Décider avec l'utilisateur, pas à sa place.** À chaque moment de décision (choix de bibliothèque, ambiguïté ou trou dans l'architecture, compromis, écart par rapport aux documents, nommage structurant, suppression de code), **arrête-toi et pose la question avec l'outil `AskUserQuestion`** avant de continuer :
   - 1 à 4 questions par appel, 2 à 4 options chacune ;
   - l'option recommandée en premier, suffixée « (Recommandé) » ;
   - pour chaque option, une phrase qui explique la conséquence ;
   - les questions d'une même phase regroupées dans un seul appel au début, les imprévues au moment où elles surgissent ;
   - **pas** de question sur ce que l'architecture tranche déjà : applique-la.
3. **Planifier avant de coder.** Après les réponses, présente un plan court (fichiers, migrations, endpoints, tests) et attends le feu vert.
4. **Tester d'abord ce qui protège.** Les tests d'intégrité T1-T40 (§ 10 du modèle) attaquent la **base directement**. Un test qui ne passe que parce que l'API a filtré ne compte pas.
5. **Consigner.** Chaque décision prise → un fichier `docs/decisions/NNNN-titre.md` (modèle `docs/decisions/0000-template.md`) + une ligne à la fin de `docs/historique/journal-des-decisions.md`.
6. **Clore la phase.** Tests verts, lint propre, une ligne dans `docs/historique/avancement.md`, résumé à l'utilisateur : ce qui est fait, ce qui reste, les décisions prises, les risques.
7. **Ne modifier `CLAUDE.md` que si une règle permanente change.** Un prompt qui demande de mettre à jour « CLAUDE.md § 8 et § 9 » vise désormais les deux fichiers de `docs/historique/`.
8. **Git** : une branche par phase (`phase/NN-nom`, ou `feat/…`, `fix/…`, `chore/…`), commits au format Conventional Commits en anglais (`feat(sales): confirm draft sale in single transaction`).
9. **Pas de push ni de merge sans accord explicite.**

## 4. Règles non négociables

**Architecture**
- Un module = un dossier `backend/app/modules/<module>/` avec `router.py · service.py · repository.py · models.py · schemas.py · events.py` (pas d'`events.py` sans événement).
- **Aucune logique métier hors `modules/`.**
- Un module **n'importe jamais** le repository ni les modèles d'un autre : il passe par la **façade service** de l'autre module.
- Dépendances **vers le bas uniquement** : Plateforme → Référentiel → Opérations → Finance → Restitution. Un test d'architecture le vérifie.
- Une règle inter-modules interdite par ce sens descend en base (trigger + SQLSTATE traduit, ADR 0014).
- Routers : HTTP uniquement (pas de SQL).
- Services : invariants et transaction (pas de HTTP).
- Repositories : requêtes filtrées par tenant (pas de règle métier).

**Administration de la plateforme** (`modules/platform/`, hors des cinq bandes, ADR 0089)
- N'importe aucun module métier et n'est importé par aucun.
- Ne parle qu'au rôle `coges_app_platform` : métadonnées colonne par colonne, **aucune** table commerciale.
- Routes sous `/api/v1/platform/*`, avec son propre jeton (audience `coges-platform`), délivré seulement après la **double authentification obligatoire** (TOTP, ADR 0105).
- Seule exception (ADR 0092) : l'accès support écrit l'ouverture et la fermeture dans le journal **de l'entreprise**, en `coges_app` dans son contexte.
- Le jeton de support lit par le chemin de tout utilisateur (RLS, transaction `READ ONLY`), jamais par un rôle privilégié.

**Transactions et contexte tenant**
- **Une transaction PostgreSQL par cas d'usage**, rollback complet si une étape critique échoue.
- **COMMIT avant la réponse** : dépendances transactionnelles en `scope="function"` (ADR 0079).
- `SET LOCAL app.company_id` au début de **chaque** transaction, posé par **une seule** dépendance FastAPI. `SET` sans `LOCAL` est **interdit**.
- `RESET ALL` au retour d'une connexion dans le pool (et non `DISCARD ALL`, ADR 0003).
- Le `company_id` vient **du serveur** (JWT → utilisateur en base), jamais d'un en-tête ni d'un paramètre client.
- Verrous dans un ordre fixe : paiements puis dettes par identifiant, dette puis vente, stock par `product_id` (ADR 0039, 0062, 0088).

**Base et rôles**
- `coges_app` : ni superuser, ni `BYPASSRLS`, **pas de DELETE** (suppression logique). Exceptions closes : `user_roles`, `role_permissions`, `roles`, `sale_items` (ADR 0007, 0020).
- Toute table d'entreprise neuve : RLS FORCE, FK composites, classement dans `backend/app/modules/importexport/company_archive.py`, et `SELECT, DELETE` à `coges_eraser` **si le rôle existe** (ADR 0154).
- Un trigger neuf sur DELETE porte la clause `WHEN` qui exempte `coges_eraser` (ADR 0154).
- Un rôle PostgreSQL nouveau se crée sur Neon (`deploy/sql/`) **avant** la migration qui s'en sert.
- Migrations compatibles avec la version précédente du code : on ajoute d'abord, on retire plus tard (ADR 0083).

**Montants, stock, prix, vente**
- **Montants** : `NUMERIC` en base, `Decimal` en Python, chaînes dans le JSON. **Jamais de float.**
- Montants `numeric(14,2)`, quantités `(14,3)`, coûts unitaires `(14,4)`, taux `(6,4)`.
- **Stock** = projection de `inventory_movements` (journal append-only). Aucun code n'écrit `product_stock`.
- Stock négatif **interdit** partout, dans chaque lieu compris (ADR 0148). Valorisation **CMP** uniquement.
- **Prix** historisés dans `product_prices` (jamais sur `products`).
- Taxes et coûts **figés** sur la ligne à la confirmation, jamais relus ensuite. Seule exception pour les coûts : la valorisation d'un prix d'achat inconnu (ADR 0138).
- **Vente** : `draft` (aucun effet de bord) → `POST /api/v1/sales/{id}/confirm` (stock, finance, dette, audit critique, outbox, dans une seule transaction).
- Un paiement ne se modifie pas : il s'annule par contre-écriture, puis se ressaisit (ADR 0038).

**Événements et audit**
- Événements en **notation pointée** `namespace.action`, **uniquement** : `sale.confirmed`, `sale.cancelled`, `sale.returned`, `sale_return.refunded`, `stock.updated`, `payment.received`, `payment.cancelled` (ADR 0038), `debt.created`, `debt.settled`, `expense.created`, `cost.valued` (ADR 0138), `cost.revalued` (ADR 0156).
- Un nouveau type d'événement = une décision à faire valider.
- Outbox écrite **dans la transaction** métier, publiée **après COMMIT** uniquement. Consommateurs idempotents.
- **Audit critique** (dans la transaction) pour : données financières, suppressions logiques importantes, rôles/permissions, paramètres sensibles, dettes, paiements, annulations/retours, ajustements manuels de stock. Le reste passe par l'audit secondaire (asynchrone).
- Aucune alerte n'est émise depuis une requête HTTP : le worker s'en charge.
- Aucun montant dans une notification envoyée sur le téléphone (ADR 0120).

**Intelligence**
- Lecture seule, hors transactionnel, **aucun calcul ML dans une requête HTTP**.
- L'API ne lit que `forecasts` et `insights`. Désactivable sans casser CoGes.
- Bibliothèques ML dans le worker seul (test d'architecture, ADR 0035).
- Toute recommandation **nomme sa métrique** (9 métriques distinctes, jamais fusionnées, ADR 0074) et affiche la date de calcul, le modèle et sa version, l'incertitude.
- « Données insuffisantes » plutôt qu'une valeur inventée. Jamais « meilleur produit ».

**Sécurité et droits**
- JWT courts + refresh rotatif, Argon2, RBAC **côté serveur** (le front ne fait que masquer).
- Accès à la ressource d'un autre tenant ⇒ **404** (jamais 403).
- Pydantic strict, limitation de débit.
- `Idempotency-Key` obligatoire sur **toutes** les écritures financières (ADR 0027).
- Secrets hors dépôt (`.env` ignoré, `.env.example` versionné). Ne jamais lire ni afficher un `.env`.
- Prix d'achat, coût et gain par article : réservés à `costs:read` (gérant). Tout champ de coût porte `ARTICLE_COST` ou `TOTAL_COST` (`backend/app/core/costs.py`) et le router le masque (ADR 0137).
- Droit réservé à une offre : `require_feature` et catalogue fermé `backend/app/core/plan_features.py` (ADR 0132).
- Une faille acceptée pour un temps = une exception **datée** dans `security/audit-exceptions.toml` (ADR 0080).
- Aucune formule dans un export CSV ou Excel (ADR 0045).
- L'effacement d'une boutique et la licence sur site passent par la CLI seule, jamais par une route (ADR 0154, 0125).

**Sur site** (ADR 0124 à 0129)
- **Ajouter, ne rien modifier** : sur une branche `feat/sur-site-*`, les chemins protégés de `deploy/onprem/check_protected_paths.py` ne changent pas.
- Tout changement de l'application pour le sur-site reste derrière un interrupteur éteint.
- Ne sort du PC du client que la liste fermée `deploy/onprem/support/champs.txt`.

**Périmètre**
- **Hors V1** (ne rien préparer au-delà des frontières existantes) : commandes, achats avancés, multi-entrepôts, variantes, avoirs, comptabilité générale, multi-devises, CRM, RH, paie, mobile, hors ligne, microservices, Kafka/RabbitMQ, agents conversationnels.
- Sortis de cette liste par le propriétaire, et rien de plus : les **devis** (Business, ADR 0136) et **un seul dépôt** en plus de la boutique (Business, ADR 0148). L'application web installable (ADR 0102) n'est ni le mobile ni le hors ligne.

## 5. Conventions

**Backend**
- **Python 3.12**, typage strict (`mypy --strict` sur `app/`), `ruff` (lint + format).
- Endpoints : `/api/v1/<ressource>` au pluriel.
- Pagination obligatoire sur les listes (`?page=&page_size=`, max 100).
- Erreurs au format `{ "error": { "code", "message", "details" } }`.
- Codes d'erreur métier stables en anglais `snake_case` (`insufficient_stock`, `sale_not_draft`…), messages affichés en français.
- 409 pour un état qui refuse, 422 pour une demande invalide (ADR 0031).
- Migrations Alembic **réversibles** (`upgrade` + `downgrade` testés), jamais lancées au démarrage de l'API.
- Après un changement d'API : `make openapi`, `make front-api`, `make admin-api`.

**Tests**
- Dossiers `backend/tests/{unit,integration,tenancy,architecture}`.
- Les tests d'intégrité portent le numéro du modèle dans leur nom : `test_t06_negative_stock_on_sale`.
- Jamais un vrai service extérieur : réglages vidés par `tests/external_services.py`, un faux explicite par test (ADR 0158).
- **Registres imposés par la CI** (ADR 0086), à compléter à chaque ajout :
  - route d'écriture → `tests/integration/commit_failure_registry.py` ;
  - lecture sans paramètre → `READ_ROUTES` (`tests/tenancy/test_list_routes_cross_tenant.py`) ;
  - route paramétrée → `CROSS_TENANT_ROUTES` ;
  - tâche planifiée → `test_beat_tasks_tenant_isolation.py` ;
  - table sans RLS → `TABLES_WITHOUT_RLS` ;
  - clé Redis → suivre `test_redis_keys_isolation.py` ;
  - champ de coût → `tests/architecture/test_cost_fields_registry.py` ;
  - secret ajouté à `Settings` → `tests/external_services.py` ;
  - route liée à une offre → `tests/architecture/test_plan_feature_routes.py`.

**Frontend**
- Types générés depuis l'OpenAPI dans `frontend/types/`, jamais écrits à la main.
- `docs/design/DESIGN.md` fait foi : couleurs par jetons (aucune couleur en dur, test), composants du kit réutilisés.
- **Mots simples** pour un commerçant ; les termes comptables bannis sont vérifiés par un test (ADR 0069).
- Mots affichés pour les lieux : « En boutique » et « Au dépôt », jamais « réserve » ni « magasin » (ADR 0148).
- Tout écran marche à 360 px, en clair et en sombre, avec axe AA sans violation (bloquant) et des cibles de 48 px.
- Droit exact de chaque écran dans `frontend/lib/access.ts` (ADR 0099).
- Une saisie gardée en brouillon passe par `useDraft` avec liste blanche ; **jamais un mot de passe** (ADR 0101).
- Une écriture n'est jamais rejouée en silence ; au rejeu, même clé d'idempotence (ADR 0085).
- Un écart voulu à la maquette se note dans `ecarts.md`, avec l'accord du propriétaire.

**Affichage**
- `1 234 567 FCFA` (espace fine insécable, pas de décimales pour XOF) ; forme courte « 87 500 F » (ADR 0064).
- Dates `jj/mm/aaaa`, heures 24 h, fuseau de l'entreprise.

## 6. Commandes courantes

Depuis la **racine** du dépôt. Liste complète : `docs/reference/commandes.md` ou `make help`.

```bash
make install                 # uv sync + hooks pre-commit
make up / make down          # PostgreSQL 18 + Redis 7 en local
make migrate                 # alembic upgrade head (rôle propriétaire)
make dev                     # API + worker + relais + front ensemble
make seed-demo               # épicerie de démo `demo`
make lint / make format      # ruff + mypy --strict / corrections automatiques
make test                    # pytest, toutes suites sauf perf
make test-tenancy            # fuite inter-tenant (bloquant en CI)
make openapi                 # régénère backend/openapi.json
make check-generated         # fichiers générés à jour (CI)
make front-api / admin-api   # régénère les types des deux fronts
make front-check             # types, lint, typecheck, Vitest, build
make front-e2e               # Playwright sur coges_e2e, axe AA bloquant
make admin-check / admin-e2e # mêmes contrôles pour l'administration
make maquette-check          # compare le front à la maquette v2
make security-scan           # gitleaks, pip-audit, pnpm audit
```

## 7. Où lire quoi (à la demande, jamais en entier par défaut)

| Pour… | Lire |
|---|---|
| toutes les commandes (CLI, e2e, sauvegarde, VPS, sur site) | `docs/reference/commandes.md` |
| l'arborescence du dépôt | `docs/reference/carte-du-depot.md` |
| l'architecture et le modèle de données | `docs/architecture/README.md` |
| le système visuel | `docs/design/DESIGN.md` |
| le front commerçant (règles, tests, e2e) | `frontend/README.md` |
| les rôles PostgreSQL, secrets, hébergeurs | `deploy/README-infra.md` |
| déployer une version | `docs/runbooks/deploiement.md` |
| toute autre intervention (VPS, workers, sauvegarde, offres…) | `docs/runbooks/` |
| l'installation sur site | `docs/runbooks/sur-site.md`, `docs/prompt-sur-site/README.md` |
| l'état d'un lot ou d'une phase | `docs/historique/avancement.md` |
| retrouver une décision | `docs/historique/journal-des-decisions.md`, puis l'ADR |
| l'ancien `CLAUDE.md` complet | `docs/archives/CLAUDE.md.avant-allegement` |

## 8. Avancement

Déplacé dans `docs/historique/avancement.md` : une ligne par lot, ajoutée à la fin.

## 9. Journal des décisions

- Déplacé dans `docs/historique/journal-des-decisions.md` : une ligne par ADR, ajoutée à la fin.
- **Avant de toucher un domaine**, cherche ses décisions : `grep -i "<mot>" docs/historique/journal-des-decisions.md`, puis lis l'ADR. Un ADR récent peut en amender un ancien.
- Points ouverts de l'architecture (P1-P8, `docs/architecture/README.md`) : seul **P7** reste ouvert, hors V1 technique.

## 10. Ce que tu ne fais jamais

- Contourner une contrainte, un trigger ou la RLS pour qu'un test passe.
- Écrire du SQL dans un router, un appel HTTP dans un service, une règle métier dans un repository.
- Ajouter une fonctionnalité hors V1 « parce que c'est facile ».
- Utiliser `float` pour un montant, `SET` sans `LOCAL`, ou lire un `company_id` venant du client.
- Modifier un fichier de `docs/architecture/` : si tu y trouves une erreur, signale-la et propose
  une décision.
- Continuer après un choix structurant sans l'avoir fait valider avec `AskUserQuestion`.
