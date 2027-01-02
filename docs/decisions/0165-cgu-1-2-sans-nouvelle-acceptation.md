# 0165 — CGU et confidentialité 1.2 : 500 articles en Pro, sans nouvelle acceptation

- **Date** : 2027-01-02
- **Phase** : prompt 58, bloc T (amende 0117 et 0153, met en vigueur 0162)
- **Statut** : acceptée
- **Décideur** : utilisateur (prompt 58, AskUserQuestion, puis feu vert sur le plan)

## Contexte
La limite de 500 articles (ADR 0162) attendait d'être écrite au contrat. Jusqu'ici, toute nouvelle
version des textes bloquait chaque gérant jusqu'à son acceptation. Le propriétaire préfère
prévenir par e-mail, sans arrêter personne.

## Options envisagées
Date d'entrée en vigueur :
1. **3 février 2027 (retenue)** : les CGU 1.1 promettent 30 jours de préavis à ceux qui les ont
   acceptées ; l'e-mail part au plus tard le 4 janvier.
2. Une semaine, ou dès le déploiement : écartées, le préavis promis ne serait pas tenu.

Droits acquis : **écrits à l'article 6 (retenu)**, plutôt qu'annoncés dans l'e-mail seul.

Article 10 de la confidentialité : **aligné sur les CGU (retenu)** ; l'annonce « dans
l'application » qu'il promettait seule n'existe pas.

## Décision
- Deux constantes dans `core/legal.py` :
  - `LEGAL_VERSION` (`2027-02-03`) : la version publiée, enregistrée par toute nouvelle
    acceptation ;
  - `ACCEPTANCE_REQUIRED_SINCE` (`2026-12-27`, la 1.1) : la plus ancienne acceptation qui suffit.
- **Règle** : un gérant est arrêté s'il n'a rien accepté, ou seulement une version antérieure à
  `ACCEPTANCE_REQUIRED_SINCE`. Une version « sans nouvelle acceptation » ne change que la
  première constante ; une version à accepter de nouveau change les deux.
- Rien n'est écrit à la place du gérant : sa version acceptée reste la 1.1 en base.
- Révision 0070 : `plans.max_products = 500` pour Pro. Business et Premium sans limite.
- Article 6 : colonne « Articles actifs », règle de comptage, droits acquis, inventaire du stock
  dans Business (ADR 0157). Article 15 : prévenu par e-mail ou dans l'application avant l'entrée
  en vigueur, résiliation sans frais avant cette date.
- Confidentialité : les trois chiffres de l'ADR 0163, et leur but (intérêt légitime).

## Conséquences
- **Ne pas fusionner ni déployer avant le 3 février 2027** : la révision 0070 applique la limite
  dès qu'elle passe, et les pages publient la 1.2 dès le build.
- L'essai porte sur Pro : il est limité à 500 articles aussi. Sur site, la limite suit la licence.
- Un gérant resté à la 1.0 accepte directement la 1.2.
- L'e-mail aux commerçants est la seule annonce : aucun message n'existe dans l'application. En
  garder la date d'envoi et la liste des destinataires.
- `test_legal_version.py` compare aussi la limite du tableau à `offres.json`, lui-même comparé à
  la table `plans`.
