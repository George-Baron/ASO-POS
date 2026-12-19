# Data load plan

Rule: **nothing is seeded**. All data is typed in or imported by you, and every figure goes through the same screens and checks as daily work.

## Order
1. Company, branches, warehouses, locations, roles, users (Settings).
2. Chart of accounts (typed in) and **accountant review recorded**. Fiscal periods.
3. Units, categories, brands. Then **Import and export > Products** (CSV: sku, name, unit_code). Prices are set on the Pricing screens.
4. **Customers** and **Suppliers** by CSV. Re-running a file is safe: rows already there are skipped and problems are listed with the row number.
5. Tax rules and payroll rules typed in, then reviewed by a different person.
6. **Opening stock**: receive stock through the normal receiving or adjustment screens (with cost), so the stock ledger and the books agree. Do not try to import stock by CSV.
7. **Opening balances** (bank, debtors, creditors, fixed assets): journals or the asset register, approved by a second person.
8. Count the stock and compare with the stock valuation report. Compare the trial balance with your last books. Fix differences by **reversal**, never by editing.

## Rehearse first
Do the whole load once on a copy (a second Supabase project or a restored backup). Check totals. Only then repeat on the live system.

## Rules for CSV files
UTF-8 CSV, one header row, at most 5,000 rows per file, 5 MB. Download the template on the Import screen. Cells starting with `=`, `+`, `-` or `@` are exported with a leading quote so Excel does not run them as formulas.
