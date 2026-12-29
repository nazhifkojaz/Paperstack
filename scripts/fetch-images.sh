#!/usr/bin/env bash
# Puts the images for one commit in place as paperstack-api, paperstack-web and
# paperstack-app, the names docker-compose.prod.yml runs. CI builds and tests
# them; this pulls them from GitHub's registry, and builds them here only if that
# fails.
#
# The images running now stay on the box as :previous, so rolling back needs
# neither the registry nor a build (DEPLOYMENT.md, "Rollback").
#
# Usage, from the repo root: fetch-images.sh <commit> <registry-user> < token
set -euo pipefail

commit="$1"
registry_user="$2"
registry="${PAPERSTACK_REGISTRY:-ghcr.io/nazhifkojaz}"
services=(api web app)
compose=(docker compose -f docker-compose.prod.yml)

running_image() {
  local container
  container="$("${compose[@]}" ps --quiet "$1" </dev/null)"
  [[ -z "$container" ]] || docker inspect --format '{{.Image}}' "$container"
}

# The login is kept out of ~/.docker and deleted on exit.
login_dir="$(mktemp -d)"
trap 'rm -rf "$login_dir"' EXIT

pull_images() {
  docker --config "$login_dir" login "${registry%%/*}" \
    --username "$registry_user" --password-stdin >/dev/null || return 1
  local service
  for service in "${services[@]}"; do
    docker --config "$login_dir" pull --quiet \
      "$registry/paperstack-$service:$commit" </dev/null || return 1
  done
}

declare -A running
for service in "${services[@]}"; do
  running[$service]="$(running_image "$service")"
done

if pull_images; then
  for service in "${services[@]}"; do
    docker image tag "$registry/paperstack-$service:$commit" "paperstack-$service:latest"
    # Drops the extra name only. Leaving it would hide old images from the
    # deploy job's prune, which removes untagged ones.
    docker image rm "$registry/paperstack-$service:$commit" >/dev/null
  done
else
  echo "::warning::Could not pull the images for $commit, so building them on the server."
  "${compose[@]}" build </dev/null
fi

# They move together, so :previous is always a set that ran together. Deploying
# the images that are already running leaves it alone.
changed=false
for service in "${services[@]}"; do
  new="$(docker image inspect --format '{{.Id}}' "paperstack-$service:latest")"
  [[ "${running[$service]}" == "$new" ]] || changed=true
done
if [[ "$changed" == true ]]; then
  for service in "${services[@]}"; do
    [[ -z "${running[$service]}" ]] ||
      docker image tag "${running[$service]}" "paperstack-$service:previous"
  done
fi
