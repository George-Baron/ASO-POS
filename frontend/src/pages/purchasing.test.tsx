import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { Sidebar } from "../components/Layout";
import { GoodsReceiptsPage, PurchaseOrdersPage, SuppliersPage } from "./purchasing";

const me = (...perms: string[]) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })),
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});
const empty = { count: 0, results: [] };
const order = (o: object) => ({ id: 5, company: 1, branch: 2, reference: "PO-1", status: "approved", receipt_state: "not_received", supplier: 3, supplier_name: "Acme", order_date: "2026-11-01", total_value: "100.0000",
  lines: [{ line_no: 1, variant: 9, sku: "RICE", product_name: "Rice", track_batches: true, track_expiry: true, quantity: "10.0000", unit_cost: "10.0000", received_quantity: "4.0000" }], ...o });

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
const wrap = (ui: React.ReactNode, at = "/") => render(<MemoryRouter initialEntries={[at]}><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });
beforeEach(() => { document.cookie = "csrftoken=t"; });

describe("purchasing screens", () => {
  it("empty states invent nothing", async () => {
    mock({ "/api/v1/auth/me/": me("purchasing.order.view", "purchasing.receipt.view", "purchasing.supplier.view"),
      "/api/v1/purchasing/orders/": empty, "/api/v1/purchasing/receipts/": empty, "/api/v1/purchasing/suppliers/": empty });
    const a = wrap(<PurchaseOrdersPage />);
    expect(await screen.findByText(/No purchase orders yet/)).toBeInTheDocument();
    a.unmount();
    const b = wrap(<GoodsReceiptsPage />);
    expect(await screen.findByText(/No goods received yet/)).toBeInTheDocument();
    b.unmount();
    wrap(<SuppliersPage />);
    expect(await screen.findByText(/No suppliers yet/)).toBeInTheDocument();
  });

  it("sidebar shows a Purchasing group only for permitted entries", async () => {
    mock({ "/api/v1/auth/me/": me("purchasing.order.view") });
    wrap(<Sidebar />);
    expect(await screen.findByText("Purchase orders")).toBeInTheDocument();
    expect(screen.getByText("Purchasing")).toBeInTheDocument();
    expect(screen.queryByText("Suppliers")).toBeNull();
  });

  it("order actions follow status and permissions", async () => {
    mock({ "/api/v1/auth/me/": me("purchasing.order.view", "purchasing.order.create", "purchasing.receipt.create"),
      "/api/v1/purchasing/orders/": { count: 3, results: [order({ id: 1, reference: "D", status: "draft", receipt_state: "not_received" }),
        order({ id: 2, reference: "P", status: "pending_approval" }), order({ id: 3, reference: "A", receipt_state: "partly_received" })] } });
    wrap(<PurchaseOrdersPage />);
    expect(await screen.findByText("Submit for approval")).toBeInTheDocument();
    expect(screen.getByText("Waiting for approval")).toBeInTheDocument();
    expect(screen.getByText("Receive goods")).toBeInTheDocument();
    expect(screen.getByText("Close order")).toBeInTheDocument();
    expect(screen.getAllByText("Cancel")).toHaveLength(1); // partly received order cannot be cancelled
  });

  it("submit posts to the order", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("purchasing.order.view", "purchasing.order.create"),
      "/api/v1/purchasing/orders/": { count: 1, results: [order({ status: "draft" })] }, "POST /api/v1/purchasing/orders/5/submit/": {} });
    wrap(<PurchaseOrdersPage />);
    await userEvent.click(await screen.findByText("Submit for approval"));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/purchasing/orders/5/submit/")).toBe(true));
  });

  it("receiving prefills what is still due, asks batch and expiry, and retries with the same key", async () => {
    let n = 0;
    const calls = mock({ "/api/v1/auth/me/": me("purchasing.receipt.view", "purchasing.receipt.create"),
      "/api/v1/purchasing/receipts/": empty, "/api/v1/purchasing/orders/?status=approved": { count: 1, results: [order({})] },
      "/api/v1/branches/": { count: 1, results: [{ id: 2, company: 1, name: "Main" }] },
      "/api/v1/purchasing/suppliers/": { count: 1, results: [{ id: 3, company: 1, code: "S", name: "Acme", is_active: true }] },
      "/api/v1/locations/": { count: 1, results: [{ id: 7, code: "BIN-1", branch: 2 }] } });
    const orig = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET") === "POST" && url === "/api/v1/purchasing/receipts/") {
        calls.push({ key: "POST receipts", body: init?.body as string }); n += 1;
        return n === 1 ? new Response(JSON.stringify({ detail: "down" }), { status: 500 }) : new Response("{}", { status: 201 });
      }
      return orig(url, init);
    }));
    wrap(<GoodsReceiptsPage />, "/goods-receipts?order=5");
    const recv = await screen.findByLabelText("Received 1");
    await waitFor(() => expect(recv).toHaveValue(6)); // 10 ordered - 4 received
    await userEvent.selectOptions(screen.getByLabelText("Put into location *"), "7");
    await userEvent.type(screen.getByLabelText("Batch 1"), "B1");
    await userEvent.type(screen.getByLabelText("Expiry 1"), "2027-01-31");
    await userEvent.click(screen.getByText("Receive into stock"));
    await screen.findByRole("alert");
    await userEvent.click(screen.getByText("Receive into stock"));
    await waitFor(() => expect(calls.filter((c) => c.key === "POST receipts")).toHaveLength(2));
    const [a, b] = calls.filter((c) => c.key === "POST receipts").map((c) => JSON.parse(c.body!));
    expect(a.client_key).toBe(b.client_key);
    expect(a.purchase_order).toBe(5);
    expect(a.lines[0]).toMatchObject({ variant: 9, quantity: "6", unit_cost: "10", batch_number: "B1", expiry_on: "2027-01-31" });
  });
});
