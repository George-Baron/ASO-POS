# Step 1 report: units of measure and packaging (doc 28)

Branch: `batch-2` (commits after 734326b). Date: 2026-12-10.

## What was built
- **Catalog**: `Packaging` (name, code, pack size/factor, own barcode, may be sold, may be bought, defaults, active). Units now say whether fractions are allowed. A pack barcode shares the single barcode-uniqueness rule (also against SKUs). A scan returns the item and the pack. Existing barcodes that counted for more than one unit are turned into packs by a migration (idempotent).
- **Pack API**: `/api/v1/packagings/` (list, create, edit, switch off). Changing a pack size needs a reason and is audited.
- **Pricing**: a price list item can be for a pack, with its own tiers counted in packs. Mark-up and margin on a pack use cost x pack size. Below-cost is judged on the pack cost. A pack with no price of its own is derived from the piece price and labelled so. History records the pack. A pack and a dozen of equal size have separate prices.
- **Sales**: a till line can be a pack. Quantity and price are per pack, stock leaves in base units, the line keeps a snapshot (pack, name, size, base quantity). Returns and voids put back base units (this would have been wrong without the change). Existing lines are backfilled as size 1.
- **Offline till**: the catalogue download carries packs with prices; the sale carries the pack size the till saw; a changed size refuses the sale into Refused till sales; a retry is idempotent.
- **Purchasing**: purchase orders and goods receipts in packs; stock in at the per-piece cost; over-receipt judged in base units; receiving loose pieces against a carton order works.
- **Screens**: Pack sizes (Products department), Units shows fractions, till pack choice per line, pack barcode scan adds one pack, refused-sale help texts.

## Tests
- **Passed**: backend 870 (one full run at the end). Frontend 223 of 223. Ruff clean. Import contracts 25 kept. No pending migrations. OpenAPI schema validates.
- **Failed**: none at the end. Earlier in the step a migration test found that the sale-line backfill would have failed on a database with real sales (append-only trigger); fixed and tested.
- **Not run**: the migrations on a copy of your live database; the screens in a real browser; the till on a real tablet or with a real scanner; offline carton sync against a real device; GitHub CI.

## Not done in this step (see KNOWN-GAPS 224-230)
Quotations, customer orders, bills screens, transfers, adjustments, counts, pick lists, online orders and reports in packs; product import pack columns; packaging price editor; pack picker on purchase screens; approval-engine routing for pack size changes.

## Run it
```
cd backend
python -m pytest -o addopts="" -q
python manage.py migrate
cd ../frontend
npx vitest run
```
