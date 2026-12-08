# Aso ERP: Build Instruction, Step 2: POS Completion

Date: 2026-12-07. For the build chat. After doc 28 passes. Canvas boards: Pos, PosShift, PosReturns, PosHeld.

## Rules
1. Till sells by packaging (doc 28): scan a pack barcode adds one pack; a picker lets the cashier change unit; line shows quantity, packaging, price and rule applied.
2. Voids: before payment a line void is allowed with a reason; after payment only through return or reversal. Void reasons and counts per cashier are reported.
3. Hold and recall: a held sale reserves no stock; recall re-prices only if the user accepts, otherwise it keeps the held prices and shows a warning.
4. Returns and refunds from the till: reference to the original sale line, quantity cap at what was sold minus already returned, refund method, approval above a limit set later.
5. Shifts and cash drawer: open with counted float, cash in and out with reason, close with counted cash; difference is posted, never hidden. Close needs a second person above a variance limit set later.
6. Loyalty at checkout: earn and redeem per the loyalty spec; offline redemption capped per terminal per day (default); redemption is a negative ledger entry, never a price edit.
7. Payments: cash, transfer and card as manual reference entry or typed approval code. No real terminal or bank call.
8. Offline: sales, holds, voids and shift events queue in IndexedDB and sync idempotently on (terminal_id, client_txn_id). Server re-checks price, factor and stock; a conflict becomes a record for a person to resolve.
9. Receipts print through the browser print path; reprint is logged as a copy.

## Build order, tests first
Void and hold rules, shift model and variance posting, return engine, loyalty hook, UOM picker, offline queue changes, then screens and receipts.

## Exit tests
- Offline carton sale syncs once; replay creates no second sale or journal.
- Shift with counted cash different from expected posts a variance journal and shows who closed.
- Return cannot exceed sold quantity; return of a packaging restores factor-correct base stock.
- Loyalty redeem offline above the daily cap is refused at the till and again on sync.
- Retry of a failed sync after a server restart does not duplicate.
- A cashier outside the branch cannot open its till.
- Existing tests still pass.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
