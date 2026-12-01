import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { LowStockPage, PayrollCostPage, ProductionReportPage, PurchasesReportPage } from "./reports-more";

const me = { id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: [], companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
function stub(path: string, body: unknown) {
  const f = vi.fn(async (url: string) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me));
    if (url.startsWith(`/api/v1/reports/${path}/`)) return new Response(JSON.stringify(body));
    return new Response("{}");
  });
  vi.stubGlobal("fetch", f);
  return f;
}

it("lists low-stock items with how short they are", async () => {
  stub("low-stock", { rows: [{ branch_name: "Main", sku: "I1", name: "Item one", on_hand: "2.0000", minimum: "10.0000", shortfall: "8.0000", reorder_quantity: "20.0000" }], checked: 3 });
  wrap(<LowStockPage />);
  await screen.findByText("Item one");
  expect(screen.getByText("8")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /download csv/i }).getAttribute("href")).toContain("/reports/low-stock/?company=1&export=csv");
});

it("shows purchases by supplier with a total row", async () => {
  stub("purchases", { rows: [{ code: "S1", name: "Alpha", bills: 2, total: "150.0000", price_variance: "4.0000" }], totals: { bills: 2, total: "150.0000", price_variance: "4.0000" } });
  wrap(<PurchasesReportPage />);
  await screen.findByText("Alpha");
  expect(screen.getAllByText("Total")).toHaveLength(2); // the column heading and the total row
  expect(screen.getAllByText("150.00").length).toBe(2);
});

it("shows what production finished and how many orders are still open", async () => {
  stub("production", { rows: [{ sku: "F1", name: "Loaf", orders: 2, good: "15.0000", rejected: "1.0000", materials_cost: "120.0000", conversion_cost: "30.0000", total_cost: "150.0000", average_unit_cost: "10.0000" }],
    open_orders: 1, totals: { orders: 2, total_cost: "150.0000" } });
  wrap(<ProductionReportPage />);
  await screen.findByText("Loaf");
  expect(screen.getByText("Orders still open (not finished):")).toBeInTheDocument();
  expect(screen.getByText("15")).toBeInTheDocument();
});

it("says so when no pay runs were posted", async () => {
  stub("payroll-cost", { rows: [], totals: {} });
  wrap(<PayrollCostPage />);
  await screen.findByText("No pay runs were posted in this period.");
});
