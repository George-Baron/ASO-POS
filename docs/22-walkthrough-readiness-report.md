# Aso ERP: Run-It-Yourself Readiness Report (stage "1B-setup")

Date: 2026-11-24.

## What was built
- `scripts/setup`, `scripts/dev`, `scripts/test` (shell) and `.ps1` PowerShell versions. README and Makefile no longer need Docker. `.env.example` is now the local-dev file; the production one is `.env.production.example`.
- API: `sales/posting-accounts/`, `inventory/accounts/` (neither had one, so a till sale or adjustment could never post from a clean install). Barcode rows now show the SKU.
- Screens: chart of accounts (CSV load), fiscal periods, sales accounts, inventory accounts, terminals, tills and displays (token once), cashier PINs, till rules and receipt text, barcodes, approval rules (with quick start).
- Fixes found by the live run: unit/category/brand/product create returned a 500; account pickers could be overwritten by a late load; narrow selects overlapped.

## Passed
- Backend 522 tests; ruff clean; 17 import contracts kept; migrations: no drift; OpenAPI valid.
- Frontend 140 tests; tsc clean; lint no errors; production build OK.
- `scripts/setup` run from a fresh copy against a fresh database (also run twice: safe to repeat); `scripts/dev` started both servers and printed the addresses.
- **Live walk-through (headless Chromium, real backend, real Postgres), doc 21 C1 to C9: all 12 steps passed, zero API errors**: MFA sign-in; branch/warehouse/location; unit/category/product/barcode; approval rules; chart/periods/accounts; adjustment +10 posted; price list live; PO received (stock 15); till paired, PIN sign-in, shift, cash sale; offline sale then sync; refund approved and paid, stock 13 to 14. Script: `e2e/walkthrough.cjs`.

## Failed
- Nothing failed in the final runs. Earlier failures (listed above) were fixed and re-run.

## Not run
- Windows and the PowerShell scripts (never executed). Real tablet, Safari, Firefox, receipt printer. GitHub CI. The installed home-screen app.
- Doc 21 steps are done through the screens, but by a script, not by a person.

## Needs you
- VAT rate and the accountant's chart review (tax stays at 0%).
- Real approval levels (the quick start lets one person approve their own work).
