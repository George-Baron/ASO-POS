# Aso ERP: Build Instruction, Step 5: Responsive Layouts and Device Checks

Date: 2026-12-07. Cross-cutting. The canvas boards are 1280x800 layout concepts; the real screens must adapt.

## Breakpoints
Phone (up to 600px), tablet (601 to 1024px), desktop (over 1024px). Test at 360, 768, 1024 and 1440 widths.

## Rules
1. Sidebar collapses to a menu button below 1024px; tables become card lists below 600px with the key fields first; forms stack to one column.
2. Till and approvals are designed first for tablet and phone: large touch targets (at least 44px), no hover-only actions, numeric keyboard for quantity and money.
3. Warehouse worker and driver screens are phone-first, work offline, and scan with the device camera or a paired scanner.
4. No horizontal page scroll; wide tables scroll inside their own container with the first column pinned.
5. Text stays readable at 200 percent zoom; colour is never the only status signal; keyboard reaches every control.
6. Print layouts for receipts, delivery notes, payslips and invoices are separate from screen layouts.

## Exit tests
- Automated screenshot checks at the four widths for the till, a table page, a form, the approvals centre and the dashboard: no overflow, no overlap.
- Accessibility check on those five screens with no critical failures.
- Real device checks the user performs and reports: one Android phone, one tablet, Safari on a Mac or iPad, one receipt printer. Not-run until the user reports.

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
