# 0158 — Les tests n'appellent jamais un vrai service extérieur

- **Date** : 2026-12-31
- **Phase** : correctif avant le bloc S du prompt 54
- **Statut** : acceptée
- **Décideur** : propriétaire (demande du 2026-12-31)

## Contexte
La suite backend lisait le `.env` du poste. Avec de vraies clés, cinq tests échouaient, et le
balayage des photos a interrogé le vrai compte Cloudinary le 2026-12-29, pour le dossier
d'une boutique de test. La CI, sans ces clés, ne voyait rien.

## Options envisagées
1. **Réglages extérieurs imposés vides, plus deux contrôles pendant toute la suite
   (retenue)** : le résultat ne dépend plus du poste, et un oubli fait échouer un test.
2. Ne plus lire le `.env` pendant les tests : il porte aussi les adresses des bases de test.
3. Vider les variables à la main avant de lancer : c'est ce qui a été oublié.

## Décision
- `tests/external_services.py` donne la liste des réglages extérieurs : Cloudinary, SMTP
  (Brevo n'est joint que par là), VAPID, Sentry, pings, Cloudflare Access, adresse d'alerte.
  `tests/__init__.py` les impose avant la première lecture ; l'environnement l'emporte sur le
  `.env`.
- Un test échoue s'il lit une de ces valeurs dans un `.env`, ou s'il ouvre une connexion hors
  du poste. Le message nomme la variable ou l'adresse, jamais la valeur d'une clé.
- Un test qui a besoin d'un service pose ses propres réglages et son faux.
- Un champ secret ajouté à `Settings` doit être classé : extérieur (vidé) ou interne.

## Conséquences
- Aucun changement dans l'application.
- PostgreSQL passe par libpq, hors de la barrière réseau : son adresse vient des variables
  `COGES_TEST_DATABASE_URL_*`, comme avant.
- Les parcours e2e avaient déjà leurs faux (`deploy/scripts/e2e.sh`).
