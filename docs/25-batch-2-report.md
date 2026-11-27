# Batch 2 report (branch `batch-2`), in progress

Updated 2026-11-27. Built so far: customer screens, supplier bills and payments, sales quotations and customer orders, finance slice 1 (customer invoices and receipts), finance slice 2 (bank reconciliation). Passed, failed and not-run are listed separately.

## Built
- **Customers (office):** list, add, edit, points history, manual points correction.
- **Supplier bills and payments (accounts payable):** enter a bill against goods received (three-way match), price variance control, part and full payment, reversals, ageing of what we owe, new Supplier bills screen, and payable and price variance accounts on the purchasing accounts panel.

- **Sales quotations and customer orders:** write a quotation (live price list or typed price, company VAT rule, discount limit), edit while draft, mark sent, accepted or declined, expiry by date, convert an accepted quotation into an order once, take an order directly, fulfil or cancel an order with a reason. New Quotations and Customer orders screens under Sales. No stock or ledger effect (gaps 157-161).
- **Finance 1, receivables:** raise an invoice from a customer order (posts what customers owe, revenue and VAT), part or full receipts into cash or bank, reversals of both, ageing of what customers owe, and the receivable account setting. New Customer invoices screen (gaps 162-166).
- **Finance 2, bank reconciliation:** enter or paste a bank statement, match lines to ledger lines one-to-one, auto-match the obvious ones, book bank charges or interest from the statement, see outstanding items and the cleared-balance difference, finish only when everything matches and the books agree with the bank. New Bank reconciliation screen under Accounting (gaps 167-171).

## Passed
- Backend: 608 tests (11 bank service tests, 3 bank API tests, plus 594 earlier). Ruff clean, 17 import contracts kept, no migration drift (accounting 0002), OpenAPI valid and regenerated.
- Frontend: 172 tests (bank reconciliation 4). Type check clean, build OK, linter 0 errors (older warnings plus one set-state-in-effect warning on the bank screen).

## Failed
- Nothing failed in the final runs.

## Not run
- Live browser check of the new screens (including quotations, orders and invoices); an invoice posting against a closed fiscal period (not specifically tested); a real bank statement pasted from a bank export (only made-up rows tested); price-list-resolved quote price (only typed prices and the no-price refusal are tested); Windows scripts; tablet, Safari/Firefox, printer; GitHub CI; the Render and Supabase deployment (never run on the real services).

## Still to build
Rest of finance (period close, financial statements, withholding tax and tax returns); e-commerce with Paystack in test mode; warehouse operations; manufacturing; HR and payroll; dashboards and reports. Gaps 152-171 in KNOWN-GAPS.md.
