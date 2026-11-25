import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { Sidebar } from "../components/Layout";
import AdjustmentsPage from "./Adjustments";
import { ProductsPage, StockOnHandPage, StockMovesPage } from "./inventory";
import { PriceHistoryPage, PriceLevelsPage, PriceListsPage } from "./pricing";

const me = (...perms: string[]) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })),
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});
const empty = { count: 0, results: [] };

function mock(routes: Record<string, unknown>) {
  const calls: { key: string; body?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`;
    calls.push({ key, body: init?.body as string | undefined });
    const hit = (routes[key] ?? routes[url]) as { status?: number; body?: unknown } | undefined;
    if (!hit) return new Response(JSON.stringify({ detail: "unmocked " + key }), { status: 404 });
    return new Response(JSON.stringify("body" in hit ? hit.body : hit), { status: hit.status ?? 200 });
  }));
  return calls;
}
const wrap = (ui: React.ReactNode) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
beforeEach(() => { document.cookie = "csrftoken=t"; });

describe("empty states: no seed data, no invented figures", () => {
  it("stock on hand and movements say there is nothing yet", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.stock.view"), "/api/v1/stock/on-hand/": empty, "/api/v1/stock/moves/": empty });
    const a = wrap(<StockOnHandPage />);
    expect(await screen.findByText(/No stock yet/)).toBeInTheDocument();
    a.unmount();
    wrap(<StockMovesPage />);
    expect(await screen.findByText(/No stock movements yet/)).toBeInTheDocument();
  });

  it("stock quantities are shown exactly, without trailing zeros", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.stock.view"),
      "/api/v1/stock/on-hand/": { count: 1, results: [{ id: 1, sku: "A1", product_name: "Rice", location_code: "BIN-1", batch_number: null, quantity: "12.5000", updated_at: "" }] } });
    wrap(<StockOnHandPage />);
    expect(await screen.findByText("12.5")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument(); // no batch
  });

  it("empty adjustments, price lists and history show no numbers", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.adjustment.view", "inventory.pricing.view"), "/api/v1/inventory/adjustments/": empty,
      "/api/v1/pricing/lists/": empty, "/api/v1/pricing/history/": empty });
    const a = wrap(<AdjustmentsPage />);
    expect(await screen.findByText(/No adjustments yet/)).toBeInTheDocument();
    a.unmount();
    const b = wrap(<PriceListsPage />);
    expect(await screen.findByText(/No price lists yet/)).toBeInTheDocument();
    b.unmount();
    wrap(<PriceHistoryPage />);
    expect(await screen.findByText(/No price changes yet/)).toBeInTheDocument();
  });

  it("viewers get no create controls", async () => {
    mock({ "/api/v1/auth/me/": me("catalog.product.view", "inventory.adjustment.view", "inventory.pricing.view"),
      "/api/v1/products/": empty, "/api/v1/units/": empty, "/api/v1/categories/": empty, "/api/v1/brands/": empty,
      "/api/v1/inventory/adjustments/": empty, "/api/v1/pricing/lists/": empty });
    const a = wrap(<ProductsPage />);
    await screen.findByText(/No products yet/);
    expect(screen.queryByRole("button", { name: "New product" })).not.toBeInTheDocument();
    a.unmount();
    const b = wrap(<AdjustmentsPage />);
    await screen.findByText(/No adjustments yet/);
    expect(screen.queryByRole("button", { name: "New adjustment" })).not.toBeInTheDocument();
    b.unmount();
    wrap(<PriceListsPage />);
    await screen.findByText(/No price lists yet/);
    expect(screen.queryByRole("button", { name: "New price list" })).not.toBeInTheDocument();
  });
});

describe("adjustments", () => {
  const adj = (id: number, status: string) => ({ id, reference: `ADJ-${id}`, status, reason_code: "damage", memo: "", estimated_value: "1500", lines: [{ line_no: 1 }] });

  it("offers only the actions valid for each status and permission", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.adjustment.view", "inventory.adjustment.create", "inventory.adjustment.post"),
      "/api/v1/inventory/adjustments/": { count: 4, results: [adj(1, "draft"), adj(2, "pending_approval"), adj(3, "approved"), adj(4, "completed")] } });
    wrap(<AdjustmentsPage />);
    const row = async (ref: string) => within((await screen.findByText(ref)).closest("tr")!);
    expect((await row("ADJ-1")).getByRole("button", { name: "Submit for approval" })).toBeInTheDocument();
    expect((await row("ADJ-2")).getByText("Waiting for approval")).toBeInTheDocument();
    expect((await row("ADJ-2")).queryByRole("button")).not.toBeInTheDocument();
    expect((await row("ADJ-3")).getByRole("button", { name: "Post to stock" })).toBeInTheDocument();
    expect((await row("ADJ-4")).queryByRole("button")).not.toBeInTheDocument();
    expect((await row("ADJ-1")).getByText("1,500.00")).toBeInTheDocument();
  });

  it("a user who cannot post never sees Post to stock", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.adjustment.view", "inventory.adjustment.create"),
      "/api/v1/inventory/adjustments/": { count: 1, results: [adj(3, "approved")] } });
    wrap(<AdjustmentsPage />);
    await screen.findByText("ADJ-3");
    expect(screen.queryByRole("button", { name: "Post to stock" })).not.toBeInTheDocument();
  });

  it("submit surfaces a server refusal (no approval policy) instead of swallowing it", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.adjustment.view", "inventory.adjustment.create"),
      "/api/v1/inventory/adjustments/": { count: 1, results: [adj(1, "draft")] },
      "POST /api/v1/inventory/adjustments/1/submit/": { status: 409, body: { detail: "No approval policy is configured.", code: "no_approval_policy" } } });
    wrap(<AdjustmentsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Submit for approval" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No approval policy is configured.");
  });

  it("creates a draft with the right body, locations limited to the chosen branch", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("inventory.adjustment.view", "inventory.adjustment.create"),
      "/api/v1/inventory/adjustments/": empty,
      "/api/v1/branches/": { count: 1, results: [{ id: 5, company: 1, name: "Ikeja" }] },
      "/api/v1/locations/": { count: 2, results: [{ id: 11, code: "IKJ-A", branch: 5 }, { id: 12, code: "OTHER", branch: 6 }] },
      "/api/v1/products/?q=ri": { count: 1, results: [{ id: 1, name: "Rice", variants: [{ id: 21, sku: "RICE-1", name: "Rice" }] }] },
      "POST /api/v1/inventory/adjustments/": { status: 201, body: { id: 9 } } });
    wrap(<AdjustmentsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "New adjustment" }));
    const form = screen.getByRole("form", { name: "New adjustment" });
    await within(form).findByRole("option", { name: "Ikeja" });
    await userEvent.selectOptions(within(form).getByLabelText(/Branch/), "5");
    expect(within(form).queryByRole("option", { name: "OTHER" })).not.toBeInTheDocument();
    await userEvent.selectOptions(within(form).getByLabelText("Location 1"), "11");
    await userEvent.type(within(form).getByLabelText(/Product 1/), "ri");
    await userEvent.click(await within(form).findByRole("option", { name: /RICE-1/ }, { timeout: 2000 }));
    await userEvent.type(within(form).getByLabelText("Quantity change 1"), "-3");
    await userEvent.click(within(form).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/inventory/adjustments/")).toBe(true));
    const body = JSON.parse(calls.find((c) => c.key === "POST /api/v1/inventory/adjustments/")!.body!);
    expect(body).toEqual({ company: 1, branch: 5, reason_code: "count_correction", memo: "",
      lines: [{ variant: 21, location: 11, quantity_delta: "-3", unit_cost: null }] });
  });

  it("blocks a line with no quantity before calling the server", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("inventory.adjustment.view", "inventory.adjustment.create"), "/api/v1/inventory/adjustments/": empty,
      "/api/v1/branches/": { count: 1, results: [{ id: 5, company: 1, name: "Ikeja" }] }, "/api/v1/locations/": empty });
    wrap(<AdjustmentsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "New adjustment" }));
    const form = screen.getByRole("form", { name: "New adjustment" });
    await within(form).findByRole("option", { name: "Ikeja" });
    await userEvent.selectOptions(within(form).getByLabelText(/Branch/), "5");
    await userEvent.click(within(form).getByRole("button", { name: "Save draft" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(/non-zero quantity/);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });
});

describe("price lists", () => {
  const pl = (id: number, status: string, is_active = false) => ({ id, name: `List ${id}`, level_code: "RET", status, is_active, start_date: "2026-01-01", end_date: null, priority: 0, items: [] });

  it("shows publish only to publishers, and revise/withdraw only on live lists", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.pricing.view", "inventory.pricing.manage", "inventory.pricing.publish"),
      "/api/v1/pricing/lists/": { count: 4, results: [pl(1, "draft"), pl(2, "approved"), pl(3, "completed", true), pl(4, "completed", false)] } });
    wrap(<PriceListsPage />);
    const row = async (n: string) => within((await screen.findByText(n)).closest("tr")!);
    expect((await row("List 1")).getByRole("button", { name: "Submit for approval" })).toBeInTheDocument();
    expect((await row("List 2")).getByRole("button", { name: "Publish" })).toBeInTheDocument();
    expect((await row("List 3")).getByRole("button", { name: "Revise" })).toBeInTheDocument();
    expect((await row("List 3")).getByRole("button", { name: "Withdraw" })).toBeInTheDocument();
    expect((await row("List 3")).getByText("Live")).toBeInTheDocument();
    expect((await row("List 4")).queryByRole("button", { name: "Revise" })).not.toBeInTheDocument();
    expect((await row("List 4")).getByText("Replaced")).toBeInTheDocument();
  });

  it("a manager who cannot publish does not see Publish", async () => {
    mock({ "/api/v1/auth/me/": me("inventory.pricing.view", "inventory.pricing.manage"), "/api/v1/pricing/lists/": { count: 1, results: [pl(2, "approved")] } });
    wrap(<PriceListsPage />);
    await screen.findByText("List 2");
    expect(screen.queryByRole("button", { name: "Publish" })).not.toBeInTheDocument();
  });

  it("price levels: standard levels button posts for the company; no edit column", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("inventory.pricing.view", "inventory.pricing.manage"),
      "GET /api/v1/pricing/levels/": { count: 1, results: [{ id: 1, company: 1, code: "RET", name: "Retail", is_active: true }] },
      "POST /api/v1/pricing/levels/standard/?company=1": { status: 201, body: [] },
      "/api/v1/pricing/settings/?company=1": { company: 1, costing_method: "fifo", rounding_step: "1.0000" } });
    wrap(<PriceLevelsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Add standard levels" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/pricing/levels/standard/?company=1")).toBe(true));
    expect(screen.queryByRole("button", { name: /Edit/ })).not.toBeInTheDocument();
  });
});

describe("sidebar grouping", () => {
  it("shows a group only when the user holds a permission inside it", async () => {
    mock({ "/api/v1/auth/me/": me("catalog.product.view", "inventory.pricing.view") });
    wrap(<Sidebar />);
    expect(await screen.findByText("Products")).toBeInTheDocument();
    expect(screen.getByText("Catalogue")).toBeInTheDocument();
    expect(screen.getByText("Pricing")).toBeInTheDocument();
    expect(screen.queryByText("Inventory")).not.toBeInTheDocument();
    expect(screen.queryByText("Adjustments")).not.toBeInTheDocument();
  });
});
