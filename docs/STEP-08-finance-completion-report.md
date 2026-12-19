# Step 8: Finance completion

## Built
- **Tax rule sets:** rate, start date, source note and tax account typed in by the company. A different person reviews. A reviewed rule is never edited; a change is a new version with a later start date, so earlier periods keep their rate. No reviewed rule in force means the posting that needs it is refused. Nothing is built in.
- **Expenses:** receipt number or a reason, approval through the approval engine by a different person, then posting (debit expense, credit bank, cash or petty cash, and credit the tax account for withholding from a reviewed rule). The withholding rate is stored on the expense, so a later rule never changes it.
- **Petty cash:** funds with a float and their own account. Spending is refused past what the fund holds. Top-up posts exactly what is missing, worked out from the books.
- **Fixed assets and depreciation:** straight line over the months typed for each asset, reviewed by a different person before it depreciates. One run per period is one balanced journal; the same period twice changes nothing; periods run in order; the charge stops at cost less salvage; a closed period refuses.
- **Budgets:** by account, branch and period; approved by a different person and then locked; budget against actual from posted journals only.
- **Period reopen:** needs a reason and an approved request from a different person; one approval reopens once.
- **Journals screen:** type a journal (must balance, must have a reason, same key twice gives the same entry) and reverse one (opposite entry; the original untouched).
- **Accountant review of the chart:** recorded (name, date, note).
- **Screens:** Tax rules, Expenses, Petty cash, Fixed assets, Budgets, Journals, Accountant review; period screen has "Ask to reopen".

## Tests
- **Passed:** backend 1045 (1022 + 23 new in `accounting/tests/test_step8.py`), 0 failed. Frontend 307 (294 + 13), 0 failed. `ruff` clean, `lint-imports` 25 kept 0 broken, `makemigrations --check` clean, OpenAPI validates with no warnings, `tsc -b` clean, build OK.
- Exit tests: every journal balances (checked for expense, depreciation, manual); posting to a closed period refused (expense and depreciation); reversal makes an opposite journal and leaves the original; statements equal the ledger in a test company created only inside the test (income statement net, balance sheet balanced, total debits equal total credits); a rule changed mid-year does not change earlier periods.
- **Not run:** accountant review (waits for you to report it; the record exists), real browser or phone check of the new screens, responsive browser check, migrations on a copy of the live database, bank or tax authority calls (off by design).

## Commands
```
cd backend
python manage.py migrate
python -m pytest -q
cd ../frontend
npx tsc -b && npx vitest run && npm run build
```
Known gaps 276 to 284 in `docs/KNOWN-GAPS.md`.

## You need to do
- Give your accountant the chart of accounts for review, then record it in Accountant review. This blocks release.
- Type in the withholding tax rule(s) with the source, and have a different person review them.
- Assign the new permissions to roles; add approval rules for `expense` and `period_reopen`.
- Tell me the cash flow statement grouping rules and any withholding or income tax return rules when you want them built.
