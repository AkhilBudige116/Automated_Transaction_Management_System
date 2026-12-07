#!/usr/bin/env bash
# Usage: scripts/restore.sh <backup-dir>   (DESTRUCTIVE: replaces current data)
set -euo pipefail
DIR="${1:?backup dir}"; read -rp "This replaces the current database. Type YES: " a; [ "$a" = YES ]
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$DIR/db.dump"
docker compose run --rm --no-deps -T -v "$(cd "$DIR" && pwd)":/backup backend sh -c 'cd /app/data && tar xzf /backup/evidence.tgz'
echo restored
