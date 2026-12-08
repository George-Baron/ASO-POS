# Aso ERP: Build Instruction, Step 11: Hardening and Release

Date: 2026-12-07.

## Work
Security review (permissions, injection, secrets, rate limits, dependency audit), backup and restore drill on the real host, load test at the user's expected daily transactions, accessibility pass, real tablet, phone and printer checks, user acceptance testing with the user's own staff, go-live checklist, data load plan (CSV imports only; nothing seeded), rollback plan, support runbook.

## Exit evidence
A signed checklist from the user covering: doc 21 pass list, accountant review of the chart of accounts and tax rule sets, roles and approval limits chosen, payment provider decision, backup restore drill result, device check results, and UAT sign-off. Anything not done is listed as open, not hidden.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
