# Publier une nouvelle version des textes légaux

Conditions générales d'utilisation et de vente et politique de confidentialité (ADR 0117).
Les textes vivent dans `frontend/content/legal/` ; le serveur garde leur version dans
`backend/app/core/legal.py`, en deux dates (ADR 0165) :

- `LEGAL_VERSION` : la version publiée, celle qu'enregistre une nouvelle inscription ;
- `ACCEPTANCE_REQUIRED_SINCE` : la plus ancienne acceptation qui suffit encore.

Une version **sans nouvelle acceptation** ne change que la première : personne n'est arrêté.
Une version **à accepter de nouveau** change les deux : chaque gérant est arrêté dès sa
requête suivante. Les employés ne sont jamais bloqués (ADR 0153).

## Étapes

1. **Rédiger** le texte dans son document, puis l'exporter en Markdown.
2. **Remplacer** le fichier concerné, sans retoucher le Markdown à la main :
   - `frontend/content/legal/conditions.md` (CGU et CGV, un seul texte) ;
   - `frontend/content/legal/confidentialite.md`.
3. **Mettre la date d'entrée en vigueur** en toute première ligne :
   `<!-- version: AAAA-MM-JJ -->`. Si seul un des deux textes change, seule sa ligne
   change.
4. **Changer `LEGAL_VERSION`** dans `backend/app/core/legal.py` : la **plus récente** des
   deux dates. S'il faut redemander l'acceptation, mettre aussi `ACCEPTANCE_REQUIRED_SINCE`
   à cette valeur ; sinon, ne pas y toucher.
   `tests/unit/test_legal_version.py` échoue tant que les textes et la constante diffèrent.
   Le même test refuse un crochet oublié (« [à définir] », « [à confirmer] », « [date …] »).
   Changer un prix, une durée, une limite ou une offre : le tableau de l'article 6 doit suivre
   `frontend/content/offres.json`, le même fichier de tests compare les deux.
5. **Dire ce qui change** en une phrase : `labels.legal.acceptance.changes`
   (`frontend/lib/labels.ts`), montrée au gérant qui doit accepter de nouveau.
6. **Vérifier en local** :
   - `make test` (ou au moins `uv run --directory backend pytest tests/unit/test_legal_version.py`) ;
   - `make front-check` : le build échoue si le texte contient un élément Markdown non pris
     en charge (citation, titre de niveau 4…). Il faut alors simplifier le texte, ou ajouter
     l'élément au rendu (`frontend/components/legal/legal-markdown.tsx`) ;
   - `make front-dev`, puis ouvrir `/conditions` et `/confidentialite` (date en tête,
     tableaux lisibles à 360 px).
7. **Ouvrir une PR**, la faire relire (le texte juridique doit être celui du document),
   fusionner.
8. **Déployer** : Actions → « Déployer » → production, puis sur le VPS
   `sudo -u deploy /opt/coges/deploy.sh production vX.Y.Z`. Aucune migration n'est
   nécessaire pour le texte seul ; la 1.2 vient avec la révision 0070 (limite de Pro).

## Ce qui se passe ensuite

- Les pages publiques montrent la nouvelle version tout de suite : elles sont rendues au
  build et le service worker ne garde aucune page.
- Si la version est à accepter de nouveau : à sa requête suivante, chaque gérant reçoit
  409 `legal_acceptance_required` et le front ouvre « Avant de continuer ». Une fois la case cochée, la version et l'heure sont
  enregistrées sur `users` (`legal_accepted_version`, `legal_accepted_at`) avec une ligne
  d'audit critique.
- Les conditions (article 15) et la confidentialité (article 10) promettent une annonce **par
  e-mail ou dans l'application avant** l'entrée en vigueur. Aucun message n'existe dans
  l'application : envoyer l'e-mail aux gérants, et garder sa date et la liste des destinataires.
- La 1.2 entre en vigueur le **3 février 2027** : e-mail au plus tard le 4 janvier (la 1.1
  promettait 30 jours), déploiement le 3 février, pas avant.

## Un client demande la suppression de ses données

Les conditions (articles 8 et 9) promettent une conservation d'au moins 30 jours, puis une
suppression **à la demande du client**. Trois commandes le font, lancées à la main sur le
VPS : arrêter l'abonnement, exporter, effacer. Suivre `effacement-boutique.md` (ADR 0154) ;
les sauvegardes chiffrées s'effacent seules, en 13 mois au plus.

## Vérifier qui a accepté

En lecture, sous la RLS d'une entreprise (ou par le journal d'activité, « a accepté les
conditions… ») :

```sql
SELECT full_name, legal_accepted_version, legal_accepted_at
FROM users WHERE deleted_at IS NULL ORDER BY legal_accepted_at NULLS FIRST;
```
