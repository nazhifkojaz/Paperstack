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
#   PAPERSTACK_BACKUP_REMOTE     optional rclone destination, e.g. r2:paperstack-backups;
#                                the box itself is a single point of failure, so
#                                a dump that never leaves it is not a backup
#   PAPERSTACK_BACKUP_AGE_KEY    the public key (age1...) those copies are encrypted
#                                with. Required with the remote. The private key
#                                must not be on this box.
set -euo pipefail

label=${1:-nightly}
backup_dir=${PAPERSTACK_BACKUP_DIR:-$HOME/backups/paperstack}
keep_days=${PAPERSTACK_BACKUP_KEEP_DAYS:-14}
remote=${PAPERSTACK_BACKUP_REMOTE:-}

cd "$(dirname "$0")/.."
install -m 700 -d "$backup_dir"
out=$backup_dir/paperstack-$label-$(date -u +%Y%m%dT%H%M%SZ).dump

# Written under a temporary name and renamed only once pg_dump succeeds, so a
# failed run never leaves something that looks like a backup. </dev/null
# because the deploy job feeds its own script on stdin, and `compose exec`
# would otherwise swallow the rest of it.
trap 'rm -f "$out.tmp" "$out.age"' EXIT
docker compose -f docker-compose.prod.yml exec -T db \
  sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  >"$out.tmp" </dev/null
mv "$out.tmp" "$out"
chmod 600 "$out"
echo "Backed up to $out ($(du -h "$out" | cut -f1))"

# Pruned only after a successful dump, so a broken backup job can never delete
# the last good ones.
find "$backup_dir" -name 'paperstack-*.dump' -mtime +"$keep_days" -delete

if [[ -n $remote ]]; then
  key=${PAPERSTACK_BACKUP_AGE_KEY:?is required to copy a dump to $remote}
  age --encrypt --recipient "$key" --output "$out.age" "$out"
  rclone copy "$out.age" "$remote" </dev/null
  echo "Copied to $remote, encrypted"
fi
