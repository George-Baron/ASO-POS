# Known gaps after Phase 1

Honest list of what is **not** done or **not verified**. Each item says what exists instead.

## Not verified
1. **`docker compose up` was never run end to end.** The build environment had no Docker daemon. What *was* verified:
   `docker compose config` validates the file; on an empty database `migrate` applies both migrations; `gunicorn` starts in
   `DJANGO_ENV=prod` and the exact healthcheck command from the compose file returns success (this found and fixed a real
   Host/SSL-redirect failure); a Celery worker + beat with real Redis dispatched the outbox. The backend and frontend
   **images and the nginx container have not been built or run.** One `docker compose up --build` on a Docker host is
   needed before Phase 1 criterion 1 can be called fully met.
2. **Email delivery.** Invitations are sent through Django's email backend. Tested with the in-memory backend only; no real
   SMTP server has been tried.
3. **Restore at scale.** The restore drill used a tiny dataset (see the runbook). Restore time and size are unknown.
4. **Browser E2E is manual.** `e2e/browser-smoke.cjs` (Playwright, 17 checks, passing) needs a running API + frontend, so it is
   not in CI. UI unit tests mock the network.
5. **Python type checking.** `mypy` is configured but not run in CI; only `ruff`, import contracts and tests are enforced.

## Not built (by design for this phase)
6. **Admin screens.** Creating organisations/companies/branches/warehouses/locations, assigning roles, inviting users and
   editing approval policies work through the API (tested; browse `/api/docs/`) but have **no UI yet**. The UI has lists,
   approve/reject, notifications, account and sessions, MFA enrolment and invitation acceptance. Submitting an approval
   request is API-only (documents that need approval don't exist until Phase 2+).
7. **Global search** is a disabled, labelled placeholder.
8. **Accounting core.** The roadmap ordering note says the thin posting engine and chart of accounts should be built "inside
   Phase 1/2". They are **not** in Phase 1; proposed for the start of Phase 2. Needs your confirmation.
9. **Point-in-time recovery / off-site backup automation** are not configured (runbook describes manual daily dumps).

## Security notes and trade-offs
10. Login is throttled to 10 attempts/minute per IP, and an account locks for 15 minutes after 5 failures. Both are
    configurable. Lockout can be used to annoy a known user (standard trade-off); offices behind one NAT share a throttle.
11. The client IP used for throttling and the audit log trusts only `TRUSTED_PROXY_COUNT` forwarded hops (default 1 in
    prod, 0 in dev). If you put another load balancer in front, raise it, or IPs and throttling will be wrong.
12. `SECURE_HSTS_PRELOAD` is off (opting in is hard to undo; decide when the domain is final).
13. Platform administrators (`is_superuser`) bypass scoped permissions. The bootstrap admin also holds the Owner role,
    which requires MFA, so even they must enrol before using the app.
14. The five default roles (Owner, Branch Manager, Approver, Clerk, Auditor) are starting points and need your review; the
    permission catalogue only contains `core.*` codes until later modules add theirs.
15. Audit and outbox tables have no retention policy yet.
16. ~~Approvals fail open~~ **Fixed in Stage 1B groundwork**: no matching policy now blocks unless the company lists the document type as low-risk (both audited). There is no admin screen for the low-risk list yet; it is API-only.
17. **Workflow bypass limits.** `status` cannot be changed by `save()`, `queryset.update()` or `bulk_update()` on a `WorkflowDocument`, but raw SQL still can. The history table is append-only at database level; the document tables are not (a per-table trigger can be added when real document tables exist).
18. **No workflow API yet.** The workflow service, history selector and approval hook-up exist; there is no endpoint for reading history, and no real document type is registered yet (the first ones arrive with stock adjustments).
19. **Catalogue has no screens yet.** The API is complete (units, categories, brands, products, variants, barcodes, batches, scan lookup, expiry list); the inventory screens come at the end of Stage 1B (doc 16 step 10).
20. **Catalogue limits.** Barcodes are not checked for a valid EAN/GS1 check digit (local and pharmacy codes are free text). No unit conversions (a carton is modelled as a barcode with a pack quantity, not a second unit). No bulk import yet. A SKU and a barcode can never share a value in one company; that cross-check is done in the service under a company-row lock rather than by a database constraint.
21. **Catalogue permissions are company-wide only.** Managing the catalogue needs a role assigned at company level; branch-assigned staff can read it. Which default roles get `catalog.*` permissions is deferred with the rest of the role design (Owner has them through `*`).
22. **Stock ledger limits.** Costing is FIFO only (the weighted-average option from doc 15 is not built). Negative stock is per product (`allow_negative_stock`); the uncovered quantity is costed at the last known cost and flagged `cost_estimated`, with no later true-up. A move involving negative stock cannot be reversed automatically (`reversal_unsupported`). Lines for expired batches are not blocked yet (the sale step will decide). Stock moves have no API to create them: only documents (sales, receipts, adjustments) post moves, through `inventory.services.ledger.post_move`.
23. **Ledger tamper protection is a trigger, not a database role.** `StockMove`, `StockMoveLine` and `StockLayerConsumption` reject UPDATE/DELETE by trigger; a database superuser can still drop the trigger. Quantities and cost layers are projections checked nightly by `verify_stock_projection`; a mismatch is logged and audited, not auto-repaired.
24. **No stock screens yet.** Stock on hand, moves and valuation are API-only until the inventory screens step.
25. **Accounting is base-currency only.** Journal lines carry no foreign currency or exchange rate; every entry is in the company's base currency. Multi-currency arrives with the later finance stage.
26. **No manual journal API.** Entries are posted only by other modules through `accounting.services.posting.post_entry`. The API can list and read entries, reverse one (with a reason, once), and show a trial balance. A manual journal screen is deferred.
27. **Reports are company-level.** The trial balance needs `accounting.journal.view` at company level, so branch-only staff do not get it. It shows gross debits and credits per account; no profit and loss, balance sheet or period-end rollover yet.
28. **Ledger tamper protection is a trigger, not a database role.** Journal entries and lines reject UPDATE/DELETE by trigger, and a deferred trigger refuses any entry whose lines do not balance; a database superuser can still drop them. A reversal posts on the original date by default and is refused if that period is closed (pass a later date).
29. **No accounting screens yet.** Chart import, periods and journals are API-only.
30. **Sales skeleton trusts the till's prices and tax rates.** A sale carries the unit price and tax rate sent by the till; server-side price resolution, discounts and tax rules arrive with the pricing core (doc 15). Payments must equal the total exactly: no change-giving, split tenders beyond cash/card/transfer, or tips yet.
31. **No voids, returns or customers on a sale yet.** Sale rows are append-only; a void or return will be its own document that reverses the stock move and journal. Sales carry no customer or loyalty link until the customers step.
32. **Selling needs three permissions.** Recording a sale checks `sales.sale.create`, and the stock issue and journal it writes check `inventory.stock.post` and `accounting.journal.post`, so a cashier role must hold all three until the role design is done.
33. **A sale needs an open fiscal period and sales accounts.** An offline sale replayed after its month was closed is refused (`period_closed`); the sync step will decide how to handle those. Cash and bank payments post to the accounts chosen in the sales account setup; there is no API for that setup yet (service only). Terminals have no edit or deactivate API and no screens; the device registry (step 9) will extend them.
34. **Stock adjustments cannot be edited.** A draft adjustment is fixed once created: to change it, cancel it and create a new one. There is no screen yet; the API creates, submits, posts and cancels, and approving or rejecting happens in the core approvals API.
35. **Adjustment approvals are valued at an estimate.** Losses are valued at the branch's average cost when submitted (gains at the stated cost); the real FIFO cost is only known at posting and the journal uses that. Posting needs `inventory.adjustment.post` plus the stock-post and journal-post permissions. No rule yet stops the person who posts from being the one who approved it.
36. **Adjustment accounts are service-only.** The inventory and gain/loss accounts are set through `adjustments.set_inventory_accounts`; there is no API or screen. Posting is refused (`inventory_accounts_missing`) until they are set, and also needs an open fiscal period.
37. **Phone rules are pragmatic, not a full numbering-plan check.** Numbers without a country code are treated as Nigerian (13 digits with the 234 prefix); other countries must be entered with `+` or `00` and are only checked against the E.164 length limit. A phone number is the customer's identity within a company, so a deactivated customer keeps their number reserved; there is no merge-customers tool yet.
38. **Loyalty is structures only.** There are no earning rules, tiers, expiry job or redemption at the till; the points ledger, one-account-per-customer and the unique source key are in place. Reversing a loyalty entry is service-only (no API), and only manual adjustments are exposed over HTTP. There are no customer screens, and sales do not link to a customer yet.
39. **Customer permissions are company-wide in effect.** A grant of a customer permission at any single branch lets that user see and edit every customer of the company (`has_company_perm`), by design of "customers are visible across branches"; roles are still the five defaults plus whatever the company defines.
40. **Pricing is the 1B base only.** Formulas are fixed price, cost plus markup %, and target margin %, per product with quantity tiers, plus an optional default rule per list. Category, brand and supplier rules, landed cost, promotions, customer pricing profiles, tax-inclusive pricing and automatic repricing are later stages (doc 15 §3). Price lists are in the company's base currency only.
41. **Sales do not call the price resolver yet.** `pricing.lookup.resolve_price` exists and is tested, but the sale endpoint still accepts the till's prices (gap 30). Wiring it in, price snapshots on sale lines, discount limits and the below-cost block at checkout are stage 1D. The resolver flags a price below cost; it does not block one.
42. **Price list rules to know.** A list can only be edited while draft (replace all items); a live list is changed by revising it into a new draft that retires it on publish. The approval amount for a price list is its item count, so a policy can tier by size. Publishing and withdrawing need `inventory.pricing.publish`, separate from drafting. The five pricing roles (Pricing Administrator, Purchasing Manager, Sales Manager, Finance Manager, Managing Director) are editable defaults; the role and approval-level review is still deferred.
43. **Only FIFO costing is switched on.** Average and Standard costs are built and tested but selecting them is refused (`costing_method_not_enabled`) until you enable them. FIFO cost for pricing is the oldest unissued layer (the last layer's cost when nothing is on hand), per branch when a branch is given, otherwise across the company.
44. **Fixed in this step (core):** approval references were unique per company although numbers run per branch, so the first approval of two branches (or of a branch and head office) collided. They are now unique per (company, branch); migration `core.0006` and a regression test cover it.
45. **Device tokens reach only the device endpoints so far.** A registered device can call `GET/PATCH /api/v1/devices/me/` and nothing else. The offline sync and sale-upload endpoints that tills will use with their token arrive with the POS stage; a till still needs a cashier sign-in to attribute sales to a person. A display token is read-only by rule (any non-GET is refused), but no display feed exists yet.
46. **Device registry limits.** One active token per device (rotating replaces it, there is no overlap window), no IP allow-list, no per-device permissions beyond till versus display, and last-seen is recorded at most once a minute. The bank-terminal pairing, signed payment messages and webhook secrets in doc 10 are Phase 4 and are not built. There are no device screens yet.
47. **Lists show the first page only.** Stock, movements, adjustments, price lists and history use `useList`, which reads page 1. Pagination controls are not built; dropdown option lists (units, categories, brands, branches, locations) also load page 1 only.
48. **Price levels cannot be edited from the UI.** The API is create-only (plus set-active, which has no button yet). Costing-method selector offers FIFO only because nothing else is enabled.
49. **Price-list items cannot be edited after creation in the UI.** The API supports `PUT items` on drafts; the screen only sets items when the list is created. Revise creates a new draft, but editing it still needs a screen.
50. **Adjustment line quantities are not shown in the list.** Only the line count and estimated value; no detail view yet.
51. **No screens yet for customers, devices, accounting, sales or terminals.** Backend endpoints exist and are tested.
52. **Cancel and withdraw reasons use a browser prompt.** Functional, not polished; replace with an in-page dialog.
53. **Frontend not exercised against a live backend in this stage.** Screens are tested with mocked `fetch`; the browser smoke script was not extended.
54. **"Sale trusts the till's prices" is partly closed.** A sale line may now omit its price and the server resolves it from live price lists as of the sale date; a line with no price and no live list is refused (`no_price`). A price the till sends is still accepted when it differs from the list (so an offline sale is never lost) but is flagged `price_differs`, with the list price and list id stored.
55. **No rule yet on who may sell off-list.** Differing till prices are flagged, not blocked or approved. Decide: a permission for price override, a tolerance, and a review screen for flagged lines.
56. **Tax is still supplied by the till** and discounts, promotions and customer price levels are not applied in the sale (the resolver is called without a level). Sales made before this change are marked source "till" with no list price.
57. **Screens for the sale are not built**, so the till-side price lookup is exercised through tests and the API only.
58. **Gap "device tokens reach only devices/me/" is closed for tills.** A device token now also reaches `POST /api/v1/devices/sync/sales/` (till only; displays get 403) and `GET /api/v1/devices/sync/catalog/` (tills and displays). Everything else stays session-only.
59. **The cashier on an uploaded sale is named by the device and trusted as far as the user exists and may sell at that branch.** A stolen till token could attribute sales to any such user. Cashier PIN or offline login (7-day window decided earlier) is not built; until then, revoke a lost device promptly.
60. **Catalogue download is not incremental.** It pages through every variant each time (cursor by id) and prices each one with a separate lookup, so it is slow for large catalogues. Add a changed-since feed and a bulk price lookup before large rollouts. Only the quantity-one price is sent; quantity tiers and customer levels are not.
61. **No stock or customer download, and no till-side code yet.** Nothing in the browser stores the queue or catalogue (IndexedDB POS is a later stage); the sync API is tested through HTTP only. A sale uploaded late can be refused for stock reasons and is reported as rejected for a person to resolve; there is no review screen.
62. **Gap 59 is narrowed, not closed.** Uploaded sales may now name only a cashier who is enrolled (has a till PIN) and may sell at the till's branch. The device still names the cashier; the sale upload does not carry a PIN proof, so a stolen till token could still attribute sales to any enrolled cashier at that branch. Revoke lost devices promptly. A signed sign-in receipt per shift would close this.
63. **Offline PIN check is weak against theft of the till's stored roster.** The till holds a PBKDF2 hash per cashier for up to 7 days; a 4-8 digit PIN can be brute-forced from it. Mitigations: roster expires, PBKDF2 at 600,000 rounds, locked-out online. Hardware-bound storage or longer PINs would be stronger.
64. **Offline lockout is not shared.** Wrong PINs entered offline are counted only on that till; the server never sees them until the till reconnects (and the sync does not yet report them).
65. **No PIN screens.** Enrolment is via the API (`/sales/cashiers/set-pin/`, `/remove-pin/`, list at `/sales/cashiers/`); managers need `sales.device.manage`. Cashiers cannot change their own PIN.
66. **Existing deployments**: sales uploads from devices now require enrolment first, so enrol cashiers before switching a till to sync.
67. **(Closed by the till screen at `/till`, see 74-77.) The till engine had no screen.** `frontend/src/pos/` holds the offline engine only: exact money (`decimal.ts`), PIN check (`pin.ts`), IndexedDB store, offline sign-in with local lockout, cart totals, the pending-sale queue and sync. The sale screen, pairing screen and sync button come next.
68. **Tested in a simulated browser only.** IndexedDB is provided by `fake-indexeddb` and the server by a stubbed `fetch`. Not yet run in a real browser against the real backend, and not tested with the page closed mid-write or storage cleared by the browser.
69. **The device token is kept in IndexedDB in plain text.** Anyone with access to the till's browser profile can read it. Revoke a lost device; consider a short-lived session token in a later stage.
70. **Sales are not edited after queueing, and rejected sales have no review or re-submit screen.** A rejected sale stays on the till with the server's reason. Stock-shortage rejections of cash sales already handed over need a manager's decision (accept negative stock, or void).
71. **No service worker, so the app shell itself is not available offline.** The engine works offline once the page is open; opening the till with no internet at all needs the app to be cached (PWA) first.
72. **Payments are method + amount only.** No change calculation, split-tender UI, card terminal pairing or receipts printing yet.
73. **The 5-failure PIN lock on the till is local and resettable** by clearing browser data; the server's lock applies only to online sign-in (gap 64).
74. **Till screen exists at `/till`** (pairing, cashier PIN sign-in, scan or search, cart, cash sale with change, sales list, Sync now, online indicator). It is tested in a simulated browser only; it has not been used on a real tablet with a real barcode scanner or printer.
75. **The till charges tax at 0%.** Tax rates are not configured yet (waiting for your accountant's VAT rates, stage 3), so every till sale line carries tax_rate 0. Do not go live before this is configured.
76. **Cash only.** Shifts now exist (see 91-95). Card, transfer and split payments now exist (96-99). Refunds now exist in the back office (100-106). Line discounts now exist (107-112). Receipts now print (123-127). Still missing at the till: voids.
77. **Resolved in part:** the till page now opens with no internet once it has been opened online one time on that device (service worker, gaps 113-117). A device that has never been opened online still cannot open it.
78. **Receiving has no screens yet.** Suppliers, purchase orders and goods receipts exist as API only (`/api/v1/purchasing/...`, accounts at `/purchasing/accounts/`). Screens come next.
79. **No default role carries the purchasing permissions.** `purchasing.*` is in the permission catalogue, but the default roles (including "Purchasing Manager") were not changed, because roles are deferred. Owners (all permissions) work today. A receiving clerk also needs `inventory.stock.post` and `accounting.journal.post`, since a receipt posts stock and a journal.
80. **A goods-received-not-invoiced (GRNI) liability account must be created and set** under purchasing accounts before any receipt. The sample chart has none; get your accountant's chart reviewed and add one.
81. **Supplier invoices, three-way match and payment are not built** (stage 1C remainder and stage 3). Until then the accrual simply stays open in the ledger.
82. **No input VAT, landed cost, multi-currency or purchase returns.** Costs are the supplier's price in the company currency; freight, duties and VAT on purchases are not allocated. Pricing does not yet react to a changed purchase cost (planned for 1C pricing work).
83. **Orders cannot be edited after creation**; cancel before anything is received and create a new one. A receipt cannot be partly reversed, only whole.
84. **No inspection, putaway or bin guidance.** Goods go straight into the chosen location. The warehouse flow (receive, inspect, putaway) is the rest of stage 1C.
85. **Receipt date can be set freely inside an open accounting period**, including the past. Consider limiting back-dating by permission.
86. **Supplier list shows no balances, and supplier deletion does not exist** (deactivate only).

87. Receiving screens are tested only with mocked responses; never run in a real browser against a live backend.
88. The purchasing-accounts panel appears on the Goods receipts page for the user's first company only; multi-company users cannot switch.
89. Purchase orders cannot be edited after saving, and the order form has no supplier-invoice, tax or landed-cost fields (see 81-83).
90. The receive form offers only approved, not-fully-received orders; over-receipt and wrong-product errors come from the server and are shown as text.

91. A shift's cash variance is recorded, not posted to the ledger. A cash over/short account needs the accountant's decision.
92. Expected cash is frozen when the shift closes. A sale that reaches the server later is missing from it; the staff report shows a live figure (`expected_now`) beside it.
93. Selling is blocked by the till screen when no shift is open, but the server does not refuse a sale made outside a shift, because an offline till must never lose a sale.
94. No paid-in, paid-out, safe drop or float top-up during a shift. Drawer count is one figure, not a denomination count.
95. There is no staff screen for shifts yet (the API `sales/shifts/` exists). A till whose shift the server refuses (for example an old shift never closed) shows "need attention" and needs an administrator; there is no force-close action.

96. Card and transfer are recorded by hand: the cashier keys the amount and an approval code or transfer reference. There is no card-terminal or bank integration, so nothing confirms the money actually arrived. The reference is optional.
97. Card and transfer both post to the one bank account in the sales accounts. There is no separate card-clearing account, no processor fees and no settlement matching.
98. Card and transfer cannot exceed what is owed (no cash-back); only cash gives change. Change is not recorded as a separate figure; the cash payment is stored net of change.
99. The drawer's expected cash counts cash tenders only, so card and transfer never inflate the count.

100. Refunds are raised and paid out in the back office (Returns and refunds). The till screen has no refund button, and a refund needs a connection because it checks live quantities.
101. A refund is not tied to a drawer shift. Cash paid out reduces the expected cash of the shift that was open on that terminal when it was completed, by server time. Another till's drawer is not touched.
102. Returned goods go back into the original till's stock location at the cost they left at, as sellable stock. There is no damaged-goods or quarantine location and no restocking fee.
103. Batch or expiry tracked products cannot be returned yet (the sale lines do not record the batch).
104. A return covers whole units of what was sold, line by line. No exchanges, no goodwill refund without goods, and no store credit.
105. The refund goes back by cash or bank, capped at what the customer paid that way. Card and transfer refunds are paid out by hand outside the system; nothing contacts a card processor or bank.
106. Tax is refunded in the same proportion as the sale line. The till charges 0% tax (gap 75), so tax refunds are untested against a real rate other than the 7.5% used in tests.

107. Discounts are per line, as a percent only, with one company-wide limit (`sales/settings/`). No limit, or 0, means no discounts. There is no per-cashier or per-role limit and no amount-off or whole-basket discount.
108. A cashier cannot exceed the limit. There is no manager override (PIN or approval) at the till yet; a manager has to raise the limit for everyone.
109. The discount is not posted separately. Revenue is booked net of it, so reports show the discounted figure and not how much was given away. Discount totals need a report on `discount_percent` per sale line.
110. The till learns the limit when it syncs its cashier list. A limit lowered at the office reaches an offline till only at its next sync, and the server still refuses any sale over the current limit, which then shows under "need attention".
111. A discount reason is not captured.
112. Changing quantity, price or discount after payments are keyed clears those payments, so the cashier re-enters them.

113. Verified in one real browser only (Chromium, desktop, headless): open /till online, go offline, reload, and the pairing page appears with the shell served from the cache. Not tried on a real tablet, Safari/iOS or Firefox, and not with the page installed to the home screen.
114. The shell is saved only after the first online visit. A new tablet must be opened once online before it is taken to a place without signal.
115. A new release reaches a till at its next online open of /till (network first). The old release keeps running until then, so a till that stays offline for weeks runs the old code; the server still refuses anything the old code sends that the new rules reject.
116. Web fonts are saved only as they are first used online; with none saved the till falls back to the system font. Appearance, not function.
117. The home-screen icon is a plain placeholder, not a designed logo. The service worker and manifest need the web server to serve /sw.js without caching (see nginx.conf); the dev server does not register it at all.

118. Refused till sales are now visible in the office (Refused till sales) and the till shows a plain-language next step with a Try again button. The office record is made when the till uploads: a sale refused while the till is offline is not visible in the office until it next connects.
119. A manager can dismiss a refused sale with a reason, but dismissing does not record the sale. If goods did leave the shop, stock and the ledger stay wrong until someone re-enters it. There is no one-click "record it anyway" because the refusal reasons (no price, no PIN, over-limit discount, payments that do not add up) each need a different fix.
120. When the office dismisses a refused sale the till learns it at its next sync and shows it as "Dismissed by the office" with the reason; it stops counting as needing attention. A dismissed sale is never recorded later, even if resent corrected: the office must ring it up again as a new sale.
121. The details view shows products by number, not name, because the record keeps the sale exactly as the till sent it.
122. Shift events the server refuses are still shown on the till only; they have no office record yet.

123. Receipts are printed through the browser's print dialog, formatted for an 80 mm roll. Printing straight to a thermal printer without a dialog, a cash-drawer kick and barcode or QR codes on the receipt are not built. Not tried on a real receipt printer.
124. A sale made offline prints as PROVISIONAL with a short code; the official receipt number exists only after the sale syncs. A customer who needs the real number gets it by reprinting the sale from the sales list after it syncs.
125. The header and footer are free text set per company (`sales/settings/`), there is no setting screen for them yet, and no logo. The company and branch names come from the office records.
126. The receipt shows a combined tax line, not tax by rate, and no tax registration number, because the tax setup is not done (see gap 75).
127. Receipt layout is checked in tests, not on paper.

128. Fixed in this stage: creating a unit, category, brand or product from the screens returned a server error because the screen sent `is_active`. Found only by the live walk-through, not by earlier tests.
129. New screens (stage 1B-setup): chart of accounts (paste CSV), fiscal periods, sales accounts, inventory accounts, terminals, tills and displays (token shown once), cashier PINs, till rules and receipt text, barcodes, and approval rules.
130. Approval rules: nothing can be approved until a rule exists (by design). The screen has a quick start with a tick-box "I am the only person who works here" that lets one person create, approve and post. That removes a safeguard; the decision on real approval levels is still open (see roles and approval levels).
131. The walk-through was run in headless Chromium on Linux against the real backend with Postgres. It was not run on Windows, a tablet, Safari, Firefox or a receipt printer, and `scripts/*.ps1` (PowerShell) were written but never executed.
132. `scripts/setup` creates a PostgreSQL role and database using the administrator password you type; the password is not stored. If your PostgreSQL is not on port 5432, set `ASO_DB_PORT`.
133. Dev settings accept both `localhost:5173` and `127.0.0.1:5173`. Open the address the script prints.
134. Barcode screen is create-and-view only; there is no edit or delete of a barcode yet. There is no screen for users and roles (still on the plan).


135. Void is a manager-PIN authorisation, not an approval workflow: the manager picks their name on the till and types their PIN, and the server checks it. A wrong PIN, an unknown manager and a manager without the `sales.sale.void` permission all get the same answer. Who may void, and whether a second approver is needed, depends on the roles and approval levels you have not decided.
136. A void works only while online, only for a sale the office already holds, and only within the shift that is still open. A sale from a closed shift, one that has a return, or one in a batch-tracked item cannot be voided here. Mistakes after the shift closes need a return. A voided sale cannot then be returned.
137. A void is a reversal record: stock goes back at the original cost and the ledger entries are mirrored; the original sale is never edited. The shift's expected cash drops by the cash that sale took.
138. The till has a Clear cart button for an unpaid cart. A sale already saved on the till but not yet sent cannot be voided until it has been sent.
139. Loyalty: points are earned at checkout when the cashier finds the customer by phone number. The rule is one fixed rate per company, set under Loyalty points (points for every amount spent). It is off until you set it; no numbers are assumed. Points are whole steps only.
140. The till downloads customers that have a phone number (up to 20,000) when it syncs, so lookup works offline. A customer added at the office is not on the till until the next sync. A new customer cannot be created at the till.
141. The till shows the points a sale earns from its downloaded rule; the office counts them when the sale arrives and that count is the real one. Earning cannot stop a sale: if awarding points fails it is logged and the sale stands. A sale that names a customer from another company, or one that does not exist, earns nothing.
142. Voiding a sale takes back the points it earned. A partial return does not take points back yet. Spending points on a sale is not built: it needs an accountant decision on how the discount or liability is booked. There is no daily earning cap per till; the server computes the points, so a till cannot invent them, but a cashier can name any customer whose phone they know.
143. The sales module reads the customer list for the till through one allowed exception in the import rules (`pyproject.toml`), because the till login lives in sales. Everything else between the two modules goes through events.
144. Users and roles screens: invite a user, set roles and assignments, deactivate; outside production the invite link is shown on the screen so you can accept it without email. In production it is never returned. Default roles stay editable. Branch Manager and Sales Manager now carry `sales.sale.void`; this is a default for you to change.
145. VAT is wired in but off by default. When a company switches it on (Till rules screen), the office sets each line's rate from the product's VAT class (standard = company rate, zero-rated and exempt = 0) and ignores any rate a till sends. When it is off, behaviour is unchanged. The preset rate of 7.5% comes from public sources (Nigeria Tax Act, from 1 Jan 2026) and is NOT accountant-reviewed.
146. VAT prices are treated as exclusive (VAT added on top). Shelf prices that already include VAT are not supported; this was your choice, but it must be confirmed with the accountant. All existing products default to the standard class: classifying zero-rated and exempt products is still to be done by the accountant.
147. Not built for VAT: the small-business threshold check, input-VAT recovery split, the VAT return report, and e-invoicing. Returns reuse the rate on the original sale line.
148. Approval ladder: the Approval rules quick start can now make two levels (a first role for everything, a second role also needed from an amount you type). No amount is assumed. It is a starting point, to be edited.
149. Card and bank: no provider is connected; the cashier types the approval code or reference. Paystack Terminal is the shortlisted option if you later want push-to-terminal; nothing is built.
150. The accountant's chart-of-accounts review is still not done; it needs a named person to sign off.
151. Render and Supabase deployment files are written but have never been run on real services. The first deploy is the test. Free-plan sleep, no separate worker, no email service and no point-in-time database backup are listed in docs/DEPLOY-RENDER-SUPABASE.md.
152. Customers now have office screens: list, add, edit, a points history per customer and a manual points correction (needs the `customers.loyalty.post` permission). Customers cannot be deleted, only made inactive. No customer groups, addresses, credit limits or statements yet.
153. Supplier bills (accounts payable): a bill is matched line by line to goods already received. It cannot bill more than was received and not yet billed, and the same supplier invoice number is refused twice. Posting: debit the receipt accrual at receipt cost, debit or credit price variance for a difference, credit accounts payable. Bills and payments are never edited; they are undone by reversal. A bill with payments cannot be reversed until the payments are; a billed receipt cannot be reversed until its bill is.
154. A price different from the receipt needs the `purchasing.bill.accept_variance` permission and a price variance account; there is no tolerance percentage because none was given. Nobody except the Owner role holds it by default.
155. Not built for bills: bills with no receipt (services, freight, expenses), VAT on supplier invoices (input VAT), landed cost, credit notes and supplier returns, bill approval workflow, supplier statements, payment batches and bank files, and multi-currency. The Finance Manager default role can enter and pay bills but not accept price differences or reverse.
156. Payments are one per bill, part or full, from a cash or bank asset account picked at payment time. Ageing buckets (not due, 1-30, 31-60, 61-90, over 90 days late) use the standard definition and the bill's due date, which is invoice date plus the supplier's payment terms.
157. Quotations and customer orders are paper documents. They do not reserve stock and do not post to the books; the till sale still does both. An order marked fulfilled does not create a sale or an invoice by itself, so the sale is still rung up at the till.
158. A quotation is editable only while it is a draft. Status ladder: draft, sent, accepted, ordered (or declined). "Expired" is worked out from the valid-until date and is never stored; an expired quotation cannot be sent or accepted. Turning an accepted quotation into an order is done once only; asking again returns the same order.
159. Prices come from the live price list unless the writer types one. A typed price is accepted as is (no price-override permission yet). VAT follows the company VAT rule and each product's class. A discount above the company limit is refused; there is no manager override, which is still an open decision.
160. Quotations and orders carry the customer's name and phone typed on the document and an optional customer link. There is no credit limit check, deposit or part payment, part delivery, delivery note, invoice, PDF/print layout or e-mail sending yet.
161. The Sales Manager default role now holds the quotation and order permissions (view and manage). Like every default role it can be edited.
162. Customer invoices (accounts receivable) are raised from a customer order only, copy its lines, prices and VAT, and post: debit what customers owe, credit sales revenue and VAT payable. They do not take stock or post cost of sales, so goods already rung up at the till must not also be invoiced. An order has one live invoice at a time (full order only; no part invoicing); reversing the invoice frees the order.
163. The accounts receivable account must be chosen (Customer invoices screen, needs `sales.setup.manage`) before invoicing; the till sales accounts must exist first. The chart of accounts the accountant is reviewing may need a dedicated receivables account.
164. Payment terms are typed per invoice (0 to 365 days, 0 = due on the invoice date); there is no default terms per customer because none was given. Ageing uses the standard buckets (not due, 1-30, 31-60, 61-90, over 90 days late) on the due date.
165. Receipts are one per invoice, part or full, into a cash or bank asset account chosen at the time, with a typed transfer or cheque reference. No overpayment or customer credit balance, no unallocated receipts, no credit notes, no bad-debt write-off, no customer statements, no late fees, no reminders, no invoice print/PDF/e-mail, and no multi-currency. Invoices and receipts are reversed, never edited.
166. The Finance Manager default role now holds the invoice and receipt permissions (view, create, reverse). Like every default role it can be edited.
