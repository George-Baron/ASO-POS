# Backup and restore runbook

Scripts live in `ops/`. They need `pg_dump`, `pg_restore` and `psql` (PostgreSQL 16 client tools).

## Take a backup
```
DATABASE_URL=postgres://aso:...@db:5432/aso ops/backup.sh /var/backups/aso
```
Writes `aso-<UTC timestamp>.dump` (custom format) and a `.sha256`. The script fails if the archive cannot be listed.
Schedule it daily from the host (cron) and copy the files **off the server**; a backup on the same disk is not a backup.
Before any deployment that runs migrations, take one manually.

## Restore (always into an empty database, never over the live one)
```
createdb aso_restore
TARGET_URL=postgres://aso:...@db:5432/aso_restore ops/restore.sh /var/backups/aso/aso-20261114T223014Z.dump
```
`restore.sh` verifies the checksum first and stops at the first error. To go live on the restored copy, stop `web`, `worker`
and `beat`, swap `DATABASE_URL`, start them again, then run `python manage.py migrate` (a no-op if the dump is current).

## Prove a backup is usable (restore drill)
```
ADMIN_URL=postgres://postgres@host:5432/postgres SOURCE_URL=<live url> ops/verify_restore.sh <dump>
```
Restores into a throwaway database, compares row counts for the key tables against the source, confirms the audit
append-only trigger came back and still blocks `UPDATE`, then drops the scratch database. **Run this monthly and after any
change to the backup process.**

## What is and is not covered
- Covered: all application data, including audit events and number sequences (so references stay gap-free after restore).
- Not covered: Redis (holds only cache, throttle counters and the Celery queue; outbox events are in PostgreSQL and are
  re-dispatched), `.env` secrets (store separately), uploaded files (none exist yet in Phase 1).
- Restoring an old dump loses everything after it. Point-in-time recovery (WAL archiving) is **not** configured: see KNOWN-GAPS.
- `MFA_ENCRYPTION_KEY` must be restored with the database: without it, enrolled users' TOTP secrets cannot be decrypted.

## Drill record
| Date | Environment | Result |
|---|---|---|
| 2026-11-14 | PostgreSQL 16.15 (dev VM), `aso_smoke` database, both migrations applied | Backup 1 file, checksum verified; restored into a scratch DB; row counts matched for `core_user`, `core_company`, `core_branch`, `core_auditevent`, `core_approvalrequest`, `core_numbersequence`; the audit trigger survived and rejected an `UPDATE`. **The dataset was tiny** (1 user, 1 company, 2 audit rows), so this proves the procedure and integrity checks, not restore time at scale. |
