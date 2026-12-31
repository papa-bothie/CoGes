#!/usr/bin/env bash
# Étiquettes `production` et `production-previous` du registre (ADR 0087, 0159).
#
#   REGISTRY=ghcr.io/<compte>/coges mark_production.sh <version>
#
# Les deux images que le nettoyage ne supprime jamais : celle qui tourne et la précédente,
# dont dépendent `deploy.sh rollback` et la reconstruction du VPS. Lancé par « Déployer »
# après la fumée, ou par « Marquer la production » après un déploiement à la main.
#
# Les cinq images sont vérifiées avant de poser la première étiquette. Relancer pour la
# même version ne change rien : `production-previous` ne bouge que si `production` change.
set -euo pipefail

version=${1:?version attendue (vX.Y.Z ou SHA)}
: "${REGISTRY:?REGISTRY attendu, par exemple ghcr.io/compte/coges}"
packages=(front admin api worker bundle)

if ! [[ "$version" =~ ^(v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?|[0-9a-f]{7,40})$ ]]; then
  echo "::error::version refusée : $version (vX.Y.Z ou SHA)" >&2
  exit 1
fi

# Condensat d'une image ; vide si l'étiquette n'existe pas.
digest() {
  docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' 2>/dev/null |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["digest"])' 2>/dev/null || true
}

declare -A wanted
for package in "${packages[@]}"; do
  wanted[$package]=$(digest "$REGISTRY/$package:$version")
  if [[ -z "${wanted[$package]}" ]]; then
    echo "::error::$package:$version est introuvable dans le registre : aucune étiquette posée" >&2
    exit 1
  fi
done

for package in "${packages[@]}"; do
  image="$REGISTRY/$package"
  current=$(digest "$image:production")
  if [[ "$current" == "${wanted[$package]}" ]]; then
    echo "$package : production déjà sur $version"
    continue
  fi
  if [[ -n "$current" ]]; then
    docker buildx imagetools create --tag "$image:production-previous" "$image@$current"
  fi
  docker buildx imagetools create --tag "$image:production" "$image@${wanted[$package]}"
  echo "$package : production → $version"
done
