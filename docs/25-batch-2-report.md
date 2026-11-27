# Batch 2 report (branch `batch-2`), in progress

Updated 2026-11-27. Built so far: customer screens, supplier bills and payments, sales quotations and customer orders. Passed, failed and not-run are listed separately.

## Built
- **Customers (office):** list, add, edit, points history, manual points correction.
- **Supplier bills and payments (accounts payable):** enter a bill against goods received (three-way match), price variance control, part and full payment, reversals, ageing of what we owe, new Supplier bills screen, and payable and price variance accounts on the purchasing accounts panel.

- **Sales quotations and customer orders:** write a quotation (live price list or typed price, company VAT rule, discount limit), edit while draft, mark sent, accepted or declined, expiry by date, convert an accepted quotation into an order once, take an order directly, fulfil or cancel an order with a reason. New Quotations and Customer orders screens under Sales. No stock or ledger effect (gaps 157-161).

## Passed
- Backend: 579 tests (18 quotation and order service tests, 4 API tests, plus 557 earlier). Ruff clean, 17 import contracts kept, no migration drift (sales 0013), OpenAPI valid and regenerated.
- Frontend: 165 tests (quotations and orders 3). Type check clean, build OK, linter 0 errors (3 older warnings).

## Failed
- Nothing failed in the final runs.

## Not run
- Live browser check of the new screens (including quotations and orders); price-list-resolved quote price (only typed prices and the no-price refusal are tested); Windows scripts; tablet, Safari/Firefox, printer; GitHub CI; the Render and Supabase deployment (never run on the real services).

## Still to build
Full finance (receivables, bank reconciliation, period close, statements, tax); e-commerce with Paystack in test mode; warehouse operations; manufacturing; HR and payroll; dashboards and reports. Gaps 152-161 in KNOWN-GAPS.md.
