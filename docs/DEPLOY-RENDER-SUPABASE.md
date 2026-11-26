# Deploy on Render with a Supabase database (no Docker)

Staging first. One Render web service serves the API and the built till/office app at the same address, so cookies and sign-in work with no extra setup.

## 1. Supabase (the database)
1. Create a project. Save the database password.
2. Open **Connect** and copy the **Session pooler** connection string (port 5432, host `...pooler.supabase.com`, user `postgres.<project-ref>`). Do not use the "direct" host: it is IPv6-only and Render cannot reach it. Do not use the transaction pooler (port 6543).
3. Add `?sslmode=require` to the end. This is your `DATABASE_URL`.
4. **Lock the public door.** Supabase publishes tables in the `public` schema through its Data API. In Project Settings -> API, switch the Data API off if you do not use it. Also run this once in the SQL editor:
```sql
revoke all on all tables in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;
alter default privileges in schema public revoke all on tables from anon, authenticated;
alter default privileges in schema public revoke all on sequences from anon, authenticated;
```
Run it again after the first deploy has created the tables.

## 2. Render (the app)
1. New -> Blueprint -> pick `George-Baron/ASO-POS`. It reads `render.yaml`.
2. Fill the values it asks for:
   - `DATABASE_URL`: the Supabase string from step 1.
   - `MFA_ENCRYPTION_KEY`: run `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` and paste the result. Keep a copy somewhere safe: losing it locks every user out of two-step sign-in.
   - `ALLOWED_HOSTS` = `<name>.onrender.com`; `FRONTEND_URL` and `CSRF_TRUSTED_ORIGINS` = `https://<name>.onrender.com`.
   - `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD` (12+ characters), `BOOTSTRAP_ORG`, `BOOTSTRAP_COMPANY_CODE`, `BOOTSTRAP_COMPANY_NAME`: used only on the first start, when no company exists. Remove the password from Render afterwards.
3. Deploy. The build installs packages and builds the app; the start step creates the tables and the administrator, then serves.
4. Open `https://<name>.onrender.com/health/` (should answer ok), then the site, and sign in.

## Things to know
- **Free plan sleeps** after about 15 minutes idle; the first request wakes it (about a minute). Fine for staging, not for a live shop. Use a paid instance for go-live.
- **No separate worker.** Background jobs (event dispatch every 10 seconds, nightly stock check) run inside the one web process, with `CELERY_TASK_ALWAYS_EAGER`. While the free plan sleeps they do not run.
- **Staging mode** (`DJANGO_ENV=staging`) shows invitation links on screen because no email service is set. Add an SMTP service before using `prod`, which hides them.
- **Backups:** Supabase's free plan has no point-in-time backup. Run `ops/backup.sh` against the database on a schedule you control, and do the restore drill (`ops/verify_restore.sh`) before go-live.
- **Not run:** this has not been deployed by me; I cannot reach Render or Supabase from here. The first deploy is the test.
