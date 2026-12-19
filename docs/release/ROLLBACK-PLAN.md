# Rollback plan

Decide the rollback point **before** you deploy: a deployment that changes the database needs a fresh backup first.

## Before every release
1. Run `ops/backup.sh` (or Supabase backup) and copy the file off the server. Note the file name.
2. Check the backup restores: `ops/verify_restore.sh <file>` on a copy.
3. Note the current release (git commit) shown in Render.

## If the new release misbehaves but the database is fine
Render: open the service, pick the previous successful deploy, **Rollback**. Check the release's migration list first: if it only adds tables or columns, the previous code normally runs against the newer schema; if it removes or renames anything, use the database route below. This has not been rehearsed on the live host.

## If data is wrong
Do not restore over live data. First try the normal correction: **reverse** the posting, journal or movement. Reversal keeps the audit trail.

## If the database must go back
1. Stop the web service (no new writes).
2. Restore the chosen backup into a **new empty database** (`ops/restore.sh`), never over the live one.
3. Point `DATABASE_URL` at the restored copy and start the service. Run `python manage.py migrate` (a no-op when current).
4. Everything entered after the backup time is lost. List what must be re-entered (tills keep unsent sales on the device; check them before clearing anything).
5. Keep `MFA_ENCRYPTION_KEY` the same as before, or enrolled users cannot sign in with MFA.
6. Write down what happened and why.

## Who decides
The owner, with the accountant when money records are affected.
