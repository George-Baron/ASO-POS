# Aso ERP: Build Instruction, Step 10: BI, Documents, Integration and API

Date: 2026-12-07.

## Rules
1. Report builder: measure, grouping, period; saved definitions; all figures read posted records; metric definitions written once. Export to Excel and PDF; scheduled reports saved to the library until a mail provider is connected.
2. Dashboards show "No data yet" for empty tiles; never sample numbers.
3. Document library: versions, access by role and branch, retention rules set by the company.
4. API: keys with scopes, shown once, stored hashed; rate limits; webhooks signed, retried with backoff, idempotent by event id; integration log with request id.
5. Import and export jobs report row-level errors and can be rerun safely.

## Exit tests
- A report total equals the ledger or stock projection it claims to show.
- A revoked key is refused at once.
- Webhook retry delivers once to a consumer that dedupes by event id.
- A user without payroll permission gets refused on a payroll report through the API.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
