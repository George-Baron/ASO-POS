# Step 6 — Workflow unification and approvals centre

## Built
- One status history for every document. Database triggers write a history row (who, when, from, to, reason) on every table with a status. The four workflow document types also refuse any status change that does not come through the workflow service.
- Approvals centre: Pending, Mine to decide, Delegated to me, Overdue. Each row shows document, amount, requester, step, hours waiting, what changes if approved, and flags (overdue, escalated, no approver).
- Delegation: a person who can approve names a stand-in with an end date (max 90 days) and a reason. It expires on the end date and can be revoked. A stand-in can never approve what the delegator (or the stand-in) created.
- Fail closed: no eligible approver leaves the request pending and alerts administrators (audit `approval.no_approver` plus an in-app notification).
- Escalation: company sets hours; `escalate_approvals` alerts approvers and administrators once per step.
- Locked approved documents (`document_locked`, 409). Change comes through a reopen request that needs its own approval and creates version +1; a refused reopen leaves the document approved. Manual approved→draft is refused.
- Screens: new Approvals page (tabs, approve/reject, history viewer, delegation form and list, escalation hours).

## Tests
- Passed: backend 977 (957 earlier + 20 new in `core/tests/test_step6.py` and `purchasing/tests/test_status_history.py`), 0 failed. Frontend 271 passed (267 earlier + 4 new; three old approval tests rewritten for the centre). `ruff` clean, `lint-imports` 25 kept 0 broken, `makemigrations --check` clean, OpenAPI validates with no warnings, `tsc -b` clean, build OK. oxlint: only the existing set-state-in-effect warnings.
- Fixed on the way: one existing till test (`Print receipt`) was timing-dependent; it now waits for the print call.
- Not run: real browser or phone, responsive e2e on the new page, cron schedule for escalation, migrations on a copy of the live database.

## Commands
```
cd backend
python -m pytest -q
python manage.py migrate
python manage.py escalate_approvals     # run hourly from a scheduler
cd ../frontend
npx tsc -b && npx vitest run && npm run build
```
Known gaps 261–267 in `docs/KNOWN-GAPS.md`.

## You need to do
- Set the escalation hours (Approvals page, company manager).
- Add `<type>.reopen` approval rules if you want approved documents to be reopenable.
- Add a Render cron job for `escalate_approvals`.
