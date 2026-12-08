# Aso ERP: Build Instruction, Step 3: Inventory Depth

Date: 2026-12-07. Canvas: Inventory boards 2b to 2s.

## Rules
1. Reservations: a sale order, online order or transfer reserves available stock by base quantity; available = on hand minus reserved minus held minus quarantined. Reservation and release are ledger-style events, never edits.
2. FEFO allocation for batch or expiry products; FIFO otherwise. Allocation picks bins and batches and records them on the pick.
3. Inspection hold and quarantine: held stock cannot be reserved, picked or sold; release needs a reason and, above a limit set later, a second person.
4. Replenishment: suggestions from reorder point, lead time and sales rate; a suggestion becomes a requisition, never a purchase order by itself.
5. Returns to supplier: against the original receipt, base quantity capped, credit note expected.
6. Recalls: one action holds all stock of the named batches and lists where each unit went (receipts, transfers, sales) so customers can be contacted.
7. Stocktake: freeze or cycle count, mobile counting, variance report, adjustment through the approval engine.
8. Product finder: scan or type, returns packaging, bins, availability, nothing editable.
9. Units of measure, zones and bins start empty; CSV import optional with an error report.

## Exit tests
- Two concurrent reservations for the last unit: exactly one succeeds.
- FEFO picks the earliest-expiry batch; expired stock is never allocated.
- Quarantined stock appears on hand but not available.
- Recall of a batch holds remaining stock and traces sales by customer.
- Count adjustment cannot be approved by the person who counted.
- Ledger totals equal the stock projection after every test.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
