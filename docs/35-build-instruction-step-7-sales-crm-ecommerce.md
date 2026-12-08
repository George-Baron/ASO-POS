# Aso ERP: Build Instruction, Step 7: Sales, CRM and E-commerce

Date: 2026-12-07. Canvas: Sales, Quotations, SalesOrders, CustomerCredit, SalesDiscounts, SalesChannels, SalReps, SalCommission, Crm*, Ecommerce, Ec*.

## Rules
1. Quotation to order to reservation to pick to delivery to invoice to payment, each step linked and each by packaging.
2. Customer credit: limit, terms and holds set by the company; an order beyond limit needs approval.
3. Discounts follow the price resolver and approval limits; no free-typed price outside a rule.
4. Commission: rate typed by the company; qualifying sales are posted sales minus returns; a commission run needs a separate approver and posts an expense and a payable; never paid automatically.
5. CRM: lead to customer and opportunity in one step; duplicate phone or email warning; lost needs a reason; won opportunity opens a quotation.
6. E-commerce: same stock ledger and price resolver as the till; stock reserved when payment is confirmed; delivery fee zones typed by the company; returns through the same return engine.
7. Payments: Paystack in test mode with the provider sandbox; a payment notice arriving twice creates one order; real money only after the user authorises a provider and keys are stored outside code.

## Exit tests
- Oversell: two orders for the last unit, one fails.
- Same payment notice twice: one order, one journal.
- Online and till sale of the same last unit: one wins.
- Return of an online order restores stock and posts a reversal.
- Sandbox payment run completed by the user and reported (not-run until then).

## Report
Phase report format. List exact commands run, tests passed, failed and not-run separately. Say what you could not check in a real browser, tablet, printer or phone. Do not report a feature as working unless a test or a real run showed it.
