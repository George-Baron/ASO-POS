# Step 3 report: inventory depth (doc 31)

## Built
- **Availability**: available = on hand − reserved − held; expired batches count as nothing. Reservations and holds are append-only events. A per-(branch, item) lock makes two reservations for the last unit safe: exactly one succeeds.
- **FEFO / FIFO**: items that track expiry are picked earliest-expiry first, others oldest first. Every pick is recorded. Expired or held stock is never allocated.
- **POS now sells batch-tracked items**: the till picks FEFO/FIFO from its own location and records which batches each sale line used.
- **Holds / quarantine**: held stock stays on hand but cannot be reserved, picked, sold or transferred out. Release needs a reason; above a company-set value a second, different person with the approve permission is required.
- **Recalls**: hold all remaining stock of named batches in every branch; trace every movement and sales by customer; close needs a note and no open holds.
- **Replenishment**: suggestions from reorder level, lead time, sales rate and stock already on order; creates a **requisition**, never a purchase order.
- **Returns to supplier**: against the original receipt, capped in base units, reason required, idempotent, journal Dr GRNI / Cr Inventory at stock cost, status "credit expected".
- **Product finder**: scan or type; packs, bins, availability; read-only.
- **Screens**: Product finder, Holds and quarantine, Recalls, What to reorder (Inventory menu, "Control").
- New permissions (admin only until assigned): inventory.reservation.manage, inventory.hold.manage, inventory.hold.approve, inventory.recall.manage, purchasing.requisition.manage, purchasing.return.create.

## Tests
| | Passed | Failed | Not run |
|---|---|---|---|
| Backend (pytest) | 935 | 0 | none skipped |
| Frontend (vitest) | 250 | 0 | |
| ruff, import-linter (25 kept, 0 broken), makemigrations --check, OpenAPI validate, `tsc -b`, build | all clean | | |
| oxlint | 0 errors, warnings only (same kind as existing pages) | | |

Exit tests covered: concurrent last-unit reservation (threaded); FEFO earliest expiry, expired never allocated; quarantined stock on hand but not available; recall holds the batch and traces sales by customer; the person who counted cannot approve the adjustment (`sod_creator`).

**Not run**: real browser, tablet, scanner; migrations on a copy of the live database; GitHub CI.

## Commands
Backend: `python -m pytest -q` · `ruff check .` · `lint-imports`. Frontend: `npx tsc -b` · `npx vitest run` · `npm run build`.

## Gaps
See KNOWN-GAPS 238–246.
