# Aso ERP

Modular-monolith ERP: Django + DRF + PostgreSQL + Celery/Redis backend, React + TypeScript frontend.
**Status: Phase 1 (core platform) built.** See `docs/KNOWN-GAPS.md` for what is not done or not verified.

```
backend/    Django project. apps/core = identity, MFA, tenancy, RBAC, approvals, audit, numbering
frontend/   React app shell (Vite)
ops/        backup / restore / restore-drill scripts
docs/       admin guide, runbooks, known gaps
e2e/        Playwright browser smoke test
```

## Run it on your own computer (no Docker)
Install Python 3.12 or 3.13, Node.js 22 LTS (22.12 or newer) and PostgreSQL 16, then:
```
# Mac / Linux                      # Windows (PowerShell)
scripts/setup                      scripts\setup.ps1     # once: packages, database, tables, first administrator
scripts/dev                        scripts\dev.ps1       # every time: prints the web address to open
scripts/test                       scripts\test.ps1      # all automatic checks, with a PASS/FAIL summary
```
Step-by-step walk-through: `docs/RUN-IT-YOURSELF.md`. Production deployment (Docker or not): `docs/ADMIN-GUIDE.md`.

## Develop and test
```
make setup / dev / test   # same as the scripts
make test      # backend pytest, import contracts, ruff, frontend typecheck + tests
make schema    # regenerate backend/openapi.yaml (CI fails if it is stale)
```
Backend tests need PostgreSQL (default `postgres://aso:aso@localhost:5433/aso`, override with `TEST_DATABASE_URL`).

## Architecture rules enforced in code
- Layering `api → services → selectors → models`, checked by `import-linter` in CI.
- Company/branch-scoped models have **no unscoped default manager**: a query without `.for_user(user)` or an explicit
  `.unscoped()` raises. Branch isolation is therefore a property of the data layer, not of each view.
- Permissions fail closed: an API action without a `permission_map` entry is denied.
- Audit rows are append-only at the database (trigger), not just by convention.
- Money-adjacent numbering is allocated under row locks inside the document's transaction (no gaps on rollback).
