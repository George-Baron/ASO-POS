import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import ReturnsPage from "./Returns";

const me = (...perms: string[]) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })),
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});
const ret = (o: object) => ({ id: 1, reference: "RET-1", receipt_no: "T01/000001", status: "draft", reason: "Faulty", refund_method: "cash", total_value: "10.7500", created_at: "x",
  lines: [{ id: 1, line_no: 1, sku: "RICE", product_name: "Rice", quantity: "1.0000" }], ...o });
const sale = { id: 9, receipt_no: "T01/000001", sold_at: "2026-11-15T10:00:00Z", total: "26.5000", payments: [{ method: "cash", amount: "21.5000" }, { method: "card", amount: "5.0000" }],
  lines: [{ id: 31, line_no: 1, sku: "RICE", quantity: "2.0000", unit_price: "10.0000", returnable: "2.0000" }, { id: 32, line_no: 2, sku: "OIL", quantity: "1.0000", unit_price: "5.0000", returnable: "0.0000" }] };

function mock(routes: Record<string, unknown>) {
  const calls: { key: string; body?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`;
    calls.push({ key, body: init?.body as string | undefined });
    const hit = routes[key] ?? routes[url];
    if (hit === undefined) return new Response(JSON.stringify({ detail: "unmocked " + key }), { status: 404 });
    return new Response(JSON.stringify(hit), { status: 200 });
  }));
  return calls;
}
const wrap = () => render(<MemoryRouter><AuthProvider><ReturnsPage /></AuthProvider></MemoryRouter>);
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });

describe("returns screen", () => {
  it("empty state", async () => {
    mock({ "/api/v1/auth/me/": me("sales.refund.view"), "/api/v1/sales/returns/": { count: 0, results: [] } });
    wrap();
    expect(await screen.findByText(/No returns yet/)).toBeInTheDocument();
    expect(screen.queryByText("New return")).toBeNull();
  });

  it("actions follow status and permissions", async () => {
    mock({ "/api/v1/auth/me/": me("sales.refund.view", "sales.refund.create"), "/api/v1/sales/returns/": { count: 3, results: [
      ret({ id: 1, status: "draft" }), ret({ id: 2, reference: "R2", status: "pending_approval" }), ret({ id: 3, reference: "R3", status: "approved" })] } });
    wrap();
    expect(await screen.findByText("Submit for approval")).toBeInTheDocument();
    expect(screen.getByText("Waiting for approval")).toBeInTheDocument();
    expect(screen.queryByText("Pay out refund")).toBeNull(); // needs sales.refund.complete
    expect(screen.getAllByText("Cancel")).toHaveLength(2);
  });

  it("pay out asks first, then completes", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("sales.refund.view", "sales.refund.complete"),
      "/api/v1/sales/returns/": { count: 1, results: [ret({ status: "approved" })] }, "POST /api/v1/sales/returns/1/complete/": {} });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    wrap();
    const btn = await screen.findByText("Pay out refund");
    await userEvent.click(btn);
    expect(calls.some((c) => c.key.includes("/complete/"))).toBe(false);
    await userEvent.click(btn);
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/sales/returns/1/complete/")).toBe(true));
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it("finds the receipt, limits quantities, and retries with the same key", async () => {
    let n = 0;
    const calls = mock({ "/api/v1/auth/me/": me("sales.refund.view", "sales.refund.create"), "/api/v1/sales/returns/": { count: 0, results: [] },
      "/api/v1/sales/sales/?receipt=T01%2F000001": { count: 1, results: [sale] } });
    const orig = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET") === "POST" && url === "/api/v1/sales/returns/") {
        calls.push({ key: "POST returns", body: init?.body as string }); n += 1;
        return n === 1 ? new Response(JSON.stringify({ detail: "down" }), { status: 500 }) : new Response("{}", { status: 201 });
      }
      return orig(url, init);
    }));
    wrap();
    await userEvent.click(await screen.findByText("New return"));
    await userEvent.type(screen.getByLabelText("Receipt number"), "T01/000001");
    await userEvent.click(screen.getByText("Find sale"));
    expect(await screen.findByLabelText("Return RICE")).toBeEnabled();
    expect(screen.getByLabelText("Return OIL")).toBeDisabled(); // nothing left to return
    await userEvent.type(screen.getByLabelText("Return RICE"), "1");
    await userEvent.type(screen.getByLabelText("Reason *"), "Faulty");
    await userEvent.click(screen.getByText("Save return"));
    await screen.findByRole("alert");
    await userEvent.click(screen.getByText("Save return"));
    await waitFor(() => expect(calls.filter((c) => c.key === "POST returns")).toHaveLength(2));
    const [a, b] = calls.filter((c) => c.key === "POST returns").map((c) => JSON.parse(c.body!));
    expect(a.client_key).toBe(b.client_key);
    expect(a).toMatchObject({ sale: 9, refund_method: "cash", reason: "Faulty", lines: [{ sale_line: 31, quantity: "1" }] });
  });

  it("an unknown receipt says so", async () => {
    mock({ "/api/v1/auth/me/": me("sales.refund.view", "sales.refund.create"), "/api/v1/sales/returns/": { count: 0, results: [] },
      "/api/v1/sales/sales/?receipt=X1": { count: 0, results: [] } });
    wrap();
    await userEvent.click(await screen.findByText("New return"));
    await userEvent.type(screen.getByLabelText("Receipt number"), "X1");
    await userEvent.click(screen.getByText("Find sale"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/No sale with receipt number “X1”/);
  });
});
