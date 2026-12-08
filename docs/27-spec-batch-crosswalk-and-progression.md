# Aso ERP: December Spec Batch, Crosswalk and Progression to Completion

Date: 2026-12-07. Replaces the stage list in doc 13 as the working order. Sources: the 20 department specs sent 2026-12-06, build reports docs 20, 22, 24, 25, 26. Nothing here claims a feature works; "built" means the build chat reports it passed its own tests (818 backend, 209 frontend as of doc 25). Not yet run by anyone: live browser check of batch 2 screens, Windows scripts, tablet/Safari/printer, GitHub CI, Render/Supabase deployment, real Paystack sandbox payment.

## 1. Spec statements overruled by your standing decisions
| Spec says | We do |
|---|---|
| Inspect the existing repo, preserve Akerele/Omole/Tejuosho branches and HRA-HRE 105 bins (inventory acceptance tests 12, 13) | Nothing is seeded. Those tests become: "a company can create branches, zones and bins itself, and import a CSV of them." |
| Existing Hatchable data/tables | Hatchable is out of scope. No migration of its data. |
| Roles and approval levels, long lists in each spec | Deferred. Defaults stay editable. Two-level approval quick start exists (doc 24). |
| Docker mentions | None. Native scripts and Render/Supabase (doc 26). |
| Costing "FIFO or weighted average" | FIFO on; Average and Standard built but off. |
| Real payments, bank/terminal calls | Test mode and manual reference entry only until you authorise a provider. |

## 2. Crosswalk: each department against the real build state
Status: Done = built and tested in code. Partial = some of the spec. Open = not started.

| Department | State | What the new spec adds that is still open |
|---|---|---|
| Inventory | Partial | **Multiple UOM and packaging (critical, open).** Command centre metrics (partial: valuation, low stock), reservations and FEFO allocation, replenishment suggestions and requisitions, returns to supplier, quality quarantine, product finder, mobile counting, role workspaces, sidebar A-N, product import with error report, attachments, alternative barcodes |
| Pricing | Partial | Packaging price editor and per-pack markup rules, channel and customer-group pricing, promotions, price approval centre, bulk update by Excel, tax-inclusive option |
| Warehouse and Logistics | Partial | Inspection hold, vehicles, drivers, routes, proof of delivery, shop-floor display |
| Purchasing | Partial | Requisitions, quotation comparison (check), approval ladder, supplier returns |
| Supplier and Vendor Management | Open | Supplier scorecards, contracts, onboarding, performance, documents |
| POS | Partial | Voids, loyalty earn and redeem at checkout, refund button on till, hold and recall, UOM selection at till |
| Sales and CRM | Partial | Quotation to paid exists; reservation tied to picking, CRM leads, calls, follow-ups |
| E-commerce | Partial | Delivery fee, customer accounts, promotions, return flow, real sandbox payment run |
| Accounting and Finance | Partial | Withholding tax, tax returns, cash flow statement, expenses, petty cash, fixed assets, budgets (rules from your accountant) |
| Manufacturing/MRP | Partial | Routes, work centres, MRP planning run, capacity, co-products |
| HR and Payroll | Partial | Attendance, leave, recruitment, training, appraisals; payroll rates still yours |
| Quality Management | Open | Inspection plans, non-conformance, CAPA, supplier quality, certificates (manufacturing has simple checks only) |
| Maintenance and Assets | Open | Asset register, depreciation, work orders, preventive schedules |
| Business Intelligence | Partial | Reports and dashboard exist; report builder, scheduled reports, Excel/PDF export |
| General Administration and DMS | Open | Document store with versions and access, templates, correspondence |
| Security, Governance, Compliance | Partial | Audit exists; add session management, policy screens, data retention, access review |
| Integration and API | Open | API keys, webhooks, import/export jobs, integration log |
| System Admin / mobile / PWA | Partial | Admin screens (users, roles, matrix, branches, workflows), settings screens, PWA install on tablet and phone |
| Workflow engine and notifications | Partial | Reusable engine exists for adjustments and orders; unify status history and in-app alerts |

## 3. Progression to completion (each step ends only when its exit tests pass)
Steps are ordered by risk first, then by how much other work depends on them. Each runs in the build chat; this chat keeps design and decisions.

| Step | Name | Exit evidence |
|---|---|---|
| 0 | **Prove it runs.** You run doc 21 on your computer; push batch 2 to GitHub, first CI green; Render staging deploy | Doc 21 pass/fail list from you; CI green; /health ok |
| 1 | **Multiple UOM and packaging engine** (doc 28): per-product packaging, packaging prices and markup rules, UOM on every transaction line, conversion snapshot | Spec tests 3-10 and 50 pass; a carton sale deducts 144 pieces; pack-of-12 and dozen carry different prices; old sales unchanged after edits |
| 2 | **POS completion:** UOM at till, voids, loyalty earn/redeem with offline daily cap, hold/recall, refund button | Offline sale of a carton syncs once; loyalty scenarios pass |
| 3 | **Inventory depth:** reservations and FEFO, inspection hold and quarantine, replenishment and requisitions, supplier returns, product finder, mobile counting | Spec tests 16, 21-27, 35, 39-42 pass; concurrent reservations cannot oversell |
| 4 | **Administration, security and settings screens**, PWA install, notifications | Admin creates user and role in UI; permission tests per screen; tablet install |
| 5 | **Workflow unification and approvals centre** (one status history for all documents) | Every document type shows history; no manual bypass test |
| 6 | **Sales, CRM and E-commerce completion** | Reservation to pick to invoice; oversell blocked; real Paystack sandbox payment |
| 7 | **Finance completion** (WHT, returns, expenses, petty cash, fixed assets, budgets) | Needs accountant rules; closed period refuses posting |
| 8 | **Quality, Maintenance and Assets, Supplier Management** (new modules) | Quarantine blocks allocation; depreciation posts balanced journals |
| 9 | **Manufacturing, HR depth** (routes, MRP, attendance, leave) | MRP shortage test; payroll only with reviewed rules |
| 10 | **BI builder, DMS, Integration and API** | Report matches ledger; webhook retry idempotent |
| 11 | **Hardening and release:** security review, backup and restore drill, load test, accessibility, real tablet/printer, UAT, go-live checklist | Signed checklist |

## 4. Decisions needed (defaults if no answer)
1. Do clients sell below the N100m VAT threshold, and are shelf prices VAT-inclusive? (default: VAT off, exclusive)
2. Accountant review of chart of accounts (blocks go-live).
3. Real roles and approval limits (default: two-level quick start).
4. Card/bank provider (default: typed approval code).
5. Offline loyalty cap (default: per terminal per day).
6. Gold hex for Loyalty (default #c99a2e).
7. Which computer you use (default Windows).

## 5. Interface canvas
Boards still to design: Quality, Maintenance and Assets, Supplier Management, Security, Integration and API, Documents, Storefront; Inventory menu to the A-N sidebar; packaging price editor. They follow the build, not before it.
