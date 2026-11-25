# Stage 1B-extra report: users and roles, voids, loyalty at checkout

Written 2026-11-25. Passed, failed and not-run are listed separately.

## What was built
- **Users and roles screens.** Users list, invite, role assignment and deactivate; Roles list and edit. Outside production the invite response carries an accept link so a local run needs no email.
- **Voids at the till.** Clear cart for an unpaid cart. Void for a sale already sent, in the open shift, with a manager picked from the roster plus that manager's PIN and a reason. Done as a separate reversal record (stock back at original cost, ledger mirrored, shift cash reduced). Not an edit of the sale.
- **Loyalty at checkout.** Settings screen (points for every amount spent, off by default). Customers with a phone number download to the till. The cashier finds the customer by phone, the sale carries the customer, the server awards points once per sale (idempotent key) and a void takes them back. Receipt shows the points.

## Passed
- Backend: 538 tests passed (up from 522): 7 void tests, 8 loyalty-at-checkout tests, plus invitation and rule tests. Ruff clean. 17 import contracts kept. No migration drift (sales 0010 voids, 0011 and customers 0002 loyalty). OpenAPI schema valid and regenerated.
- Frontend: 154 tests passed (up from 140), including void, clear cart, phone lookup offline, phone-format parity cases, points on receipt, and the loyalty settings screen. Type check clean, production build OK, linter 0 errors (warnings pre-existing).

## Failed
- Nothing failed in the final runs. Two older tests broke from this work (nav label rename; sync result shape) and were updated. One new till test was flaky (waited for an async download); fixed by waiting for the box.

## Not run
- The live browser walk-through (e2e/walkthrough.cjs) was NOT re-run for the new screens: invite accept, void, phone lookup. Unit and API tests cover them; a real run is still owed.
- Windows/PowerShell scripts, a real tablet, Safari, Firefox, a receipt printer, GitHub CI: unchanged, never run.

## Decisions you made (recorded)
Void = cancel open cart + void a finished sale in the same shift with manager PIN. Loyalty = fixed per-company rate you set. Customer link = phone lookup, customers on the till for offline use.

## Still needing you
VAT rate and the accountant's chart-of-accounts review; role and approval levels; card/bank providers; manager discount override; accountant decision for spending points. Gaps 135-144 in KNOWN-GAPS.md.
