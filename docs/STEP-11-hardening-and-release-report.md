# Step 11 report: hardening and release

Branch `step-11-hardening-release` (built on Step 10). Date: 2026-12-18.

## What was built
- **Go-live check** (`apps/reports/selectors/release.py`, command `release_check [--strict]`, API `/reports/release-check/`, screen "Go-live check", permission `reports.release.view`): reads the chart review, tax and payroll rule review, roles, approval rules, tested backups, payment key mode (never the key), setup password still on the host, and host settings. Items only a person can confirm (doc 21 pass, device checks, UAT) always show "needs a signature".
- **Security tests** (`apps/core/tests/test_hardening.py`): every API route refuses an anonymous caller (routes are walked from the URL table; public ones are listed with reasons); a signed-in user with no role gets no rows from any list route and no server error; hostile text in filters is harmless; no secret or private key is committed (scans git files); production settings are safe (debug off, secure cookies, HTTPS redirect, HSTS); sign-in is rate limited at the production rate (10 per minute); downloads cannot be sniffed.
- **Dependency audit:** pip-audit found 7 vulnerabilities in Django 5.2.19. Pin moved to 5.2.20 and the full suite re-run. npm audit: 0.
- **Accessibility pass:** automated rules on 13 screens found real problems (empty table headers on action columns, 34 places). Fixed with visually hidden "Actions" headers; the phone card layout ignores them.
- **Backup and restore drill** (sandbox, existing `ops/` scripts) and **load test script** `ops/loadtest.py`.
- **Documents** in `docs/release/`: go-live checklist with sign-off, data load plan, rollback plan, support runbook.

## Exit evidence (doc 39): signed checklist
`docs/release/GO-LIVE-CHECKLIST.md` lists all 15 items, **all Open**. Nothing was signed or ticked for you.

## Results
- **Passed:** backend 1128 (full run 1127 passed, plus one contract test that failed on a test file importing a Step 10 module; moved, then re-run with the hardening and documents tests: 35 passed). Frontend 339 passed. tsc clean, build OK, ruff clean, import-linter 41 kept / 0 broken, migrations check clean, OpenAPI validation clean, pip-audit and npm audit clean.
- **Failed:** none after the fixes above.
- **Run in the sandbox only:** restore drill (3,000 customers and 3,000 audit rows, 1.3 MB dump, restore about 2 s, counts and audit trigger matched); load test (8 users, 20 s, 3 gunicorn workers, 2,255 read requests, 0 failed, median 52 ms, p95 102 ms, 112 requests/s).
- **Not run:** restore drill on Render/Supabase; load test at your real volume, with writes, or on the real host; device checks (Android, tablet, Safari, 80 mm printer, A4 print); UAT; real browser, keyboard-only, screen reader and colour contrast checks; setup.ps1 on Windows; real payments; GitHub CI; migrations on a copy of the live database; penetration test.

## Commands
```
cd backend
python -m pytest -q
python manage.py release_check --company 1 --strict
pip-audit -r requirements.txt
ruff check . ; lint-imports
cd ../frontend && npx vitest run && npm audit
ops/backup.sh <dir>   ;   ops/verify_restore.sh <dump>
python ops/loadtest.py --base https://<host> --email <you> --password <pw> --company 1 --users 10 --seconds 30
```

## Open for you
All 15 items in `docs/release/GO-LIVE-CHECKLIST.md`, plus known gaps 307 to 311.
