import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { parseStatement } from "../lib/bankParse";
import { BankReconciliationPage } from "./bank";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const lines = [
  { id: 11, line_no: 1, txn_date: "2026-11-05", description: "Transfer in", reference: "", amount: "100.0000", matched_journal_line: null },
  { id: 12, line_no: 2, txn_date: "2026-11-06", description: "Done", reference: "", amount: "5.0000", matched_journal_line: 9 }];
const st = (status = "open") => ({ id: 1, company: 1, account: 40, account_code: "1100", account_name: "Cash", reference: "GTB Nov", period_start: "2026-11-01", period_end: "2026-11-30", opening_balance: "0", closing_balance: "105.0000", status, lines_total: 2, lines_matched: 1, lines });
const summary = { cleared_book_balance: "5.0000", book_balance: "5.0000", difference: "100.0000", outstanding_total: "0", lines_unmatched: 1, outstanding_in_books: [] };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: { key: string; body: any }[], perms: string[], status = "open") {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST") return new Response(JSON.stringify(st(status)), { status: 200 });
    if (url.includes("/summary/")) return new Response(JSON.stringify(summary));
    if (url.includes("/candidates/")) return new Response(JSON.stringify([{ journal_line: 77, date: "2026-11-05", reference: "JE/00001", description: "Sale", amount: "100.0000" }]));
    if (url.startsWith("/api/v1/accounting/bank-statements/1/")) return new Response(JSON.stringify(st(status)));
    if (url.startsWith("/api/v1/accounting/bank-statements/")) return new Response(page([st(status)]));
    if (url.startsWith("/api/v1/accounting/accounts/")) return new Response(page([{ id: 40, code: "1100", name: "Cash", type: "asset", is_postable: true, is_active: true }, { id: 50, code: "5100", name: "Bank charges", type: "expense", is_postable: true, is_active: true }]));
    return new Response("{}", { status: 404 });
  }));
}
const wrap = () => render(<MemoryRouter><AuthProvider><BankReconciliationPage /></AuthProvider></MemoryRouter>);

it("parses pasted statement rows and names the first bad row", () => {
  expect(parseStatement("2026-11-05, Transfer from Ada, Lagos, 100000\n2026-11-28, Charge, -25").lines).toEqual([
    { txn_date: "2026-11-05", description: "Transfer from Ada, Lagos", amount: "100000" }, { txn_date: "2026-11-28", description: "Charge", amount: "-25" }]);
  expect(parseStatement("5 Nov, x, 10").error).toMatch(/Row 1.*date/);
  expect(parseStatement("2026-11-05, x, 1,000").error).toMatch(/Row 1.*comma/);
  expect(parseStatement("2026-11-05, x, 12 000").lines[0].amount).toBe("12000");
  expect(parseStatement("  ").error).toMatch(/at least one/);
});

it("finds a match for an unmatched line and sends the chosen ledger line", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["accounting.bank.view", "accounting.bank.reconcile"]);
  wrap();
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Open GTB Nov" }));
  expect(await screen.findByText(/Difference/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Find match for line 2" })).toBeNull();
  await u.click(screen.getByRole("button", { name: "Find match for line 1" }));
  await u.click(await screen.findByRole("button", { name: "Match to JE/00001" }));
  expect(calls.find((c) => c.key === "POST /api/v1/accounting/bank-statements/1/match/")?.body).toEqual({ line: 11, journal_line: 77 });
});

it("books a bank charge against the chosen account, never the bank account itself", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["accounting.bank.view", "accounting.bank.reconcile"]);
  wrap();
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Open GTB Nov" }));
  await u.click(await screen.findByRole("button", { name: "Book line 1" }));
  expect(screen.queryByRole("option", { name: /1100/ })).toBeNull();
  await u.selectOptions(await screen.findByLabelText("Other account *"), "50");
  await u.click(screen.getByRole("button", { name: "Post and match" }));
  expect(calls.find((c) => c.key === "POST /api/v1/accounting/bank-statements/1/book/")?.body).toMatchObject({ line: 11, account: 50 });
});

it("a viewer sees the statement but no actions", async () => {
  stub([], ["accounting.bank.view"]);
  wrap();
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Open GTB Nov" }));
  await screen.findByText("Transfer in");
  expect(screen.queryByRole("button", { name: /Find match/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Finish reconciliation" })).toBeNull();
});
