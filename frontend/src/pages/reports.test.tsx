import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import Dashboard from "./Dashboard";
import { SalesReportsPage, StockValuationPage } from "./reports";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
const t = (n: string, g: string, s = 1) => ({ sales: s, net_sales: n, tax: "0", total: n, cost: "0", returns: "0", gross_profit: g });

function stub(perms: string[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (url.startsWith("/api/v1/reports/sales-summary/")) return new Response(JSON.stringify({ rows: [{ date: "2026-11-15", sales: 1, sales_before_returns: "25", returns: "0", net_sales: "25.0000", tax: "1.5", cost: "14", gross_profit: "11.0000" }],
      totals: t("25.0000", "11.0000"), by_method: [{ method: "cash", amount: "21.5" }] }));
    if (url.startsWith("/api/v1/reports/top-products/")) return new Response(JSON.stringify({ rows: [{ variant: 1, sku: "I1", name: "Item one", quantity: "2.0000", net_sales: "20.0000", cost: "12", gross_profit: "8.0000" }], note: "Before returns." }));
    if (url.startsWith("/api/v1/reports/stock-valuation/")) return new Response(JSON.stringify({ rows: [{ branch: 3, branch_name: "Main", variant: 1, sku: "I1", name: "Item one", quantity: "10.0000", value: "60.0000", average_cost: "6.0000" }],
      branches: [{ branch: 3, branch_name: "Main", items: 1, value: "60.0000" }], total_value: "60.0000" }));
    if (url.startsWith("/api/v1/reports/dashboard/")) return new Response(JSON.stringify({ sales: { today: t("5", "2", 2), month_to_date: t("900", "300", 9), last_7_days: [{ date: "2026-11-14", net_sales: "10" }, { date: "2026-11-15", net_sales: "20" }] }, stock_value: "1234.0000", owed_to_us: "50.0000", owed_by_us: null }));
    return new Response(JSON.stringify({ count: 0, results: [] }));
  }));
}

it("shows the sales summary, payment methods and top products", async () => {
  stub(["reports.sales.view"]);
  wrap(<SalesReportsPage />);
  await screen.findByText("2026-11-15");
  expect(screen.getByText(/Paid by: Cash 21.5/)).toBeInTheDocument();
  expect(await screen.findByText("Item one")).toBeInTheDocument();
});

it("shows stock value in total and by branch", async () => {
  stub(["reports.stock.view"]);
  wrap(<StockValuationPage />);
  await screen.findByText("Stock on hand at cost");
  expect(screen.getAllByText("60.00").length).toBeGreaterThan(0);
  expect(screen.getByText(/Main · 1 items/)).toBeInTheDocument();
});

it("the dashboard shows only what the server sent: sales, stock, owed to us, not the missing supplier figure", async () => {
  stub(["reports.sales.view"]);
  wrap(<Dashboard />);
  await screen.findByText("Sales today (2)");
  expect(screen.getByText("Stock at cost")).toBeInTheDocument();
  expect(screen.getByText("Owed to us")).toBeInTheDocument();
  expect(screen.queryByText("We owe suppliers")).toBeNull();
  expect(screen.getByLabelText("Sales, last 7 days")).toBeInTheDocument();
});
