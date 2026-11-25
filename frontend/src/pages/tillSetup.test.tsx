import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { CashierPinsPage, ChartOfAccountsPage, DevicesPage, FiscalPeriodsPage, LoyaltyRulePage, SalesAccountsPage, TillRulesPage } from "./tillSetup";

const me = (...perms: string[]) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })),
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});
type Call = { key: string; body: unknown };
function mock(routes: Record<string, unknown>) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`;
    calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = routes[key];
    return hit === undefined ? new Response("{}", { status: 404 }) : new Response(JSON.stringify(hit), { status: 200 });
  }));
  return calls;
}
const wrap = (ui: React.ReactElement) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
beforeEach(() => { document.cookie = "csrftoken=t"; localStorage.clear(); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });

const role = (type: string, options: { id: number; code: string; name: string }[], account: unknown = null) => ({ type, account, options });
const posting = (account: unknown = null) => ({ company: 1, complete: !!account, roles: {
  cash: role("asset", [{ id: 11, code: "1100", name: "Cash" }]), bank: role("asset", [{ id: 11, code: "1100", name: "Cash" }]),
  revenue: role("income", [{ id: 41, code: "4100", name: "Sales" }]), vat_payable: role("liability", [{ id: 21, code: "2100", name: "VAT" }]),
  cogs: role("expense", [{ id: 51, code: "5100", name: "COGS" }]), inventory: role("asset", [{ id: 12, code: "1200", name: "Stock" }]) } });

describe("till setup screens", () => {
  it("sales accounts: save is blocked until all six are chosen, then sends ids", async () => {
    const calls = mock({ "GET /api/v1/auth/me/": me("sales.setup.manage"), "GET /api/v1/sales/posting-accounts/?company=1": posting(),
      "PUT /api/v1/sales/posting-accounts/": posting({ id: 1 }) });
    wrap(<SalesAccountsPage />);
    expect(await screen.findByText("Not set up yet.")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    const user = userEvent.setup();
    for (const [label, id] of [["Cash received (asset)", "11"], ["Card and transfer receipts (bank) (asset)", "11"], ["Sales revenue (income)", "41"], ["VAT payable (liability)", "21"], ["Cost of goods sold (expense)", "51"], ["Inventory (stock value) (asset)", "12"]])
      await user.selectOptions(screen.getByLabelText(label), id);
    expect(save).toBeEnabled();
    await user.click(save);
    expect(await screen.findByText(/Till sales can now post/)).toBeInTheDocument();
    expect(calls.find((c) => c.key.startsWith("PUT"))!.body).toEqual({ company: 1, cash: 11, bank: 11, revenue: 41, vat_payable: 21, cogs: 51, inventory: 12 });
  });

  it("sales accounts: says to load the chart when there is nothing to pick", async () => {
    const empty = posting(); for (const r of Object.values(empty.roles)) r.options = [];
    mock({ "GET /api/v1/auth/me/": me("sales.setup.manage"), "GET /api/v1/sales/posting-accounts/?company=1": empty });
    wrap(<SalesAccountsPage />);
    expect(await screen.findByText(/Load your chart of accounts first/)).toBeInTheDocument();
  });

  it("devices: the token is shown once and can be dismissed", async () => {
    const dev = { id: 5, terminal_code: "T01", kind: "terminal", name: "Till 1", status: "active", token_prefix: "abcd", last_seen_at: null, app_version: "" };
    let list = { count: 0, results: [] as object[] };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      const m = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("sales.device.view", "sales.device.manage")));
      if (url === "/api/v1/sales/terminals/") return new Response(JSON.stringify({ count: 1, results: [{ id: 3, code: "T01", name: "Front" }] }));
      if (url === "/api/v1/sales/devices/" && m === "POST") { list = { count: 1, results: [dev] }; return new Response(JSON.stringify({ ...dev, token: "SECRET-TOKEN-123" }), { status: 201 }); }
      if (url === "/api/v1/sales/devices/") return new Response(JSON.stringify(list));
      return new Response("{}", { status: 404 });
    }));
    wrap(<DevicesPage />);
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("Terminal *"), "3");
    await user.type(screen.getByLabelText("Name *"), "Till 1");
    await user.click(screen.getByRole("button", { name: "Register" }));
    expect(await screen.findByDisplayValue("SECRET-TOKEN-123")).toBeInTheDocument();
    expect(screen.getByText(/shown only once/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "I have copied it" }));
    expect(screen.queryByDisplayValue("SECRET-TOKEN-123")).toBeNull();
    expect(await screen.findByText("abcd")).toBeInTheDocument();
  });

  it("cashier PINs: sets a PIN for the chosen person and never shows it", async () => {
    const calls = mock({ "GET /api/v1/auth/me/": me("sales.device.view", "sales.device.manage"), "GET /api/v1/sales/cashiers/?company=1": [],
      "GET /api/v1/users/?page_size=200": { count: 1, results: [{ id: 9, email: "c@x.com", full_name: "Chi", is_active: true }] },
      "POST /api/v1/sales/cashiers/set-pin/": { user: 9, enrolled: true } });
    wrap(<CashierPinsPage />);
    const user = userEvent.setup();
    await screen.findByRole("option", { name: "Chi" });
    await user.selectOptions(screen.getByLabelText("Person *"), "9");
    await user.type(screen.getByLabelText("PIN *"), "4821");
    await user.click(screen.getByRole("button", { name: "Set PIN" }));
    expect(await screen.findByText("PIN saved.")).toBeInTheDocument();
    expect(calls.find((c) => c.key.startsWith("POST"))!.body).toEqual({ company: 1, user: 9, pin: "4821" });
    expect(screen.getByLabelText("PIN *")).toHaveValue("");
  });

  it("chart: a refused file shows the server's reason and loads nothing", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("accounting.account.view", "accounting.account.manage")));
      if (url.startsWith("/api/v1/accounting/accounts/import/")) return new Response(JSON.stringify({ detail: "Row 2: unknown type 'cash'.", code: "bad_account_type" }), { status: 400 });
      if (url.startsWith("/api/v1/accounting/accounts/")) return new Response(JSON.stringify({ count: 0, results: [] }));
      void init; return new Response("{}", { status: 404 });
    }));
    wrap(<ChartOfAccountsPage />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("CSV"), "code,name,type{enter}1,Cash,cash");
    await user.click(screen.getByRole("button", { name: "Load chart" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/unknown type/);
  });

  it("fiscal periods: creating a year reports how many were made", async () => {
    const calls = mock({ "GET /api/v1/auth/me/": me("accounting.period.view", "accounting.period.manage"), "GET /api/v1/accounting/periods/": { count: 0, results: [] },
      "POST /api/v1/accounting/periods/generate/": new Array(12).fill({}) });
    wrap(<FiscalPeriodsPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create 12 periods" }));
    await waitFor(() => expect(screen.getByText(/Created 12 monthly periods/)).toBeInTheDocument());
    expect((calls.find((c) => c.key.startsWith("POST /api/v1/accounting/periods/generate"))!.body as { company: number }).company).toBe(1);
  });

  it("loyalty rule: shows it off by default and saves the company's own numbers", async () => {
    const calls = mock({ "GET /api/v1/auth/me/": me("customers.loyalty.manage"), "GET /api/v1/customers/loyalty-rule/?company=1": { company: 1, earn_points: 0, per_amount: "0.0000" },
      "PUT /api/v1/customers/loyalty-rule/": { company: 1, earn_points: 2, per_amount: "100.0000" } });
    wrap(<LoyaltyRulePage />);
    const pts = await screen.findByLabelText("Points earned");
    expect(pts).toHaveValue(0);
    expect(screen.getByLabelText("For every amount spent")).toBeDisabled();
    const u = userEvent.setup();
    await u.clear(pts); await u.type(pts, "2");
    const per = screen.getByLabelText("For every amount spent");
    await u.clear(per); await u.type(per, "100");
    await u.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Tills pick this up/)).toBeInTheDocument();
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toEqual({ company: 1, earn_points: 2, per_amount: "100" });
  });

  it("till rules: VAT is off by default and saves the switch and the rate", async () => {
    const base = { company: 1, max_discount_percent: "0.0000", receipt_header: "", receipt_footer: "", vat_enabled: false, vat_rate: "7.5000" };
    const calls = mock({ "GET /api/v1/auth/me/": me("sales.setup.manage"), "GET /api/v1/sales/settings/?company=1": base, "PUT /api/v1/sales/settings/": { ...base, vat_enabled: true } });
    wrap(<TillRulesPage />);
    const rate = await screen.findByLabelText("VAT rate (%)");
    expect(rate).toBeDisabled();
    expect(rate).toHaveValue(7.5);
    const u = userEvent.setup();
    await u.click(screen.getByLabelText("Charge VAT on till sales"));
    expect(rate).toBeEnabled();
    await u.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText(/Tills pick this up/);
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toMatchObject({ vat_enabled: true, vat_rate: "7.5" });
  });
});
