# Go-live checklist and sign-off

Nothing here is ticked by the software on your behalf. The **Release check** (Reports, or `python manage.py release_check --company <id>`) shows what the system can prove from its own records. The rest needs a person.

Mark each line **Done**, **Open** or **Not applicable**. Anything not done stays listed as Open. Do not sign over an open item without writing why.

| # | Item | Who | Evidence | Status | Name / date |
|---|---|---|---|---|---|
| 1 | Doc 21 run-it-yourself checklist passed on the Windows machine (`setup.ps1`, `test.ps1`, till walk-through) | Owner | Printed or saved checklist | Open | |
| 2 | Accountant reviewed the chart of accounts and recorded it (Accounting > Accountant review) | Accountant | Release check line "chart review" is ok | Open | |
| 3 | Tax rules typed in (VAT, withholding if used) with a source note, reviewed by a different person | Accountant + reviewer | Tax rules screen shows "reviewed" | Open | |
| 4 | Payroll rules and tax bands typed in and reviewed (if payroll runs here) | HR + reviewer | Payroll rules screen | Open | |
| 5 | Roles chosen; each person has only what they need; preparer and approver are different people | Owner | Permission matrix and Access review printed | Open | |
| 6 | Approval limits set for: expense, period reopen, sales order, commission run, leave request (and any other you use) | Owner | Approval rules screen | Open | |
| 7 | Payment provider decision made. Test key only until you decide; a live key goes in Render settings, never in code | Owner | Written decision; one small real payment and refund after switching | Open | |
| 8 | `BOOTSTRAP_ADMIN_PASSWORD` removed from Render settings; first admin has MFA | Owner | Release check line ok | Open | |
| 9 | Backup restore drill passed **on the real host** (Supabase/Render), result recorded | Owner | Settings > Backups shows a tested backup | Open | |
| 10 | Background jobs confirmed running on a paid, always-on Render instance (webhooks, scheduled reports, approval escalation run inside the web process); daily backup scheduled | Owner | Render logs; a scheduled report appears in the Document library | Open | |
| 11 | Device checks: Android phone, tablet, Safari on Mac and iPad, 80 mm receipt printer, A4 print (invoice, delivery note, payslip) | Staff | Filled device sheet | Open | |
| 12 | Data loaded by CSV (see DATA-LOAD-PLAN.md); opening stock and balances posted through the normal screens and checked against your own count | Owner + accountant | Import results; stock count; trial balance | Open | |
| 13 | User acceptance testing by your own staff on real tasks (sell, return, receive stock, pay a bill, close a period) | Staff leads | UAT notes | Open | |
| 14 | Support runbook read by whoever answers staff questions | Owner | | Open | |
| 15 | Rollback plan read; the person who would run it is named | Owner | | Open | |

## Sign-off
I have read the open items above and accept going live with them as listed.

Owner: ____________________  Date: ________

Accountant: ____________________  Date: ________
