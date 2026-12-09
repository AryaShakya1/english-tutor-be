#!/usr/bin/env bash
# Deploys english-tutor-be on the Droplet. Run from deploy-entry.sh after `git pull`, or by hand:
#   bash deploy/deploy.sh
#
# It acts only on this checkout's compose project (docker-compose.prod.yml, project named after the folder): it never
# uses -p, down, prune or anything that touches another container, volume or network. Migrations run after a backup;
# if the build or the migration fails the running api is left as it is.
set -euo pipefail
umask 077

cd "$(dirname "${BASH_SOURCE[0]}")/.."

COMPOSE=(docker compose -f docker-compose.prod.yml)
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
KEEP_BACKUPS=5
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/api/health}"
HEALTH_TRIES=30 # 2 s apart

step() { printf '==> %s\n' "$*"; }
fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

step "Preflight"
docker info >/dev/null 2>&1 || fail "docker is not usable by $(id -un) without sudo"
[ -f .env ] || fail ".env is missing next to docker-compose.prod.yml"
if ! db_container="$("${COMPOSE[@]}" ps --status running -q db 2>&1)"; then
  fail "docker compose could not read this project ($(basename "$PWD")): $db_container"
fi
[ -n "$db_container" ] ||
  fail "no running db container in this compose project ($(basename "$PWD")). The first deploy is manual: see README, 'Single Droplet'."

step "Backing up the database to $BACKUP_DIR"
mkdir -p "$BACKUP_DIR"
dump="$BACKUP_DIR/english_tutor-$(date +%Y%m%d-%H%M%S).sql"
if ! "${COMPOSE[@]}" exec -T db pg_dump -U english_tutor english_tutor >"$dump.partial"; then
  rm -f -- "$dump.partial"
  fail "pg_dump failed; nothing was changed"
fi
mv -- "$dump.partial" "$dump"
# Keep only the newest $KEEP_BACKUPS dumps (only files named english_tutor-*.sql in the backups folder).
# shellcheck disable=SC2012 # names are our own timestamped pattern
while IFS= read -r old; do
  rm -f -- "$old"
done < <(ls -1t "$BACKUP_DIR"/english_tutor-*.sql | tail -n +$((KEEP_BACKUPS + 1)))

step "Building the api image"
"${COMPOSE[@]}" build api

step "Applying migrations (alembic upgrade head)"
"${COMPOSE[@]}" run --rm api alembic upgrade head

step "Restarting the api"
"${COMPOSE[@]}" up -d --no-deps api

step "Waiting for $HEALTH_URL"
for _ in $(seq 1 "$HEALTH_TRIES"); do
  if curl -fsS -o /dev/null "$HEALTH_URL" 2>/dev/null; then
    step "Healthy. Deployed."
    exit 0
  fi
  sleep 2
done
"${COMPOSE[@]}" logs --tail 20 api || true
fail "the api did not become healthy within $((HEALTH_TRIES * 2)) seconds"
