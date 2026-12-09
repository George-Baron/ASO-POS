import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import ScreenTabsHost from "../components/Layout";
import { AuthProvider } from "../lib/auth";
import { DEPARTMENTS, allowedScreens, departmentOf, screensOf } from "../lib/departments";
import { NAV } from "../lib/nav";
import Dashboard from "./Dashboard";
import DepartmentPage from "./Department";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });
function stub(perms: string[], board: unknown = {}) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (url.startsWith("/api/v1/reports/dashboard/")) return new Response(JSON.stringify(board));
    if (url.startsWith("/api/v1/approvals/")) return new Response(JSON.stringify({ count: 2, results: [] }));
    if (url === "/api/v1/notifications/unread-count/") return new Response(JSON.stringify({ unread: 0 }));
    return new Response("{}");
  }));
}
const at = (path: string, el: React.ReactNode) => render(<MemoryRouter initialEntries={[path]}><AuthProvider>{el}</AuthProvider></MemoryRouter>);

describe("the department list", () => {
  it("never repeats a screen or a path, and every screen is reachable through NAV", () => {
    const paths = DEPARTMENTS.flatMap((d) => screensOf(d).map((x) => x.to));
    expect(new Set(paths).size).toBe(paths.length);
    expect(new Set(DEPARTMENTS.map((d) => d.id)).size).toBe(DEPARTMENTS.length);
    for (const p of paths) expect(NAV.some((n) => n.to === p)).toBe(true);
  });
  it("finds a screen's department and respects permissions", () => {
    expect(departmentOf("/pay-runs")?.id).toBe("people");
    expect(departmentOf("/d/reports")?.id).toBe("reports");
    expect(departmentOf("/nowhere")).toBeUndefined();
    const sales = DEPARTMENTS.find((d) => d.id === "sales")!;
    expect(allowedScreens(sales, (p) => p === "sales.quote.view").map((x) => x.label)).toEqual(["Quotations"]);
  });
});

describe("a department page", () => {
  it("lists only the screens the user may open, with what each is for", async () => {
    stub(["purchasing.order.view", "purchasing.bill.view"]);
    at("/d/purchasing", <Routes><Route path="d/:id" element={<DepartmentPage />} /></Routes>);
    expect(await screen.findByRole("link", { name: /Purchase orders/ })).toHaveAttribute("href", "/purchase-orders");
    expect(screen.getByText("Order goods and get them approved.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Supplier bills/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Suppliers$/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Landed costs/ })).toBeNull();
  });
  it("says so when the role has nothing in the department", async () => {
    stub(["purchasing.order.view"]);
    at("/d/manufacturing", <Routes><Route path="d/:id" element={<DepartmentPage />} /></Routes>);
    expect(await screen.findByText("Not available")).toBeInTheDocument();
  });
  it("shows live figures only when the server sent them", async () => {
    stub(["sales.quote.view"], { sales: { today: { net_sales: "100.0000", gross_profit: "10", sales: 3 }, month_to_date: { net_sales: "900.0000", gross_profit: "90" }, last_7_days: [] } });
    at("/d/sales", <Routes><Route path="d/:id" element={<DepartmentPage />} /></Routes>);
    expect(await screen.findByText("Sales today (3)")).toBeInTheDocument();
    expect(screen.getByText("900.00")).toBeInTheDocument();
  });
  it("shows screen tabs inside the layout and marks the current screen", async () => {
    stub(["purchasing.order.view", "purchasing.bill.view"]);
    at("/purchase-orders", <Routes><Route element={<ScreenTabsHost />}><Route path="purchase-orders" element={<p>page</p>} /></Route></Routes>);
    const tabs = await screen.findByRole("navigation", { name: "Purchasing screens" });
    expect(tabs).toHaveTextContent("Purchase orders");
    expect(screen.getByRole("link", { name: "Purchase orders" })).toHaveClass("active");
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Dashboard / Purchasing / Purchase orders");
  });
});

describe("the dashboard", () => {
  it("offers the departments the user may enter and flags waiting approvals", async () => {
    stub(["core.approval.view", "sales.quote.view"]);
    at("/", <Dashboard />);
    expect(await screen.findByRole("link", { name: /approvals are waiting/ })).toHaveAttribute("href", "/approvals");
    expect(screen.getByRole("link", { name: /Sales/ })).toHaveAttribute("href", "/d/sales");
    expect(screen.queryByRole("link", { name: /Manufacturing/ })).toBeNull();
  });
});
