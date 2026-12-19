# Aso ERP: start here (VS Code, GitHub, Supabase, Render)

This is the whole path from the zip file to a running staging site. Do the parts in order. Part A–B need your Windows PC; C–E are websites.

**What you have:** `ASO-POS-full.zip`: the complete project, Steps 1 to 11, on branch `step-11-hardening-release`.
**Never** put passwords, the Supabase string or any Paystack key in a file you commit.

---
## A. Put the files in VS Code
1. Install (once): Python 3.13, Node.js 22 LTS, PostgreSQL 16 (remember the `postgres` password), Git, VS Code. Check in a terminal: `python --version`, `node --version`, `psql --version`, `git --version`.
2. Unzip `ASO-POS-full.zip` **over** `C:\Users\HP\ASO-POS` (replace files when asked). Keep the hidden `.git` folder.
3. VS Code → File → Open Folder → `C:\Users\HP\ASO-POS`. Open the terminal: Terminal → New Terminal (PowerShell).

## B. Run it on your PC first
```
scripts\setup.ps1
scripts\dev.ps1
```
If Windows blocks scripts: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1`.
`setup` asks for the PostgreSQL password, your company name and the first administrator. `dev` prints the web address (http://localhost:5173). In a second terminal run the automatic checks:
```
scripts\test.ps1
```
Then follow `docs/RUN-IT-YOURSELF.md` and `docs/21` (the doc 21 checklist). Send me any red result or screenshot (not passwords).

## C. Send the code to GitHub
```
git status
git checkout -b step-11-hardening-release
git add -A
git commit -m "Steps 9 to 11"
git push -u origin step-11-hardening-release
```
(If the branch already exists: `git checkout step-11-hardening-release`.) On GitHub open a pull request from that branch into `main`, wait for the checks, read any red mark, then merge.

## D. Supabase (the database)
1. supabase.com → New project. Save the database password somewhere safe.
2. Click **Connect** → copy the **Session pooler** string (port 5432, host ends `pooler.supabase.com`, user `postgres.<project-ref>`). Not the direct host, not port 6543.
3. Put the password in it and add `?sslmode=require` at the end. This is your `DATABASE_URL`.
4. Project Settings → API: switch the Data API off if you do not use it.
5. SQL editor → run once (and again after the first Render deploy has made the tables):
```sql
revoke all on all tables in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;
alter default privileges in schema public revoke all on tables from anon, authenticated;
alter default privileges in schema public revoke all on sequences from anon, authenticated;
```

## E. Render (the website)
1. Make the two secret values on your PC:
   ```
   python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
   ```
   That is `MFA_ENCRYPTION_KEY`. Save a copy: losing it locks everyone out of two-step sign-in.
2. render.com → New → **Blueprint** → choose `George-Baron/ASO-POS` (use the branch you merged to, normally `main`). It reads `render.yaml`.
3. Fill the values it asks for:
   | Name | Value |
   |---|---|
   | `DATABASE_URL` | the Supabase string from D |
   | `MFA_ENCRYPTION_KEY` | from step 1 |
   | `ALLOWED_HOSTS` | `<your-name>.onrender.com` |
   | `FRONTEND_URL` and `CSRF_TRUSTED_ORIGINS` | `https://<your-name>.onrender.com` |
   | `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD` (12+ characters) | the first administrator |
   | `BOOTSTRAP_ORG`, `BOOTSTRAP_COMPANY_CODE`, `BOOTSTRAP_COMPANY_NAME` | your names |
   | `PAYSTACK_SECRET_KEY` | your Paystack **test** key `sk_test_...` (leave empty to keep card payments off) |
4. Deploy. Open `https://<your-name>.onrender.com/health/` (should say ok), then the site, sign in, set up MFA.
5. **Afterwards:** delete `BOOTSTRAP_ADMIN_PASSWORD` in Render → Environment. Run the SQL from D.5 again.
6. **Background jobs need no extra Render cron.** The app now runs webhook delivery every 10 seconds, and scheduled reports and approval escalation once a day after 03:00, inside the one web process. They do not run while the free plan is asleep; use a paid instance for go-live. (I told you earlier to add three cron jobs: that is no longer needed.)

## F. Set up inside the app (an admin, once)
Follow the order in `docs/RUN-IT-YOURSELF.md`, then: give the new Step 7–11 permissions to your roles (Settings → Roles); approval rules for expense, period reopen, sales order, commission run, leave request (Settings → Approval rules); accountant's review (Accounting → Accountant review); tax rules and payroll rules typed in and reviewed by a different person; then open **Reports → Go-live check**.

## G. Before real customers
Work through `docs/release/GO-LIVE-CHECKLIST.md` (15 items, all open), `DATA-LOAD-PLAN.md`, `ROLLBACK-PLAN.md`, `SUPPORT-RUNBOOK.md`. Take a backup and test the restore on Supabase (`ops/backup.sh`, `ops/verify_restore.sh` need PostgreSQL tools in Git Bash or WSL; or use Supabase's backup page) before go-live.

## What is in the zip
`backend/` Django API · `frontend/` React till and office app · `scripts/` Windows and Linux setup/dev/test · `ops/` backup, restore, load test · `render.yaml`, `render-build.sh`, `render-start.sh` · `docs/` guides, reports for every step, known gaps, release documents.

## Not yet proven (be honest with yourself)
Nothing here has run on your Windows PC, Render, Supabase, a real browser, a phone, tablet or printer, or with a real Paystack payment. The first run of each is the test. Report problems with the step, what you saw and a screenshot.
