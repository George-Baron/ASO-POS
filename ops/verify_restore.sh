#!/usr/bin/env bash
# Prove a backup is usable: restore into a scratch database, compare row counts and re-check audit immutability.
# Usage: ADMIN_URL=postgres://.../postgres SOURCE_URL=postgres://.../aso ops/verify_restore.sh backup.dump
set -euo pipefail
: "${ADMIN_URL:?}"; : "${SOURCE_URL:?}"; FILE="${1:?backup file}"
SCRATCH="aso_verify_$$"
psql "$ADMIN_URL" -qc "CREATE DATABASE $SCRATCH"
trap 'psql "$ADMIN_URL" -qc "DROP DATABASE IF EXISTS $SCRATCH"' EXIT
TARGET="${ADMIN_URL%/*}/$SCRATCH"
TARGET_URL="$TARGET" "$(dirname "$0")/restore.sh" "$FILE"
for t in core_user core_company core_branch core_auditevent core_approvalrequest core_numbersequence; do
  a=$(psql "$SOURCE_URL" -Atc "SELECT count(*) FROM $t"); b=$(psql "$TARGET" -Atc "SELECT count(*) FROM $t")
  [ "$a" = "$b" ] && echo "ok   $t $a" || { echo "MISMATCH $t source=$a restored=$b"; exit 1; }
done
# The UPDATE is expected to fail; capture the output first so pipefail does not mask the match.
OUT=$(psql "$TARGET" -qc "UPDATE core_auditevent SET action='x'" 2>&1 || true)
if grep -q "append-only" <<<"$OUT"; then
  echo "ok   audit trigger survived restore"
elif [ "$(psql "$TARGET" -Atc 'SELECT count(*) FROM core_auditevent')" = "0" ]; then
  echo "skip audit trigger check (no rows)"
else
  echo "FAIL audit immutability trigger missing after restore"; exit 1
fi
echo "restore verified"
