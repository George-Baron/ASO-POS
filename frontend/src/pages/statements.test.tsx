import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { FinancialStatementsPage } from "./statements";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const periods = [{ id: 1, name: "2026-10", start_date: "2026-10-01", end_date: "2026-10-31", status: "open" }, { id: 2, name: "2026-09", start_date: "2026-09-01", end_date: "2026-09-30", status: "closed" }];
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: { key: string; body: any }[], perms: string[], opts: { balanced?: boolean } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (url.includes("/checks/")) return new Response(JSON.stringify({ can_close: false, blockers: [{ code: "bank_unreconciled", message: "Bank statement GTB Oct is not reconciled." }] }));
    if (init?.method === "POST") return new Response("{}", { status: 200 });
    if (url.includes("/statements/balance-sheet/")) return new Response(JSON.stringify({ assets: [{ code: "1100", name: "Cash", amount: "5600" }], liabilities: [], equity: [{ code: "3000", name: "Capital", amount: "5000" }], current_earnings: "600", total_assets: "5600", total_liabilities: "0", total_equity: "5600", balanced: opts.balanced ?? true }));
    if (url.includes("/statements/income/")) return new Response(JSON.stringify({ income: [{ code: "4100", name: "Sales", amount: "1000" }], expenses: [{ code: "5100", name: "Cost of sales", amount: "400" }], total_income: "1000", total_expenses: "400", net_income: "600" }));
    if (url.startsWith("/api/v1/accounting/periods/")) return new Response(page(periods));
    if (url.startsWith("/api/v1/accounting/accounts/")) return new Response(page([{ id: 40, code: "1100", name: "Cash", type: "asset", is_postable: true, is_active: true }, { id: 30, code: "3000", name: "Retained earnings", type: "equity", is_postable: true, is_active: true }]));
    return new Response("{}", { status: 404 });
  }));
}
const wrap = () => render(<MemoryRouter><AuthProvider><FinancialStatementsPage /></AuthProvider></MemoryRouter>);

it("shows what blocks a close and only offers Close on open periods, Reopen on closed ones", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["accounting.journal.view", "accounting.period.view", "accounting.period.manage", "accounting.period.reopen"]);
  wrap();
  await screen.findByText("2026-10");
  expect(screen.getByRole("button", { name: "Reopen 2026-09" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Close 2026-09" })).toBeNull();
  await userEvent.setup().click(screen.getByRole("button", { name: "Check 2026-10" }));
  expect(await screen.findByText(/GTB Oct is not reconciled/)).toBeInTheDocument();
});

it("a viewer cannot close or reopen periods", async () => {
  stub([], ["accounting.journal.view", "accounting.period.view"]);
  wrap();
  await screen.findByText("2026-10");
  expect(screen.queryByRole("button", { name: /Close 2026-10|Reopen|Check/ })).toBeNull();
});

it("income statement shows profit; balance sheet shows current earnings and warns if it does not balance", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["accounting.journal.view", "accounting.period.view"], { balanced: false });
  wrap();
  const u = userEvent.setup();
  await u.click(screen.getByRole("tab", { name: "Income statement" }));
  await u.click(screen.getByRole("button", { name: "Show" }));
  expect(await screen.findByText("Net profit")).toBeInTheDocument();
  await u.click(screen.getByRole("tab", { name: "Balance sheet" }));
  await u.click(screen.getByRole("button", { name: "Show" }));
  expect(await screen.findByText(/Current earnings \(not yet closed\)/)).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(/does not balance/);
});

it("year-end close sends the range and the chosen equity account after confirmation", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["accounting.journal.view", "accounting.period.manage"]);
  vi.spyOn(window, "confirm").mockReturnValue(true);
  wrap();
  const u = userEvent.setup();
  await u.click(screen.getByRole("tab", { name: "Year-end close" }));
  await u.type(await screen.findByLabelText("Year starts *"), "2026-01-01");
  await u.type(screen.getByLabelText("Year ends *"), "2026-12-31");
  expect(screen.queryByRole("option", { name: /1100/ })).toBeNull();
  await u.selectOptions(screen.getByLabelText("Retained earnings account *"), "30");
  await u.click(screen.getByRole("button", { name: "Close the year" }));
  expect(await screen.findByText("The year is closed.")).toBeInTheDocument();
  expect(calls.find((c) => c.key === "POST /api/v1/accounting/year-end-close/")?.body).toEqual({ company: 1, start_date: "2026-01-01", end_date: "2026-12-31", retained_earnings: 30 });
});
