# Step 9 report: quality, maintenance, suppliers, manufacturing, HR and payroll

Branch `step-9-quality-hr-mfg`. Built to doc 37. Nothing is seeded. No tax, payroll or statutory rate is built in.

## What was built
**Quality (new app `quality`).** Inspection plans (pass/fail checks, and measures whose lowest and highest limits you type). An inspection is opened for a product and quantity (once per source document), the inspector records the result, and every check must be answered. A failed inspection places a stock hold for that quantity at once (reason `inspection`), so the stock cannot be sold, issued or reserved, and opens a non-conformance. A non-conformance closes with a disposition. "Used as it is" releases the hold and needs a second person (the inspector who failed it cannot accept it) and the `quality.ncr.concession` permission. Major and critical ones close only after every corrective action is done and then verified by someone other than the person who did it.
**Suppliers (new app `suppliers`).** One profile per supplier: draft, submitted (needs at least one document), approved by someone other than the submitter, suspended with a reason. Documents with expiry (and an expiring-soon list), contracts. The scorecard is computed: on-time deliveries against the order's due date, quantity received against ordered, inspections passed. No history shows "No data yet". "Inspect receipt" opens one inspection per goods receipt line and is safe to repeat.
**Maintenance (new app `maintenance`).** Work orders on the shared asset register (`accounting.FixedAsset`): open, in progress, done or cancelled, with labour, parts and downtime. Preventive schedules make exactly one open order each time they fall due (a database rule backs this), and finishing a job moves the next due date by the interval.
**Manufacturing.** Recipe versions (`revise_bom`: a new version, the old one retired, existing orders keep their version, the route travels with it); work centres with a typed hourly cost; routes (ordered steps with setup and per-unit minutes); planned conversion cost per quantity.
**Planning (new app `planning`).** MRP run per branch: materials still to be issued on open production orders, against available stock (not held, not reserved) and open requests to buy. A shortage becomes one purchase request (`source = mrp`), never a purchase order. Re-running with the same key returns the same run; a later run does not ask twice for what an open request already covers.
**HR (new app `hr`).** Staff directory (the payroll employee list, with no pay or bank fields, behind `hr.directory.view`), attendance (one record per person per day), leave types you set, leave requests through the approval engine (balance checked, overlaps refused, the person asking never approves), recruitment (vacancies, candidates, stages, stops at the number of openings), training (expiry from the course), appraisals (only the reviewer writes; locked once submitted; only `hr.appraisal.manage` can see them).
**Payroll.** `reproduce_run`: works each payslip out again from the run's own reviewed rule set and stored figures and reports any that differ. New A4 payslip page (`.print-doc`) with a Payslip link on each line of a pay run.
**Import-linter.** 35 contracts kept (25 before; 10 added for the new apps).

## Tests
- Backend: **1082 passed, 0 failed** (full run, 2 min 38 s). New: quality 9, suppliers 5, maintenance 4, manufacturing step 9 5, planning 4, HR 9, payroll reproduction 1.
- Frontend: **318 passed, 0 failed** (11 new); `tsc` clean; production build OK; oxlint shows only the existing warnings.
- ruff clean; `lint-imports` 35 kept, 0 broken; `makemigrations --check` no changes; OpenAPI validation with `--fail-on-warn` clean.

Exit tests from doc 37, each a named test: failed inspection blocks allocation (`test_a_failed_inspection_quarantines_the_stock_and_blocks_allocation`); MRP shortage makes a requisition and no purchase order (`test_a_shortage_becomes_a_requisition_not_a_purchase_order`); production consumes and receives, ledger agrees with projection (`test_a_production_run_consumes_materials_...`); pay run cannot post without a reviewed rule set and the preparer cannot approve (existing payroll tests, still passing); old pay run reproduces exactly after a rule change (`test_an_old_pay_run_reproduces_exactly_...`); employee data limited by permission (`test_the_directory_never_carries_pay_or_bank_details`).

## Not run
Real browser, phone and paper-printing checks of the new screens; setup on real Windows; migrations on a copy of the live database; GitHub CI. The payslip was not printed on paper.

## Run it
```
cd backend
python manage.py migrate
python -m pytest -q
lint-imports
cd ../frontend && npx vitest run && npm run build
```
Then assign the new permissions to roles (gap 285), add an approval rule for `leave_request`, type in leave types, work centres and inspection plans.

## Gaps
Entries 285 to 296 in `docs/KNOWN-GAPS.md`.
