# VAT, chart review, approval levels and card provider: what is known and what is not

Researched 2026-11-25 from public web pages. This is not tax advice and nothing here replaces a qualified Nigerian accountant. Public sources are secondary (news and guide sites); confirm against the Nigeria Revenue Service or the accountant before filing anything.

## 1. VAT (found online)
- Rate: **7.5%** under the Nigeria Tax Act 2025, in force from **1 January 2026**. ([TheCable](https://www.thecable.ng/full-list-sanitary-pads-products-energy-exports-land-items-exempted-from-vat-in-new-tax-law/), [Startbuddi](https://startbuddi.com/blog/vat-for-small-businesses-in-nigeria/))
- **Zero-rated** (charged at 0%, input VAT still recoverable): basic food, medical and pharmaceutical products and services, educational books and tuition, local fertiliser, feed, seeds and livestock, exports, electric vehicles.
- **Exempt** (no VAT, input VAT not recoverable): baby products, locally made sanitary pads, shared road transport, agricultural equipment, land and buildings, money and securities, assistive devices.
- **Small-business relief:** a business with turnover of N100 million or less, fixed assets of N250 million or less and no professional services need not charge VAT or file monthly. It can opt in.
- Returns and payment are due by the **21st of the following month**.
- Input VAT on services and fixed assets is now recoverable, only for taxable sales; a mixed business claims the taxable share only.
- E-invoicing (NRS Merchant-Buyer Solution) phases in by turnover: above N5bn from Nov 2025, N1bn to N5bn from 1 Jul 2026, below N1bn from 1 Jul 2027.

### What this means for the system (open, needs the owner or accountant)
1. The till currently charges **0% tax** on every sale. Nothing is wrong with the rate being 7.5%; the gap is that VAT is not wired in (gap 75).
2. Are your clients' shops above the N100m threshold? If not, they may legally charge no VAT.
3. Are shelf prices **VAT-inclusive or exclusive**? The system adds tax on top of the price (exclusive). Most retail shelf prices are inclusive, which changes the arithmetic.
4. Each product needs a class: standard 7.5%, zero-rated or exempt. Classifying products is the accountant's call.

## 2. Accountant chart-of-accounts review
Not something the web can answer: it needs a named person to review the chart and sign off. The chart can be pasted in as CSV on the Chart of accounts screen. Next step on our side is to export the current chart for the accountant with the questions in doc 08 section 7.

## 3. Roles and approval levels
A business decision, not a fact to look up. The system can enforce any ladder you choose (creator cannot approve, poster cannot approve, fail-closed). Needed from you: which roles exist, and the money limit at each level for price changes, returns, stock adjustments and purchases. No amounts have been invented.

## 4. Card and bank provider
Today a card or transfer sale is recorded with a typed approval code or reference; no provider is connected, so nothing is blocked. Shortlist for when you integrate:
- **Paystack Terminal** (physical terminal, Nigeria only: Visa, Mastercard, Verve, USSD, transfer). Listed fees: card 0.5% capped at N1,000; USSD and transfer 1.5% + N100 capped at N2,000. Its page says it has a Terminal API but does not show how an amount reaches the device; the developer docs must be read. ([Paystack Terminal](https://paystack.com/terminal/))
- Flutterwave and Moniepoint were not verified in this research.
Decision needed: which provider, and whether the till should send the amount to the terminal automatically or keep the cashier typing the approval code (the current, working way).

## 5. Decisions taken 2026-11-25 and what was built
- **VAT:** per-product class, prices exclusive. Built: company VAT switch (off by default, 7.5% preset, editable) on the Till rules screen; VAT class on each product; server sets the rate; the till shows subtotal and VAT. 4 backend and 3 frontend tests.
- **Approval levels:** two levels (manager, then finance manager from an amount you type). Built into the quick start on Approval rules. Amounts are yours to enter.
- **Card/bank provider:** keep typing the approval code. No integration.
- **Chart-of-accounts review:** still waiting for the accountant.

## 6. Test status after this work
Backend 543 passed; ruff clean; 17 import contracts kept; no migration drift. Frontend 158 passed; type check and build clean. Not run: live browser walk-through of the new screens, Windows scripts, real tablet or printer, CI.
