#!/usr/bin/env bash
# Restore a PostgreSQL dump produced by backup.sh (replaces the current database content).
#   ./deploy/restore.sh /var/backups/veille/db-YYYYMMDD-HHMMSS.dump
# To fetch a dump from the bucket first:
#   docker run --rm --env-file .env -v /var/backups/veille:/backups rclone/rclone:1.68 \
#     copy "$BACKUP_S3_REMOTE/db/db-YYYYMMDD-HHMMSS.dump" /backups
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/veille}"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
dump="${1:?usage: restore.sh <dump file>}"
[ -f "$dump" ] || { echo "no such file: $dump" >&2; exit 1; }

cd "$APP_DIR"
set -a
# shellcheck disable=SC1091
. ./.env
set +a

if [ "${FORCE:-}" != "1" ]; then
  read -r -p "Replace the content of database '$POSTGRES_DB' with $dump ? [yes/N] " answer
  [ "$answer" = "yes" ] || { echo "aborted"; exit 1; }
fi

"${COMPOSE[@]}" stop api worker
"${COMPOSE[@]}" exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  --clean --if-exists --no-owner --exit-on-error < "$dump"
"${COMPOSE[@]}" run --rm migrate
"${COMPOSE[@]}" start api worker
echo "restore done"
