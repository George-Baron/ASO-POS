# Batch 2 report (branch `batch-2`), in progress

Written 2026-11-26. Built so far: customer screens, supplier bills and payments. Passed, failed and not-run are listed separately.

## Built
- **Customers (office):** list, add, edit, points history, manual points correction.
- **Supplier bills and payments (accounts payable):** enter a bill against goods received (three-way match), price variance control, part and full payment, reversals, ageing of what we owe, new Supplier bills screen, and payable and price variance accounts on the purchasing accounts panel.

## Passed
- Backend: 557 tests (12 bill and payment tests, one API round trip). Ruff clean, 17 import contracts kept, no migration drift, OpenAPI valid and regenerated.
- Frontend: 162 tests (customers 2, supplier bills 2). Type check clean, build OK, linter 0 errors.

## Failed
- Nothing failed in the final runs.

## Not run
- Live browser check of the new screens; Windows scripts; tablet, Safari/Firefox, printer; GitHub CI; the Render and Supabase deployment (never run on the real services).

## Still to build
Sales quotations and orders; full finance (receivables, bank reconciliation, period close, statements, tax); e-commerce with Paystack in test mode; warehouse operations; manufacturing; HR and payroll; dashboards and reports. Gaps 152-156 in KNOWN-GAPS.md.
