# Step 10 report: reports, documents, integration

Branch `step-10-bi-documents-integration` (built on Step 9). Date: 2026-12-17.

## What was built
- **Report builder** (`apps/reports`): six measures (ledger revenue, ledger expenses, stock value, payroll net, payroll total cost, net sales), grouped by month, branch, account and similar; period presets or two dates; CSV, Excel and PDF export (formula-neutralised); saved definitions; schedules that run as the owner, save the file to the Document library, and record an error per schedule. Every measure needs its own permission, including through the API. Command: `run_scheduled_reports`.
- **Dashboard honesty:** the dashboard now returns `has_data` flags and shows "No data yet" instead of a zero that looks like a result. No sample numbers anywhere.
- **Document library** (`apps/documents`): upload with type allow-list and 10 MB limit, SHA-256, versions never overwritten, access by permission, branch and role (hidden documents answer "not found"), download with nosniff, retention rules typed in by the company (no days built in), deletion refused before the keep-until date.
- **Integration** (`apps/integration`): API keys (shown once, stored hashed, scopes limited to what the creator holds, also limited by the creator's permissions on every call, per-key rate limit with 429, checked in the database each request so revocation is immediate); signed webhooks (HMAC-SHA256 over timestamp and body, https and public addresses only, one delivery row per event per endpoint, backoff 1 min, 5 min, 30 min, 2 h, 12 h then "failed", manual resend); integration log with request id for calls received and messages sent. Approval decisions publish events through the outbox. Command: `deliver_webhooks`.
- **Import and export** (`apps/datajobs`): CSV import for customers, suppliers and products through the normal services (so their rules and permissions apply), row-level errors stored and shown, natural-key skip so a rerun creates nothing twice, templates, CSV export of the same master data (formula-neutralised, needs both the export permission and the view permission).
- **Screens:** Report builder, Document library, API keys, Webhooks, Integration log, Import and export; dashboard "No data yet". Routes and department tiles added (Reports, Settings).
- 6 new import-linter contracts. New pins: `openpyxl==3.1.5`, `reportlab==5.1.3`.

## Exit tests (doc 38)
| Exit test | Result |
|---|---|
| Report total equals the ledger / stock projection | Passed (`test_builder.py`) |
| Revoked key refused at once | Passed (`test_a_revoked_key_is_refused_at_once`) |
| Webhook retry delivers once to a consumer that dedupes by event id | Passed (`test_webhook_retry_delivers_once...`) |
| User without payroll permission refused on a payroll report through the API | Passed (builder and API) |

## Results
- **Passed:** backend 1111 (full run: 1110 passed, then the one OpenAPI test failed on a duplicate serializer name and a missing key-auth schema; both fixed and the test re-run: passed). Frontend 325 passed (49 files). `tsc` clean, production build OK, ruff clean, import-linter 41 kept / 0 broken, migrations check clean, OpenAPI validation clean with warnings as errors. oxlint: only the pre-existing set-state-in-effect warnings.
- **Failed:** none after the fix above.
- **Not run:** screens in a real browser or phone; real outbound webhook delivery to a live receiver; Render cron jobs; migrations on a copy of the live database; scheduled reports on Render.

## Run it
```
cd backend
python -m pytest -q apps/reports apps/documents apps/integration apps/datajobs
python manage.py run_scheduled_reports      # daily cron on Render
python manage.py deliver_webhooks           # every minute on Render
cd ../frontend && npx vitest run src/pages/step10Desks.test.tsx
```
External API example: `curl -H "Authorization: Api-Key <key>" https://<host>/api/v1/ext/ping/`

## Open for you
- Give the new permissions (documents, report builder, integration, import/export) to roles; check each role's scope.
- Add the two Render cron jobs above.
- Type in document retention days per category.
- Known gaps 297 to 306 in `docs/KNOWN-GAPS.md`.
