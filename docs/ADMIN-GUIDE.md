# Aso ERP — Phase 1 administrator guide

## First run
1. `cp .env.production.example .env`; fill `SECRET_KEY`, `MFA_ENCRYPTION_KEY`, `POSTGRES_PASSWORD`, hosts and email settings.
2. `docker compose up --build` (see KNOWN-GAPS #1: not yet run on a Docker host).
3. Create the first organisation, company and platform administrator (password is read from stdin or prompted):
   `docker compose exec web python manage.py bootstrap_org --organisation "Aso" --company-code ASO --company-name "Aso Retail Ltd" --admin-email you@example.com`
   This also seeds the five default roles. It is safe to run again.
4. Sign in. The Owner role requires two-step verification, so you will be taken to enrolment first: add the key to an
   authenticator app, confirm a code, and **store the ten recovery codes** (each works once, shown once).

## Structure and access
- Organisation → Company (legal entity, own base currency) → Branch → Warehouse → Stock location.
- A user holds **roles in a scope**: a whole company (every branch) or a single branch. A branch-scoped user cannot see or
  change another branch's data; the server enforces this on every request and the UI hides what you cannot use.
- Roles are bundles of permission codes (`module.resource.action`; `*` and `module.*` wildcards allowed). Only platform
  administrators define roles. Roles marked "requires MFA" force enrolment for everyone holding them.
- **Separation of duties:** mark two roles incompatible (`/api/v1/incompatible-roles/`) and nobody can hold both in one company.

## Inviting users
Sign-up is by invitation only. `POST /api/v1/invitations/` with the email and the role/company/branch assignments. The
invitee receives a link (valid 72 hours, single use) to `/accept-invite`, chooses a password (12+ characters, common passwords
refused) and gets exactly the assigned access. You can only invite into scopes where you hold the invite and assignment-manage permissions.

## Approvals
A policy says: for documents of a type and company, with an amount in [min, max), these steps must approve in order, each by
a holder of a given role. **If no active policy matches** (amount outside every policy's range, or no policy for that document type) the submission is **blocked** with `no_approval_policy` and audited as `approval.blocked_no_policy`; nothing is approved by default. The only exception is a document type the company has explicitly listed as low-risk (`auto_approve_doc_types` on the company); those are auto-approved and audited as `approval.auto_approved`. A matching policy always wins over the low-risk list. Keep policy ranges contiguous. By default the
creator cannot approve their own request, nor the poster, and one person cannot approve two steps; each rule can be turned off per policy.

## Audit trail
Every create, update, approval decision, login, failure and lockout writes an immutable audit event (who, when, what changed,
request id, IP, terminal). The database refuses `UPDATE` and `DELETE` on it. Auditors read it at **Audit trail**.

## Day to day
- API reference: `/api/docs/` (Swagger) and the committed `backend/openapi.yaml`. After changing an endpoint run `make schema`.
- Health: `/health/` (process) and `/ready/` (database). Logs are JSON with a request id also returned as `X-Request-ID`.
- Backups and restore drills: `docs/runbooks/backup-restore.md`.
