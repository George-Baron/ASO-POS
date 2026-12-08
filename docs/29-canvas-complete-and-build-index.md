# Aso ERP: Interface Canvas Complete, and Index of Build Instructions

Date: 2026-12-07. Canvas: 115 boards (version 43) covering all 19 departments. All are layout only with placeholder rows, except 10 clickable simulators: till, markup calculator, packaging price editor, journal balance check, loyalty rules, production costing, tax bands tester, CRM forecast, report builder and commission calculator. Two are phone layouts (warehouse worker, driver proof of delivery).

## What the canvas is not
- Not responsive: boards are fixed 1280x800 desktop frames. Responsive behaviour is a build requirement in doc 33.
- Not functional: nothing saves, searches or approves. Working screens come from the build chat.

## Build instruction index (run in order; each ends only when its exit tests pass)
| Doc | Step | Topic |
|---|---|---|
| 28 | 1 | Multiple UOM and packaging engine |
| 30 | 2 | POS completion |
| 31 | 3 | Inventory depth |
| 32 | 4 | Administration, security, settings, PWA |
| 33 | 5 | Responsive layouts and device checks (cross-cutting) |
| 34 | 6 | Workflow unification and approvals centre |
| 35 | 7 | Sales, CRM and E-commerce |
| 36 | 8 | Finance completion |
| 37 | 9 | Quality, Maintenance and Assets, Supplier Management, Manufacturing, HR and Payroll |
| 38 | 10 | BI, documents, integration and API |
| 39 | 11 | Hardening and release |
Step 0 (prove it runs, doc 21) comes before all of them.

## Rules that apply to every step
Nothing seeded. No Docker. One posting engine, one stock ledger in base units, one approval engine, one price resolver. Preparer never approves. Closed periods refuse posting. Honest status: not-run is reported as not-run. Real payments, bank calls, tax and payroll rates stay off until the user supplies and reviews them.
