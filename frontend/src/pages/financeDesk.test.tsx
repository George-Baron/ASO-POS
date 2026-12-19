import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { BudgetsPage, ChartReviewPage, ExpensesPage, FixedAssetsPage, JournalsPage, TaxRulesPage } from "./financeDesk";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso Stores", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
const page = (rows: unknown[], extra: object = {}) => JSON.stringify({ count: rows.length, results: rows, ...extra });
type Call = { key: string; body: any };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: Call[], perms: string[], routes: Record<string, () => Response>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    for (const [k, v] of Object.entries(routes)) if (key.startsWith(k)) return v();
    if (init?.method && init.method !== "GET") return new Response("{}", { status: 201 });
    return new Response(page([]));
  }));
}
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);


const accts = () => new Response(page([{ id: 1, code: "1120", name: "Bank", type: "asset", is_postable: true, is_active: true }, { id: 2, code: "5200", name: "Rent", type: "expense", is_postable: true, is_active: true }, { id: 3, code: "3000", name: "Capital", type: "equity", is_postable: true, is_active: true }]));
const A = "GET /api/v1/accounting/accounts/";

describe("tax rules", () => {
  const rule = (by: number, status = "draft") => () => new Response(page([{ id: 1, kind: "wht", name: "WHT rent", rate_percent: "10.0000", effective_from: "2026-01-01", source_note: "Accountant", status, created_by: by }]));
  it("shows Review only to a reviewer who did not type the rule", async () => {
    stub([], ["accounting.taxrule.view", "accounting.taxrule.review"], { "GET /api/v1/accounting/tax-rules/": rule(1) });
    wrap(<TaxRulesPage />);
    await screen.findByText("WHT rent");
    expect(screen.queryByRole("button", { name: /Review/ })).toBeNull();
    expect(screen.getByText("Waiting for someone else")).toBeInTheDocument();
  });
  it("lets a different reviewer review it", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.taxrule.view", "accounting.taxrule.review"], { "GET /api/v1/accounting/tax-rules/": rule(99) });
    wrap(<TaxRulesPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Review WHT rent from 2026-01-01" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/accounting/tax-rules/1/review/")).toBe(true));
  });
  it("sends a new rule with its source", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.taxrule.view", "accounting.taxrule.manage"], { [A]: accts });
    wrap(<TaxRulesPage />);
    const u = userEvent.setup();
    await u.type(await screen.findByLabelText("Name *"), "WHT rent"); await u.type(screen.getByLabelText("Rate, percent *"), "10"); await u.type(screen.getByLabelText("Where this rate came from *"), "Accountant 5 Jan");
    await u.click(screen.getByRole("button", { name: "Save as draft" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/accounting/tax-rules/")?.body).toMatchObject({ kind: "wht", name: "WHT rent", rate_percent: "10", source_note: "Accountant 5 Jan" }));
  });
});

describe("expenses", () => {
  const row = (status: string) => () => new Response(page([{ id: 4, reference: "EXP/00004", expense_date: "2026-11-10", payee: "Landlord", account_code: "5200", amount: "2500.0000", wht_amount: "0", receipt_ref: "R-9", no_receipt_reason: "", status, note: "" }]));
  it("sends a draft for approval, and only a poster can post an approved one", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.expense.view", "accounting.expense.create"], { "GET /api/v1/accounting/expenses/": row("draft") });
    wrap(<ExpensesPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Send EXP/00004 for approval" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/accounting/expenses/4/submit/")).toBe(true));
  });
  it("hides Post without accounting.expense.post", async () => {
    stub([], ["accounting.expense.view", "accounting.expense.create"], { "GET /api/v1/accounting/expenses/": row("approved") });
    wrap(<ExpensesPage />);
    await screen.findByText("Landlord");
    expect(screen.queryByRole("button", { name: "Post EXP/00004" })).toBeNull();
  });
  it("posts an approved expense for a poster", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.expense.view", "accounting.expense.post"], { "GET /api/v1/accounting/expenses/": row("approved") });
    wrap(<ExpensesPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Post EXP/00004" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/accounting/expenses/4/post/")).toBe(true));
  });
  it("shows a refusal from the server", async () => {
    stub([], ["accounting.expense.view", "accounting.expense.post"], { "GET /api/v1/accounting/expenses/": row("approved"), "POST /api/v1/accounting/expenses/4/post/": () => new Response(JSON.stringify({ code: "period_closed", detail: "The period is closed." }), { status: 409 }) });
    wrap(<ExpensesPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Post EXP/00004" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The period is closed.");
  });
});

