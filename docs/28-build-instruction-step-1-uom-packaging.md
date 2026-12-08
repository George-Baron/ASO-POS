# Aso ERP: Build Instruction, Step 1: Multiple UOM and Packaging Engine

Date: 2026-12-07. For the build chat. Plan: doc 27. Read docs 15 and 16 first. Package: `inventory.packaging`, with pricing integration in `inventory.pricing`. Nothing seeded; no Docker; import-linter contracts stay.

## Rules
1. Each product has a base unit and any number of packaging records, defined per product. No global quantities.
2. A packaging record holds: name, code, barcode (unique company-wide, shared uniqueness with product barcodes), quantity in base units (exact decimal, greater than zero), purchase allowed, sales allowed, default sales unit, default purchase unit, active, optional own price.
3. Stock and price stay separate. Stock deduction is quantity x factor in base units. A pack of 12 and a dozen may have equal factors and different prices.
4. Pricing per packaging: its own price rule (markup %, fixed amount, margin %, fixed price), optionally by customer group, channel, branch and effective dates; resolved by the one `resolve_price` service, extended to take (product, packaging, branch, channel, customer group, date). Result names the rule applied. Below-cost block uses cost x factor.
5. Every transaction line (sale, return, quote, order, purchase order, goods receipt, transfer, adjustment, count, pick, online order) stores: packaging id and name, quantity, factor at that moment, base quantity, unit price, total, rule applied. Historical lines never change when packaging or price is edited (immutable snapshot).
6. The stock ledger stays in base units only.
7. Barcode scan resolves to product plus packaging; a pack barcode on the till adds one pack.
8. Existing lines migrate as packaging "base unit" with factor 1, no data loss; migration reversible and tested on a copy with data.
9. Packaging changes (factor, deactivation) go through the pricing approval path when the product has stock or open documents; deactivated packaging still shows on old documents.
10. Offline till: catalogue sync carries packaging and prices; server re-checks price and factor on upload; a changed factor creates a conflict record, not silent repricing.

## Build order, tests first
1. Models, constraints (factor > 0, unique codes and barcodes), migration with backfill.
2. Conversion service (to base, from base, rounding rules; reject fractional base result unless the base unit allows decimals).
3. Price rules per packaging and resolution; price history append-only.
4. Wire into till sale, quotations, orders, purchase orders, goods receipt, transfers, adjustments, online shop, reports.
5. Screens: packaging tab on product, packaging price editor and matrix, UOM picker at till, quotation, PO and receipt lines; empty states, no sample figures.
6. Product import with packaging columns, validation and error report.

## Exit tests (passed, failed, not-run listed separately)
- Carton of 144 sold: stock falls by 144 base; dozen of 12: 12; pack of 6: 6.
- Pack of 12 and dozen have different prices; changing one never changes the other.
- Property test: for any factor and quantity, base quantity equals quantity x factor and ledger totals equal projection.
- Edit factor or price after a sale: old sale lines, receipts and reports unchanged.
- Duplicate packaging barcode refused, also against product barcodes.
- Same retried sale (terminal_id, client_txn_id) with packaging: one stock move set, one journal.
- Offline carton sale syncs once; factor changed meanwhile gives a conflict record.
- Purchase in cartons, sell in pieces: stock and cost per piece correct, landed cost split by base quantity.
- Below-cost price on a packaging is blocked or flagged.
- A user outside the branch cannot see its stock or prices; unauthorised user cannot edit packaging.
- Existing 818 backend and 209 frontend tests still pass.

## Report
Phase 1 report format; list exact commands run. Mention what you could not run in a real browser.
