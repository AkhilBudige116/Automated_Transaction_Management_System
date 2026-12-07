#!/usr/bin/env bash
# Backs up the database and uploaded evidence (docker compose deployment).
set -euo pipefail
OUT="${1:-./backups/$(date +%Y%m%d-%H%M%S)}"; mkdir -p "$OUT"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$OUT/db.dump"
docker compose run --rm --no-deps -T -v "$(cd "$OUT" && pwd)":/backup backend tar czf /backup/evidence.tgz -C /app/data . 
echo "Backup written to $OUT (store it encrypted and off-host)"
