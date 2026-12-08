# Aso ERP: Build Instruction, Step 4: Administration, Security, Settings, PWA

Date: 2026-12-07. Canvas: Admin, AdmBranches, AdmWorkflows, AdmBackups, UserDirectory, PermMatrix, AccessReview, AuditTrail, DocLibrary.

## Rules
1. Screens for users, roles, permission matrix, branches, department and branch access, delegated and temporary access, sessions, lockouts, company profile, numbering, periods, currencies.
2. Permissions are enforced on the server on every request; hiding a button is not security. Role and approval limits are data, editable, with change history.
3. Users are invited, not given passwords; no password is shown or stored in plain text. Staging shows invitation links on screen only when no mail provider is set. Two-step sign-in is available.
4. Users, branches and documents with history are disabled or closed, never deleted.
5. Branches, bins, roles and categories are created by the company; nothing is seeded.
6. Backups: scheduled, with a test restore; a never-tested backup is marked so. Restore needs two people and a reason.
7. Notifications: in-app alerts first; email and SMS only when a provider is connected.
8. PWA: install on tablet and phone, offline shell, update prompt. Offline data rules from doc 30.

## Exit tests
- Admin creates a user and a role in the screens; the user can do exactly what the role allows and nothing else.
- Every screen has a permission test for allowed and refused.
- User outside a branch gets refusal on that branch's data through the API, not only on screen.
- Closed branch refuses new transactions and keeps history.
- Backup restore test on a copy works and is logged.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
