# Carte du dépôt

```
coges/
├── CLAUDE.md                  ← ce fichier
├── docs/
│   ├── architecture/          ← PDF sources + extraits texte + README (index par ligne)
│   ├── design/                ← référence visuelle du prototype, puis DESIGN.md (Impeccable)
│   ├── decisions/             ← ADR (une décision = un fichier)
│   ├── contrat/               ← annexes du contrat sur site (ce qui sort du PC, ADR 0129)
│   ├── guides/                ← guides d'usage (formats d'import…)
│   ├── prompts/               ← prompts de phase 00 → 20
│   ├── prompt-sur-site/       ← les six lots de l'installation sur site
│   └── runbooks/              ← guides d'intervention (vps, déploiement, workers, sauvegarde, textes légaux, inscriptions, e-mails, notifications, photos, sur site, offres et abonnements, relances et suspensions, effacement d'une boutique, consommation et alertes)
├── backend/                   ← FastAPI, modules, workers, migrations, tests (dont tests/perf)
├── frontend/                  ← Next.js App Router (commerçants)
├── frontend-admin/            ← administration de la plateforme (ADR 0089), sur admin.<domaine>
└── deploy/                    ← vps/ (compose, Caddyfile, bootstrap, deploy.sh), onprem/ (installation sur site, ADR 0124), scripts, README-infra
```
