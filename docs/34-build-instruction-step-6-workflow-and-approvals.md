# Aso ERP: Build Instruction, Step 6: Workflow Unification and Approvals Centre

Date: 2026-12-07.

## Rules
1. One status history table for every document type: who, when, from, to, reason. No document changes status outside the workflow service.
2. One approvals centre: pending, mine, delegated, overdue, with the document, amount, requester and what changes if approved.
3. Separation of duties: the creator or preparer never approves their own document; a delegate cannot approve what the delegator created.
4. Fail closed: no approver found means the document waits and an administrator is alerted; it never passes.
5. Approval limits and levels are data set later in Administration; the quick start has two levels.
6. Escalation after a time set by the company, in-app first.
7. An approved document is locked; changes happen by a new version or a reversal that itself needs approval.

## Exit tests
- For every document type, history shows each change with the actor.
- Try to approve your own document through the API: refused.
- No approver configured: document stays pending and an alert exists.
- Delegation expires on its end date.
- No direct database or API path changes a status without a history row.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
