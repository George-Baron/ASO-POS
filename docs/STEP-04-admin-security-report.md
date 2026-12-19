# Step 4 report: administration, security, settings, PWA (doc 32)

## Already there from earlier steps (checked, not rebuilt)
Users and invitations (no passwords shown), roles, role assignment by branch, approval rules, audit trail, two-step sign-in, lockout, company/branch/warehouse/location setup, fiscal periods. Nothing seeded.

## Built in this step
- **Temporary and delegated access**: assignments can have an end time and a reason; after it they grant nothing but stay as history. "Lend a role" needs its own permission, a reason, an end date within 90 days, and you can only lend permissions you hold yourself.
- **Closing a branch**: with a reason; refuses new transactions (`branch_closed`) while history, reading and administration continue; reopen with a reason. The Active box can no longer be edited by hand.
- **Unlock a locked user** and **sign a user out everywhere**, both audited and scoped.
- **Access review** screen (who holds what, where, until when, lent by whom, two-step on/off, last seen) and **Permission matrix** screen; **role change history** (what was added or removed, by whom).
- **Backups**: take a backup (pg_dump with checksum), **test restore** into a scratch database (table count compared, logged), "Never tested" marking and a warning, **restore needs a reason and a different second person**, restore command that refuses unapproved requests and the live database by default.
- **System status** (email/SMS provider connected or not).
- **PWA**: the till shell no longer swaps itself mid-sale; an "A new version is ready, Update now / Later" prompt appears and the new version takes over only on the person's tap.

## Tests
| | Passed | Failed | Not run |
|---|---|---|---|
| Backend (pytest) | 957 | 0 | — |
| Frontend (vitest) | 262 | 0 | — |
| ruff, import-linter (25 kept), makemigrations check, OpenAPI validate, `tsc -b`, build | clean | | |
| oxlint | warnings only, no errors | | |

Exit tests: admin creates user/role in screens (existing tests); each new screen has an allowed-and-refused test; user outside a branch refused through the API (`test_user_outside_a_branch_is_refused...`); closed branch refuses a sale and keeps it (`test_closed_branch.py`); backup, test restore and an approved restore into a copy all ran against real PostgreSQL tools.

**Not run**: real browser, tablet or phone (install, offline shell, update prompt); restore on Render/Supabase; scheduled backup on a timer; GitHub CI.

## Commands
`python manage.py backup_db --test` · `python manage.py restore_backup <id> --target <copy_db>` · tests as in earlier reports.

## Gaps
KNOWN-GAPS 247–255.
