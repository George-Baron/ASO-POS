# Aso ERP: Build Instruction, Step 9: Quality, Maintenance and Assets, Supplier Management, Manufacturing, HR and Payroll

Date: 2026-12-07. Canvas: Quality, Maint, Asset, Supplier, Mfg, Hr, Pay boards.

## Rules
1. Quality: inspection plans, non-conformance, corrective action, supplier quality; a failed inspection puts stock in quarantine.
2. Maintenance and assets: one asset register shared with Finance; work orders, preventive schedules; depreciation by Finance rules.
3. Supplier management: onboarding, documents, contracts, scorecards from receipt and quality data, not typed scores.
4. Manufacturing: BOMs with versions, routes, work centres, production orders, material issue and finished goods receipt through the stock ledger, MRP run, costing by the costing method that is on (FIFO).
5. HR: directory, attendance, leave, recruitment, training, appraisals; employee data limited by permission.
6. Payroll: rule sets (earnings, deductions, tax bands, statutory items) typed by the company from their accountant, versioned, reviewed by a different person, kept per pay run. No built-in rate. A pay run is calculated, approved by someone other than the preparer, posted as one balanced journal, then paid. Payment is a bank file or manual reference, never a live bank call.

## Exit tests
- Failed inspection blocks allocation of that stock.
- MRP shortage test creates a requisition suggestion, not a purchase order.
- Production order consumes materials and receives output; ledger and projection agree.
- Pay run cannot post without a reviewed rule set; preparer cannot approve.
- Old pay runs reproduce exactly after a rule change.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
