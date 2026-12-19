import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { OnlineShopPage, WebOrdersPage } from "./onlineOrders";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const o = (id: number, status: string, receipt = "", extra = {}) => ({ id, reference: `WEB/0000${id}`, status, customer_name: "Ada", customer_phone: "080", customer_email: "a@b.co", delivery_address: "x", total: "215.0000", paid_at: null, receipt_no: receipt, posting_error: "", payment_issue: "", closing_note: "", lines: [], ...extra });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

it("offers only the next step each online order allows", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${(init?.method ?? "GET")} ${url}`);
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("sales.web.view", "sales.web.manage")));
    if (init?.method === "POST") return new Response("{}");
    return new Response(JSON.stringify({ count: 4, results: [o(1, "pending_payment"), o(2, "paid", "", { posting_error: "Out of stock" }), o(3, "paid", "RCP/1"), o(4, "dispatched", "RCP/2")] }));
  }));
  wrap(<WebOrdersPage />);
  await screen.findByText("WEB/00001");
  expect(screen.getByRole("button", { name: "Cancel WEB/00001" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Dispatch WEB/00001" })).toBeNull();
  expect(screen.getByRole("button", { name: "Retry posting WEB/00002" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Dispatch WEB/00002" })).toBeNull(); // not posted: cannot ship
  expect(screen.getByText(/Out of stock/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Dispatch WEB/00003" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Delivered WEB/00004" })).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("button", { name: "Dispatch WEB/00003" }));
  expect(calls).toContain("POST /api/v1/sales/web-orders/3/dispatch/");
});

it("a viewer without manage rights sees no action buttons", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url === "/api/v1/auth/me/" ? new Response(JSON.stringify(me("sales.web.view"))) : new Response(JSON.stringify({ count: 1, results: [o(3, "paid", "RCP/1")] }))));
  wrap(<WebOrdersPage />);
  await screen.findByText("WEB/00003");
  expect(screen.queryByRole("button", { name: "Dispatch WEB/00003" })).toBeNull();
});

it("saves the shop settings and warns when Paystack keys are missing", async () => {
  const bodies: any[] = [];
  const settings = { enabled: false, terminal: null, service_user: null, paystack_configured: false, shop_path: "/shop/A", terminals: [{ id: 5, code: "WEB", name: "Web" }], users: [{ id: 9, name: "Svc", email: "s@x.co" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("sales.setup.manage")));
    if (init?.method === "PUT") { bodies.push(JSON.parse(String(init.body))); return new Response(JSON.stringify({ ...settings, enabled: true, terminal: 5, service_user: 9 })); }
    return new Response(JSON.stringify(settings));
  }));
  const u = userEvent.setup();
  wrap(<OnlineShopPage />);
  expect(await screen.findByText(/Paystack keys are not set/)).toBeInTheDocument();
  await u.click(screen.getByLabelText(/Shop is open/)); await u.selectOptions(screen.getByLabelText("Sell from terminal"), "5"); await u.selectOptions(screen.getByLabelText("Post sales as"), "9");
  await u.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(bodies[0]).toEqual({ company: 1, enabled: true, terminal: 5, service_user: 9, delivery_income: null });
});
