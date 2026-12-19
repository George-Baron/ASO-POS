# Step 7 — Sales, CRM and e-commerce

## Built
- **Credit:** a limit, payment days and a hold for each customer. A customer on hold cannot be ordered from or invoiced. An order that would pass the limit, or has a line discount above the company's allowed percent, goes to `awaiting_approval` through the one approval engine (a different person approves). No approval rule means refused (fail closed). It cannot be invoiced or picked until approved.
- **Price override:** a typed price different from the price resolver's needs `sales.price.override`.
- **Commission:** reps with a percent the company types in; a run counts the rep's till sales and invoices in the period, less completed returns; it is approved by another person, then posted (expense and payable). Posting never pays. Overlapping periods are refused.
- **CRM:** leads (duplicate warning on phone or e-mail, confirm to add anyway), advance, lose with a reason, convert to customer plus opportunity in one step; opportunities (win, lose with reason, open a quotation for a won one only).
- **Online shop:** delivery zones with a fee (zone required once any is active); fee in the total, booked to a delivery income account, no VAT. Stock is reserved when payment is confirmed; if it is gone the order stays paid with a payment issue and nothing posts. The same payment notice twice makes one order.
- **Driver delivery step:** pick lists can be delivered with who received them.
- **Screens:** Customer credit, Delivery zones, Sales reps and commission, Leads, Opportunities; shop checkout with zone and fee; order screens show waiting-for-approval and why; shop setup has the delivery income account.
- **Phone screens (works offline):** Pick, Count, Deliver, with scanning, a queue kept on the phone and a sync bar. Server refusals are shown and kept.
- **A4 documents** using `.print-doc`: customer invoice (`/customer-invoices/:id/print`) and delivery note with signature line (`/pick-lists/:id/print`). Fixed the print style so content inside `.print-doc` is visible.

## Tests
- **Passed:** backend 1022 (977 earlier + 45 new: orders 10, commission 9, shop 10, CRM 9, API 4, driver delivery 3), 0 failed. Frontend 294 (271 + 23: staff screens and A4 documents 15, phone screens 4, outbox 4). `ruff` clean, `lint-imports` 25 kept 0 broken, `makemigrations --check` clean, OpenAPI validates with no warnings, `tsc -b` clean, build OK, oxlint only the existing warning kinds.
- **Failed:** none at the end. One existing shop-settings test needed the new `delivery_income` field.
- **Not run:** the sandbox payment run (yours to do), real browser, real phone, paper printing of the A4 pages, responsive browser check of the new screens, escalation, migrations on a copy of the live database.

## Commands
```
cd backend
python manage.py migrate
python -m pytest -q
cd ../frontend
npx tsc -b && npx vitest run && npm run build
```
Known gaps 268–275 in `docs/KNOWN-GAPS.md`.

## You need to do
- Assign the new permissions to roles; add an approval rule for document type `sales_order` and `commission_run`.
- Type in each rep's commission percent and the commission accounts; set the delivery zones and fees and the delivery income account.
- Run the Paystack sandbox payment once, with a delivery zone, and check the order, reservation and journal.
- Print one invoice and one delivery note on A4 and look at them; try the phone screens on a real phone.
