#!/usr/bin/env bash
# Restore a backup into an EMPTY database. Usage: TARGET_URL=postgres://.../aso_restore ops/restore.sh backup.dump
set -euo pipefail
: "${TARGET_URL:?set TARGET_URL (an empty database; never the live one)}"
FILE="${1:?backup file}"
sha256sum -c "$FILE.sha256"
pg_restore --no-owner --exit-on-error --dbname="$TARGET_URL" "$FILE"
echo "restored $FILE"
