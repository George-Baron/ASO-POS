# Step 2 — POS completion (doc 30)

## Built
- **Shifts:** counted float, cash in / cash out with a reason, close with counted cash. A difference is **posted** to the ledger (cash over/short account vs cash) in the same transaction as the close, never hidden. Above the company's variance limit a second person with `sales.shift.approve` must approve; the closer cannot approve their own close. Closing records who closed and who approved.
- **Line voids** before payment need a reason; sent to the office. **Void report** per cashier (line voids and sale voids) at `GET /api/v1/sales/void-report/`.
- **Hold / recall / discard:** a held sale reserves no stock and posts nothing. Recall keeps held prices and warns about changes; the cashier chooses today's prices or keeps the held ones.
- **Loyalty at checkout:** points spent become a negative ledger entry (never a price edit) and a "points" payment line with a journal debit to a loyalty liability account. Off until the company sets a value per point. Daily cap per terminal enforced at the till and again on sync. Voiding the sale gives the points back.
- **Reprints:** first print original, later prints marked COPY and logged with a copy number.
- **Offline:** every new action is saved on the till first and sent idempotently (client ids). A replay never duplicates.
- **Company settings (API):** `GET/PUT /api/v1/sales/till-rules/` (variance limit, point value, offline cap) and optional accounts (cash over/short, loyalty liability). New permissions `sales.shift.approve`, `sales.till_rules.manage` (admin only until you assign them).
- Return cap and pack-correct stock restore were already in place from Step 1 and still pass.

## Tests
| | Passed | Failed | Not run |
|---|---|---|---|
| Backend | 897 | 0 | — |
| Frontend (vitest) | 242 | 0 | — |
- ruff clean; import-linter 25 contracts kept, 0 broken; no pending migrations; OpenAPI valid; frontend `tsc -b` clean, production build OK, no new lint warnings in changed files.
- Exit tests covered: shift variance posts a journal and shows who closed; second person required; return cap + pack restore (Step 1 tests); redeem above the daily cap refused at the till and again on sync; replay after restart does not duplicate; cashier whose role is at another branch cannot open the till; hold/recall price warning; line void needs reason; reprints numbered.
- **Not run:** real browser, tablet, receipt printer, Windows `setup.ps1`, GitHub CI, migrations on a copy of the live database. See KNOWN-GAPS 231–237.

## Decisions I made (change any of them)
- Variance limit empty = never needs a second person. A difference cannot close until a cash over/short account is set.
- Redemption is off and fails closed until you set a value per point.
- Cash in/out is counted but not posted to the ledger (no accounts were specified).

## Run it
```
cd backend; python -m pytest -q
cd frontend; npx vitest run; npm run build
```
Then in Admin, set the till rules and the two optional accounts through the API (screens are a known gap), sync the till, and try a short close.
