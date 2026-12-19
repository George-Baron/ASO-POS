# Support runbook

## First questions
What screen, what time, who, what did they expect, what message did they see. Ask for the **request id** (shown with errors, also in Integration log and the server log).

## Common problems
| Symptom | Look at | Usual cause and fix |
|---|---|---|
| "You do not have permission" | Settings > Permission matrix, Access review | Role lacks the permission, or the grant is for another branch. Change the role; the person must sign in again. |
| Cannot sign in | Users, Account | Locked after repeated failures (wait for the lock time, or an admin resets). MFA device lost: admin resets MFA. |
| Period closed, cannot post | Accounting > Fiscal periods | Request a **period reopen**; a different person approves. |
| Approval stuck | Approvals | Nobody holds the approver role at that level, or the requester is the only holder (preparer never approves). Add an approver. |
| Till offline | Till screen | Sales queue on the device and sync later; do not clear browser data on that device. |
| Stock not available | Stock holds, Product finder | Item on hold (failed inspection or recall), or in another location. |
| Webhook not arriving | Webhooks, Integration log | Receiver answered an error, or `deliver_webhooks` cron not running. Use "Send again". |
| Scheduled report missing | Report builder > Scheduled reports | `run_scheduled_reports` cron not running, or the owner lost the permission (the error shows there). |
| Import rejected rows | Import and export | Read the row problems, fix the file, run it again (existing rows are skipped). |

## Never
Edit the database by hand. Delete audit rows. Share the admin login. Paste secrets in chat or email.

## Release check
Run `python manage.py release_check --company <id>` after any settings change. `--strict` fails while anything is open.

## Escalate
Money records wrong, data missing, or suspected unauthorised access: stop, keep the request ids, take a backup, call the owner.
