#!/usr/bin/env bash
# Dump the production database (the `db` service) and prune old dumps.
#
#   bash scripts/backup-db.sh [label]     # label defaults to "nightly"
#
# Run on the VPS from any directory. The deploy job calls it with the label
# "pre-deploy" before migrations, and cron calls it nightly (DEPLOYMENT.md §16).
#
#   PAPERSTACK_BACKUP_DIR        where dumps go (default ~/backups/paperstack)
#   PAPERSTACK_BACKUP_KEEP_DAYS  prune dumps older than this (default 14)
#   PAPERSTACK_BACKUP_REMOTE     optional rclone destination, e.g. b2:bucket/paperstack;
#                                the box itself is a single point of failure, so
#                                a dump that never leaves it is not a backup
set -euo pipefail

label=${1:-nightly}
backup_dir=${PAPERSTACK_BACKUP_DIR:-$HOME/backups/paperstack}
keep_days=${PAPERSTACK_BACKUP_KEEP_DAYS:-14}

cd "$(dirname "$0")/.."
install -m 700 -d "$backup_dir"
out=$backup_dir/paperstack-$label-$(date -u +%Y%m%dT%H%M%SZ).dump

# Written under a temporary name and renamed only once pg_dump succeeds, so a
# failed run never leaves something that looks like a backup. </dev/null
# because the deploy job feeds its own script on stdin, and `compose exec`
# would otherwise swallow the rest of it.
trap 'rm -f "$out.tmp"' EXIT
docker compose -f docker-compose.prod.yml exec -T db \
  sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  >"$out.tmp" </dev/null
mv "$out.tmp" "$out"
chmod 600 "$out"
echo "Backed up to $out ($(du -h "$out" | cut -f1))"

# Pruned only after a successful dump, so a broken backup job can never delete
# the last good ones.
find "$backup_dir" -name 'paperstack-*.dump' -mtime +"$keep_days" -delete

if [[ -n ${PAPERSTACK_BACKUP_REMOTE:-} ]]; then
  rclone copy "$out" "$PAPERSTACK_BACKUP_REMOTE" </dev/null
  echo "Copied to $PAPERSTACK_BACKUP_REMOTE"
fi