describe("fixed assets", () => {
  const asset = (by: number, status = "draft") => () => new Response(page([{ id: 2, code: "A1", name: "Generator", cost: "120000.0000", salvage_value: "12000.0000", life_months: 12, in_service_date: "2026-09-05", accumulated: "0", book_value: "120000.0000", monthly: "9000.0000", status, created_by: by }]));
  it("does not offer review to the person who typed the asset", async () => {
    stub([], ["accounting.asset.view", "accounting.asset.review"], { "GET /api/v1/accounting/assets/": asset(1) });
    wrap(<FixedAssetsPage />);
    await screen.findByText(/Generator/);
    expect(screen.queryByRole("button", { name: "Review A1" })).toBeNull();
  });
  it("runs depreciation for an open period", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.asset.view", "accounting.asset.depreciate"], { "GET /api/v1/accounting/assets/": asset(99, "active"), "GET /api/v1/accounting/periods/": () => new Response(page([{ id: 8, name: "2026-11", start_date: "2026-11-01", end_date: "2026-11-30", status: "open" }, { id: 7, name: "2026-10", start_date: "2026-10-01", end_date: "2026-10-31", status: "closed" }])) });
    wrap(<FixedAssetsPage />);
    const u = userEvent.setup();
    await screen.findByText(/Generator/);
    const sel = await screen.findByLabelText("Period *");
    await waitFor(() => expect(sel.querySelectorAll("option")).toHaveLength(2)); // placeholder plus the one open period
    await u.selectOptions(sel, "8"); await u.click(screen.getByRole("button", { name: "Run depreciation" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/accounting/depreciation/")?.body).toEqual({ company: 1, period: 8 }));
  });
});

describe("budgets", () => {
  it("shows budget against actual and hides approval from the author", async () => {
    stub([], ["accounting.budget.view", "accounting.budget.review"], {
      "GET /api/v1/accounting/budgets/1/": () => new Response(JSON.stringify({ lines: [{ account: 2, account_code: "5200", account_name: "Rent", type: "expense", period_name: "2026-11", budget: "8000.0000", actual: "9500.0000", variance: "1500.0000" }], totals: { income: { budget: "0", actual: "0" }, expense: { budget: "8000.0000", actual: "9500.0000" } } })),
      "GET /api/v1/accounting/budgets/": () => new Response(page([{ id: 1, name: "FY26", start_date: "2026-11-01", end_date: "2026-11-30", status: "draft", created_by: 1 }])) });
    wrap(<BudgetsPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Open FY26" }));
    expect(await screen.findByText("5200 Rent")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve FY26" })).toBeNull();
  });
});

describe("journals", () => {
  it("will not post until debits equal credits and a reason is given", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.journal.view", "accounting.journal.post"], { [A]: accts });
    wrap(<JournalsPage />);
    const u = userEvent.setup();
    const post = await screen.findByRole("button", { name: "Post journal" });
    await u.type(screen.getByLabelText("Why *"), "Fix opening balance");
    await waitFor(() => expect(screen.getByLabelText("Line 1 account").querySelectorAll("option").length).toBeGreaterThan(1));
    await u.selectOptions(screen.getByLabelText("Line 1 account"), "1"); await u.selectOptions(screen.getByLabelText("Line 2 account"), "3");
    await u.type(screen.getByLabelText("Line 1 debit"), "500"); await u.type(screen.getByLabelText("Line 2 credit"), "400");
    expect(post).toBeDisabled(); expect(screen.getByRole("status")).toHaveTextContent("Not balanced yet");
    await u.clear(screen.getByLabelText("Line 2 credit")); await u.type(screen.getByLabelText("Line 2 credit"), "500");
    expect(screen.getByRole("status")).toHaveTextContent("Balanced"); expect(post).toBeEnabled();
    await u.click(post);
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/accounting/manual-journal/")?.body.lines).toHaveLength(2));
  });
  it("offers Reverse only to people who may reverse, and not on an entry already reversed", async () => {
    const e = (id: number, reversed: number | null) => ({ id, reference: `JE/0000${id}`, entry_date: "2026-11-02", source_type: "manual", memo: "m", total_debit: "10", reverses: null, reversed_by: reversed, lines: [] });
    stub([], ["accounting.journal.view", "accounting.journal.reverse"], { "GET /api/v1/accounting/journal/": () => new Response(page([e(1, null), e(2, 9)])) });
    wrap(<JournalsPage />);
    await screen.findByText("JE/00001");
    expect(screen.getByRole("button", { name: "Reverse JE/00001" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reverse JE/00002" })).toBeNull();
  });
});

describe("accountant review", () => {
  it("says no review is recorded, then records one", async () => {
    const calls: Call[] = []; stub(calls, ["accounting.account.view", "accounting.account.manage"], { "GET /api/v1/accounting/chart-review/": () => new Response(JSON.stringify({ reviewed: false, reviewer_name: "", reviewed_on: null, note: "" })) });
    wrap(<ChartReviewPage />);
    expect(await screen.findByText(/No review recorded yet/)).toBeInTheDocument();
    await userEvent.setup().type(screen.getByLabelText("Accountant's name *"), "A. Adeyemi");
    await userEvent.setup().click(screen.getByRole("button", { name: "Record the review" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/accounting/chart-review/")?.body.reviewer_name).toBe("A. Adeyemi"));
  });
});
