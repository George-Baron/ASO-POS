# Batch 2 report (branch `batch-2`), in progress

Updated 2026-11-27. Built so far: customer screens, supplier bills and payments, sales quotations and customer orders, finance slice 1 (customer invoices and receipts). Passed, failed and not-run are listed separately.

## Built
- **Customers (office):** list, add, edit, points history, manual points correction.
- **Supplier bills and payments (accounts payable):** enter a bill against goods received (three-way match), price variance control, part and full payment, reversals, ageing of what we owe, new Supplier bills screen, and payable and price variance accounts on the purchasing accounts panel.

- **Sales quotations and customer orders:** write a quotation (live price list or typed price, company VAT rule, discount limit), edit while draft, mark sent, accepted or declined, expiry by date, convert an accepted quotation into an order once, take an order directly, fulfil or cancel an order with a reason. New Quotations and Customer orders screens under Sales. No stock or ledger effect (gaps 157-161).
- **Finance 1, receivables:** raise an invoice from a customer order (posts what customers owe, revenue and VAT), part or full receipts into cash or bank, reversals of both, ageing of what customers owe, and the receivable account setting. New Customer invoices screen (gaps 162-166).

## Passed
- Backend: 594 tests (13 receivables service tests, 2 API tests, plus 579 earlier). Ruff clean, 17 import contracts kept, no migration drift (sales 0014, 0015 append-only triggers), OpenAPI valid and regenerated.
- Frontend: 168 tests (customer invoices 3). Type check clean, build OK, linter 0 errors (older warnings only).

## Failed
- Nothing failed in the final runs.

## Not run
- Live browser check of the new screens (including quotations, orders and invoices); an invoice posting against a closed fiscal period (not specifically tested); price-list-resolved quote price (only typed prices and the no-price refusal are tested); Windows scripts; tablet, Safari/Firefox, printer; GitHub CI; the Render and Supabase deployment (never run on the real services).

## Still to build
Rest of finance (bank reconciliation, period close, financial statements, withholding tax and tax returns); e-commerce with Paystack in test mode; warehouse operations; manufacturing; HR and payroll; dashboards and reports. Gaps 152-166 in KNOWN-GAPS.md.
