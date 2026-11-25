import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import RefusedSalesPage from "./RefusedSales";

const me = (...perms: string[]) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })),
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});
const row = (o: object = {}) => ({ id: 4, terminal_code: "T01", client_txn_id: "abc", cashier_name: "Ada", cashier_id_sent: 7, sold_at: "2026-11-15T10:00:00Z", paid_total: "3.0000",
  payload: { lines: [{ variant: "9", quantity: "1", unit_price: "10", discount_percent: "5" }], payments: [{ method: "cash", amount: "3.0000" }] },
  code: "payment_mismatch", detail: "Payments (3) must equal the sale total (10).", attempts: 2, last_rejected_at: "2026-11-15T11:00:00Z", status: "open", resolution_note: "", ...o });

function mock(routes: Record<string, unknown>) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push(key);
    const hit = routes[key] ?? routes[url];
    return hit === undefined ? new Response("{}", { status: 404 }) : new Response(JSON.stringify(hit), { status: 200 });
  }));
  return calls;
}
const wrap = () => render(<MemoryRouter><AuthProvider><RefusedSalesPage /></AuthProvider></MemoryRouter>);
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });

describe("refused till sales", () => {
  it("empty state says nothing needs a decision", async () => {
    mock({ "/api/v1/auth/me/": me("sales.rejected.view"), "/api/v1/sales/rejected/?status=open": { count: 0, results: [] } });
    wrap();
    expect(await screen.findByText("Nothing needs a decision.")).toBeInTheDocument();
  });

  it("shows why, the amount, the tries and the details; a viewer cannot dismiss", async () => {
    mock({ "/api/v1/auth/me/": me("sales.rejected.view"), "/api/v1/sales/rejected/?status=open": { count: 1, results: [row()] } });
    wrap();
    expect(await screen.findByText(/must equal the sale total/)).toBeInTheDocument();
    expect(screen.queryByText("Dismiss")).toBeNull();
    await userEvent.click(screen.getByText("Details"));
    expect(screen.getByText(/5% off/)).toBeInTheDocument();
    expect(screen.getByText(/Transaction abc/)).toBeInTheDocument();
  });

  it("dismissing needs a reason and posts it", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("sales.rejected.view", "sales.rejected.resolve"), "/api/v1/sales/rejected/?status=open": { count: 1, results: [row()] },
      "POST /api/v1/sales/rejected/4/dismiss/": {} });
    const ask = vi.spyOn(window, "prompt").mockReturnValueOnce("  ").mockReturnValueOnce("Goods back on shelf");
    wrap();
    await userEvent.click(await screen.findByText("Dismiss"));
    expect(calls.some((c) => c.includes("/dismiss/"))).toBe(false); // blank reason: nothing sent
    await userEvent.click(screen.getByText("Dismiss"));
    await waitFor(() => expect(calls).toContain("POST /api/v1/sales/rejected/4/dismiss/"));
    expect(ask).toHaveBeenCalledTimes(2);
  });

  it("All shows closed ones without a Dismiss button", async () => {
    mock({ "/api/v1/auth/me/": me("sales.rejected.view", "sales.rejected.resolve"), "/api/v1/sales/rejected/?status=open": { count: 0, results: [] },
      "/api/v1/sales/rejected/": { count: 1, results: [row({ status: "resolved", resolution_note: "Recorded later as receipt T01/000009." })] } });
    wrap();
    await userEvent.click(await screen.findByText("All"));
    expect(await screen.findByText("Resolved")).toBeInTheDocument();
    expect(screen.queryByText("Dismiss")).toBeNull();
  });
});
