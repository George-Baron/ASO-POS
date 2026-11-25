#!/usr/bin/env bash
# Logical backup of the Aso ERP database. Usage: DATABASE_URL=postgres://... ops/backup.sh [outdir]
set -euo pipefail
: "${DATABASE_URL:?set DATABASE_URL}"
OUT="${1:-./backups}"; mkdir -p "$OUT"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$OUT/aso-$STAMP.dump"
pg_dump --format=custom --no-owner --dbname="$DATABASE_URL" --file="$FILE"
pg_restore --list "$FILE" > /dev/null          # the archive must be readable, or the backup failed
sha256sum "$FILE" > "$FILE.sha256"
echo "$FILE"
