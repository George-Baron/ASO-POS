# Aso ERP: Build Instruction, Step 8: Finance Completion

Date: 2026-12-07. Canvas: Finance 9, 9b to 9l.

## Rules
1. Every rate, band, threshold and account mapping (VAT, withholding tax, income tax, depreciation methods) is typed in by the company from their accountant, versioned with an effective date and a source note, and reviewed by a different person. Nothing is built in. Until a reviewed rule set exists, the related posting is blocked.
2. Expenses with receipts and approval; petty cash with float and replenishment; fixed assets with monthly depreciation as one balanced journal per run, refused for a closed period.
3. Budgets by account, branch and period; actual from posted journals only.
4. Bank reconciliation: statement import, matching suggestions, a person confirms; no live bank calls.
5. Period close: checklist, lock, reopen only with a reason and approval.
6. Statements (trial balance, income statement, balance sheet, cash flow) read posted journals only and tie to the ledger.
7. Chart of accounts reviewed by the user's accountant before go-live; that review blocks release.

## Exit tests
- Every journal balances; posting to a closed period refused.
- Reversal creates an opposite journal and leaves the original untouched.
- Statements equal the ledger totals in a seeded test company created only inside tests.
- A rule set changed mid-year does not alter earlier periods.
- Accountant review recorded (not-run until the user reports it).

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
