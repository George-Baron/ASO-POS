# Run Aso ERP on your own computer

1. Install Python 3.12 or 3.13 (not 3.14 yet), Node.js 22 LTS (22.12 or newer), PostgreSQL 16 (remember the `postgres` password). Check `python --version`, `node --version`, `psql --version`.
2. In the project folder: `scripts/setup` (Windows: `scripts\setup.ps1`). It asks for the PostgreSQL password once, creates the database, and asks for your company name and the first administrator. It ends with **database ready**.
3. `scripts/dev` (Windows: `scripts\dev.ps1`). It prints the web address (http://localhost:5173) and the API address. Leave it running.
4. `scripts/test` runs all automatic checks with a PASS/FAIL summary.

## First-time order of work (the screens, left menu)
1. Sign in, enrol MFA with an authenticator app, save the recovery codes.
2. Branches → Warehouses → Locations. Units, Categories, Products, Barcodes.
3. **Approval rules**: use Quick start (tick the single-person box only if you are alone).
4. **Chart of accounts**: paste your chart (columns `code,name,type,parent_code`) – your accountant decides it. **Fiscal periods**: create the year.
5. **Inventory accounts**, **Sales accounts**, and Purchasing accounts (on Goods receipts): choose the ledger accounts.
6. Adjustments (stock in) → Approvals → Post. Price levels → Price lists → publish.
7. Suppliers → Purchase orders → Approvals → Receive goods.
8. Terminals → Tills and displays (copy the token) → Cashier PINs.
9. Open `/till`, paste the token, sign in with the PIN, open a shift, sell.

If something fails: note the step, what you saw, and a screenshot. Do not send passwords or `backend/.env`.

If Windows says running scripts is disabled, start each script like this: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1`. If PostgreSQL's `psql` is not on PATH, setup looks in `C:\Program Files\PostgreSQL\<version>\bin` for it.
