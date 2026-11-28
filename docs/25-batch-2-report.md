# Batch 2 report (branch `batch-2`), in progress

Updated 2026-11-28. Built so far: customer screens, supplier bills and payments, sales quotations and customer orders, finance slice 1 (customer invoices and receipts), finance slice 2 (bank reconciliation), finance slice 3 (period close, income statement, balance sheet, year-end close), the online shop with Paystack in test mode, and warehouse operations slice 1 (stock transfers, cycle counts) and landed cost. Passed, failed and not-run are listed separately.

## Built
- **Customers (office):** list, add, edit, points history, manual points correction.
- **Supplier bills and payments (accounts payable):** enter a bill against goods received (three-way match), price variance control, part and full payment, reversals, ageing of what we owe, new Supplier bills screen, and payable and price variance accounts on the purchasing accounts panel.

- **Sales quotations and customer orders:** write a quotation (live price list or typed price, company VAT rule, discount limit), edit while draft, mark sent, accepted or declined, expiry by date, convert an accepted quotation into an order once, take an order directly, fulfil or cancel an order with a reason. New Quotations and Customer orders screens under Sales. No stock or ledger effect (gaps 157-161).
- **Finance 1, receivables:** raise an invoice from a customer order (posts what customers owe, revenue and VAT), part or full receipts into cash or bank, reversals of both, ageing of what customers owe, and the receivable account setting. New Customer invoices screen (gaps 162-166).
- **Finance 2, bank reconciliation:** enter or paste a bank statement, match lines to ledger lines one-to-one, auto-match the obvious ones, book bank charges or interest from the statement, see outstanding items and the cleared-balance difference, finish only when everything matches and the books agree with the bank. New Bank reconciliation screen under Accounting (gaps 167-171).
- **Finance 3, period close and statements:** periods close in order and not while a bank statement ending in them is unreconciled; close check and reopen on screen; income statement for any range; balance sheet as at any date (always balances, with current earnings shown until the year is closed); year-end close into a chosen retained earnings account. New Period close and statements screen under Accounting (gaps 172-175).
- **Online shop (storefront):** products marked "Sell online" appear on a public page at /shop/<company code> with the live price list price and real stock. Cart and checkout re-price everything on the server, then send the customer to Paystack. An order counts as paid only after Paystack's signed confirmation (or the server re-checking with Paystack); repeated or forged messages cannot pay an order twice, and wrong amounts are flagged, never posted. Paid orders post like till sales (stock, cost of sales, revenue, VAT, bank). Office screens: Online orders (retry posting, dispatch, delivered, cancel unpaid) and Online shop settings. Delivery fee deferred (gaps 176-181).
- **Warehouse operations, slice 1:** move stock between bins of a branch (putaway, re-binning, replenishing) with reversal; cycle counts per location (blind by default, expected quantities hidden while counting, stock-moved-during-count protection, differences sent for approval as an ordinary stock adjustment). New Stock transfers and Cycle counts screens under Inventory (gaps 182-185).
- **Landed cost:** add freight, duty or clearing charges to a goods receipt after the fact, spread by value or quantity; raises the cost of stock still on hand, expenses the part already sold (to a cost of sales account you pick), one balanced journal entry; reversal only while none of that stock has moved. New Landed costs screen under Purchasing (gaps 186-187).

## Passed
- Backend: 695 tests (21 landed cost tests, 30 warehouse tests, 23 online shop tests, plus 621 earlier). Ruff clean, 17 import contracts kept, no migration drift, OpenAPI valid and regenerated.
- Frontend: 186 tests (landed cost 2, warehouse 3, online shop 5). Type check clean, build OK, linter 0 errors (older warnings only).

## Failed
- Nothing failed in the final runs.

## Not run
- Live browser check of the new screens (including quotations, orders, invoices and the shop); an invoice posting against a closed fiscal period (not specifically tested); a landed cost on a real receipt with sales in between through the screens (service tests cover it); an approved count adjustment posted through the screens end to end (the service test does it); a real Paystack sandbox payment (the Paystack calls are tested with stand-ins; signature check is tested with a real HMAC); the shop pages in a real browser; a real bank statement pasted from a bank export (only made-up rows tested); price-list-resolved quote price (only typed prices and the no-price refusal are tested); Windows scripts; tablet, Safari/Firefox, printer; GitHub CI; the Render and Supabase deployment (never run on the real services).

## Still to build
Rest of finance (withholding tax and tax returns, once you supply the rules and rates; cash flow statement); warehouse operations slice 2 (pick/pack/dispatch, branch-to-branch transfers with in-transit stage, putaway rules); manufacturing; HR and payroll; dashboards and reports. Gaps 152-187 in KNOWN-GAPS.md.
