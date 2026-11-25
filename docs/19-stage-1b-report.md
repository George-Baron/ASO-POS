# Stage 1B report: inventory, accounting skeleton, pricing, devices, screens

Status: build steps 1-10 of `16-stage-1b-build-instruction.md` are complete. Run without Docker (see `18-running-without-docker.md`).

## What was built
1. Workflow service (draft, submitted, pending approval, approved, processing, completed; fail-closed approvals).
2. Catalogue (units, brands, categories, products, variants, barcodes, batches).
3. Stock ledger and projection (append-only, DB triggers, idempotent, reversal-only corrections).
4. Thin accounting (chart, periods, posting, trial balance).
5. Walking-skeleton sale (terminal, sale, payments, stock and ledger postings).
6. Stock adjustments through the workflow with approval.
7. Customers and loyalty.
8. Pricing core (levels, lists, items, publish/revise/withdraw, history, resolver, below-cost check).
9. Device registry (hashed one-time tokens, till and display devices).
10. Inventory screens on real data: Stock on hand, Stock movements, Adjustments (create, submit, post, cancel), Products, Categories, Brands, Units, Price levels (+ settings), Price lists (create, submit, publish, revise, withdraw, cancel, below-cost check), Price history. Sidebar grouped Inventory / Catalogue / Pricing and filtered by permission.

## Results (reported separately)
- **Passed, this stage:** frontend vitest 48 of 48 (including new tests for empty states, view-only users, adjustment form body, status/permission-driven actions, server-error display, sidebar grouping); `tsc` clean; production build succeeds; oxlint 0 errors (4 warnings: React effect/state rules in `auth.tsx`, `useList.ts`, `VariantPicker.tsx`).
- **Passed, earlier steps 1-9 (backend):** pytest, ruff, import-linter (15 contracts) and OpenAPI generation were green when each step was delivered. They were not re-run after the step 10 frontend-only changes, because no backend code changed.
- **Not run:** screens against a live backend with a real browser (browser smoke script not extended); GitHub CI.
- **Failed:** nothing outstanding.

## Exit tests
- A branch and a location can be created in the UI with no seed data: covered by `MasterData.test.tsx` (mocked API). Not yet checked in a live browser.
- Empty states show text and "—", never invented numbers: covered by `inventory.test.tsx`.
- Remaining exit tests are covered by backend tests.

## Real defect found and fixed
Approval references were unique per company though numbering runs per branch, so approvals for two branches collided. Fixed in `core.0006_approval_reference_per_branch` with a regression test.

## Known gaps
`docs/KNOWN-GAPS.md` items 1-53. Most relevant now: sale still trusts the till's prices (resolver not wired, 25-46 range); first-page-only lists (47); no price-level edit or price-list item edit screens (48, 49); no screens for customers, devices, accounting, sales (51); loyalty has no earning rules; device tokens only reach `devices/me/`.

## Standing decisions
No seeded branches or bins; roles and approval levels are editable defaults pending your review; pricing is a sub-package of Inventory; no Docker.

## Suggested next stage
Wire `resolve_price` into the sale, add offline sync endpoints for device tokens, then POS screens; in parallel, pagination and the missing edit screens.
