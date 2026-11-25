# Aso ERP: Status and What Is Left to Completion

Date: 2026-11-22. Written after the till receipts stage. Counts are from the last full runs: 518 backend tests and 133 frontend tests, all passing; ruff, 17 import-linter contracts, OpenAPI schema and migration drift checks clean. 127 known gaps are recorded in `docs/KNOWN-GAPS.md`.

## Not yet run by anyone (applies to everything below)
- A real tablet, Safari/iOS or Firefox, a real receipt printer, and the installed home-screen app.
- The frontend against a live backend. Frontend tests use mocked responses; backend tests use the real database.
- GitHub CI (first run still pending).
- One real-browser check exists: Chromium opened /till online, went offline, and reloaded from the cached shell.

## Built, tested in code, delivered
- Foundation: login, MFA, roles, branch scoping, approvals, audit, numbering.
- Catalogue, inventory ledger, adjustments with approval, pricing (levels, lists, formulas, history), thin accounting.
- Customers, loyalty structures (data only).
- Purchasing: suppliers, purchase orders with approval, goods receipts (stock in plus accrual, batch and expiry, reversal), purchasing screens.
- Till: pairing, cashier PIN sign-in (works offline), offline sale queue and sync, server-side price check, shifts and cash drawer, cash/card/transfer/split payments, line discounts with a company limit, receipts (print, provisional when offline), offline app shell, refused-sale review (till and office).
- Refunds with approval (back office): stock back at original cost, revenue and tax reversed.

## Left: POS go-live path
1. Till: voids; loyalty earn and redeem at checkout (with the offline per-terminal daily cap); refund button on the till (optional).
2. Tax rates and VAT: blocked until the accountant supplies the rate. The till charges 0% tax until then.
3. Accountant review of the chart of accounts (doc 08 section 7 checklist is still unticked).
4. Foundation close-out: admin screens (users, roles and permission matrix, branches, approval workflows), native setup scripts run on your computer, first CI run on GitHub.
5. Settings screens for the discount limit and receipt header/footer (API exists, no screen).
6. Hardening and release (stage 7): security review, backup and restore drill, load test, accessibility pass, real-browser and tablet testing, staging deployment, user acceptance, go-live checklist.

## Left: rest of the plan in doc 13 (not started)
- Stage 1C remainder: supplier invoices with three-way match, payment, landed cost, inspection and putaway, pick/pack/dispatch, cycle counts, shop-floor display.
- Stage 2: sales quotations and reservations, CRM, full loyalty (tiers, rewards, campaigns), e-commerce storefront with Paystack sandbox and oversell protection, logistics.
- Stage 3: full finance (receivables, payables, bank reconciliation, period close, statements, tax and WHT).
- Stage 4: manufacturing. Stage 5: HR and payroll (controlled). Stage 6: executive dashboards and reports.

## Decisions and inputs needed from you
- VAT rate and the accountant's review of the chart of accounts (blocks tax and go-live).
- Roles and approval levels review (defaults are editable).
- Which bank or card providers to support first (default: manual reference entry only).
- Whether a manager override for over-limit discounts is wanted.
