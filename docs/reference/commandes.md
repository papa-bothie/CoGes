# Commandes

> Liste complète, sortie de `CLAUDE.md` le 2026-12-29. À lancer depuis la racine du dépôt.
> `make help` liste aussi les cibles.

Toutes les cibles s'exécutent depuis la **racine** du dépôt et délèguent au projet uv
`backend/` (`uv run --directory backend`). `make help` liste les cibles.

```bash
cp .env.example .env         # une fois, puis remplacer les valeurs
make install                 # uv sync + installation des hooks pre-commit
make dev                     # API + worker + relais + front ensemble (honcho, Procfile.dev)
make up / make down          # PostgreSQL 18 + Redis 7 en local (docker compose, --wait ; rôles ajoutés depuis complétés)
make db-upgrade-18           # poste d'avant l'ADR 0095 : après ce lot, lancer make db-upgrade-18 ou make up && make migrate && make seed-demo
make logs / make psql        # journaux des services / psql en coges_app sur coges
make migrate                 # alembic upgrade head (rôle propriétaire, jamais au boot de l'API)
make test                    # pytest (toutes suites, sauf le marqueur perf)
make test-tenancy            # tests de fuite inter-tenant (bloquants en CI)
make test-perf               # latence de GET /dashboard sur le jeu de démo (< 200 ms)
make test-perf-volume        # temps du worker pour une année de ~10 000 ventes en PDF (~20 min, hors CI, ADR 0114)
make openapi / make requirements   # régénère backend/openapi.json / requirements.txt (Vercel, jusqu'à son arrêt)
make check-generated         # échoue si l'un des deux n'est pas à jour (CI)
deploy/scripts/restore-check.sh    # sauvegarde → restauration → contrôles, en local
make shellcheck              # shellcheck des scripts du VPS et de deploy/scripts
ONPREM_REGISTRY=coges-local ONPREM_PORT=8080 deploy/onprem-ci/verifier.sh   # installation sur site jouée de bout en bout (ADR 0124, docs/runbooks/sur-site.md)
ONPREM_REGISTRY=coges-local ONPREM_PORT=8080 deploy/onprem-ci/verifier-mises-a-jour.sh   # mises à jour sur site : registre local, trois versions, retour arrière (ADR 0128)
make invariants SLUG=demo    # recoupe stock, ventes, dettes et lettrages d'une entreprise locale (ADR 0086)
deploy/scripts/backup_chain_check.sh   # preuve sauvegarde → restauration → contrôles (ADR 0084, docs/runbooks/sauvegarde.md)
sudo -u deploy /opt/coges/deploy.sh production vX.Y.Z   # sur le VPS : déployer (rollback, status ; preprod stop)
/opt/coges/check.sh          # sur le VPS : bilan disque, mémoire, conteneurs, certificat, Neon
make lint                    # ruff check + ruff format --check + mypy --strict
make format                  # ruff format + ruff check --fix
make security-scan           # gitleaks (tout l'historique), pip-audit, pnpm audit --prod ; exceptions dans security/
make api                     # uvicorn → http://localhost:8000/api/v1/health (et /health/ready : base + Redis)
make worker                  # celery worker + beat
make relay                   # relais de l'outbox (rôle coges_relay, processus séparé)
make ops-status              # bilan workers/beat/relais/tâches de nuit (COGES_OPS_TOKEN ; COGES_OPS_URL) — docs/runbooks/workers.md
make seed-demo               # épicerie de démo `demo` : 46 articles, 15 clients, 90 jours (≈ 1 200 ventes)
make seed-maquette           # entreprise `maquette` de la maquette v2 (Keur Fatou, 6 octobre 2026 à 10 h 45)
make maquette-check          # compare le front à la maquette v2 (pixelmatch, 2 %) ; MAQUETTE_ALL=1 : tous les écrans
make lighthouse              # accessibilité Lighthouse des 26 écrans (≥ 95), rapport docs/design/captures/phase-15/lighthouse.md
uv run --directory backend python -m app.seed --existing-slug <slug> --password …   # remplit une entreprise existante sans vente
uv run --directory backend python -m app.cli create-company --help   # créer une entreprise
uv run --directory backend python -m app.cli create-company … --manager-phone "77 123 45 67"   # gérant sans e-mail (--manager-email ou --manager-phone, l'un au moins)
uv run --directory backend python -m app.cli erase-company --slug <slug> [--confirm]   # effacer une boutique en pause et exportée (docs/runbooks/effacement-boutique.md)
uv run --directory backend python -m app.cli rebuild-stock --company-id <uuid>   # recalcul stock/CMP
uv run --directory backend python -m app.cli run-intelligence --company-id <uuid> [--as-of AAAA-MM-JJ] [--train]
make front-install           # pnpm (corepack) + dépendances + Chromium pour Playwright
make front-dev               # Next sur :3000, /api/v1 réécrit vers COGES_API_URL (défaut http://localhost:8000)
make front-api               # régénère frontend/types/api.ts après `make openapi`
make front-check             # types à jour, lint, typecheck, Vitest, build (ce que joue la CI)
make admin-check / admin-e2e # administration (frontend-admin/, :3200) : mêmes contrôles, parcours sur coges_e2e
make create-platform-user EMAIL=… NAME="…" ROLE=administrator|support   # compte de l'équipe (jamais de route publique)
make front-pwa-e2e           # application installable sur un build de production (:3102)
make front-e2e               # e2e-reset puis Playwright sur coges_e2e (API :8100 et front :3100 lancés seuls), axe AA bloquant
deploy/scripts/e2e.sh system build-exports   # produit les exports en attente comme le worker (parcours sans worker, ADR 0114)
deploy/scripts/e2e.sh system legal-stale <e-mail>   # ce compte n'a accepté qu'une ancienne version des textes légaux (ADR 0117)
deploy/scripts/e2e.sh system reserve-off <boutique>   # dépôt vidé en boutique par un transfert puis fermé (ADR 0148)
make e2e-reset / e2e-api / e2e-front   # base e2e recréée (migrations + seed) / API e2e sans limite de débit / front e2e
CAPTURES_STAGE=apres make front-e2e   # + captures clair/sombre de la phase 14 (docs/design/captures/phase-14/<étape>/)
COGES_FROZEN_NOW=2026-10-06T10:45:00+00:00 make api   # « aujourd'hui » figé pour les lectures (local et CI seulement)
make api API_PORT=8001       # si le port 8000 est déjà pris ; front : COGES_API_URL=http://localhost:8001
```
