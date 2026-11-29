#!/usr/bin/env bash
# Daily backup: PostgreSQL dump (kept RETENTION_DAYS days) + optional off-site copy to an
# S3-compatible bucket (OVH Object Storage) with rclone, run from its official container
# (no install on the host). The raw store is immutable and content-addressed: it is copied
# incrementally and never pruned off-site.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/veille}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/veille}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
RCLONE_IMAGE="rclone/rclone:1.68"

cd "$APP_DIR"
set -a
# shellcheck disable=SC1091
. ./.env
set +a
mkdir -p "$BACKUP_DIR"
stamp="$(date +%Y%m%d-%H%M%S)"
dump="$BACKUP_DIR/db-$stamp.dump"

echo "[$(date -Iseconds)] backup start"
"${COMPOSE[@]}" exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom \
  > "$dump.part"
mv "$dump.part" "$dump"
# A dump that cannot be listed is unusable: fail loudly.
"${COMPOSE[@]}" exec -T db pg_restore --list < "$dump" > /dev/null
echo "  dump ok: $dump ($(du -h "$dump" | cut -f1))"

find "$BACKUP_DIR" -name 'db-*.dump' -mtime +"$RETENTION_DAYS" -delete

if [ -n "${BACKUP_S3_REMOTE:-}" ]; then
  raw_volume="veille_raw_data"  # compose project is named "veille" in docker-compose.yml
  docker run --rm --env-file .env -v "$BACKUP_DIR":/backups:ro "$RCLONE_IMAGE" \
    copy /backups "$BACKUP_S3_REMOTE/db" --include 'db-*.dump'
  docker run --rm --env-file .env "$RCLONE_IMAGE" \
    delete "$BACKUP_S3_REMOTE/db" --min-age "${RETENTION_DAYS}d"
  docker run --rm --env-file .env -v "$raw_volume":/raw:ro "$RCLONE_IMAGE" \
    copy /raw "$BACKUP_S3_REMOTE/raw"
  echo "  off-site copy ok -> $BACKUP_S3_REMOTE"
else
  echo "  BACKUP_S3_REMOTE empty: local backup only"
fi
echo "[$(date -Iseconds)] backup done"
