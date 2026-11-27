import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { QuotationsPage, SalesOrdersPage } from "./quotes";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const line = { line_no: 1, sku: "RICE-1", name: "Rice", quantity: "2.0000", unit_price: "100.0000", discount_percent: "0", line_subtotal: "200.0000" };
const mk = (id: number, status: string, shown = status) => ({ id, reference: `QUO/0000${id}`, status, shown_status: shown, valid_until: "2026-12-01", customer_name: "Ada Stores", customer_phone: "", total: "200.0000", tax_total: "0", decline_reason: "", order: null, lines: [line] });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: { key: string; body: any }[], perms: string[], quotes: unknown[], orders: unknown[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/sales/quotations/")) return new Response(page(quotes));
    if (url.startsWith("/api/v1/sales/orders/")) return new Response(page(orders));
    return new Response("{}", { status: 404 });
  }));
}
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

it("shows only the next step each quotation allows, and expired ones offer none", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["sales.quote.view", "sales.quote.manage", "sales.order.manage"], [mk(1, "draft"), mk(2, "sent"), mk(3, "accepted"), mk(4, "sent", "expired")]);
  wrap(<QuotationsPage />);
  await screen.findByText("QUO/00001");
  expect(screen.getByRole("button", { name: "Send QUO/00001" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Accept QUO/00002" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Convert QUO/00003" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Accept QUO/00004" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Decline QUO/00004" })).toBeNull();
  await userEvent.setup().click(screen.getByRole("button", { name: "Convert QUO/00003" }));
  expect(calls.some((c) => c.key === "POST /api/v1/sales/quotations/3/convert/")).toBe(true);
});

it("without manage rights there are no action buttons", async () => {
  stub([], ["sales.quote.view"], [mk(1, "draft")]);
  wrap(<QuotationsPage />);
  await screen.findByText("QUO/00001");
  expect(screen.queryByRole("button", { name: "New quotation" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Send QUO/00001" })).toBeNull();
});

it("a customer order is closed with a reason when cancelled, and only open orders offer actions", async () => {
  const calls: { key: string; body: any }[] = [];
  const o = (id: number, status: string) => ({ id, reference: `SO/0000${id}`, status, order_date: "2026-11-27", promised_date: null, customer_name: "Walk-in", customer_phone: "", total: "200.0000", closing_note: "", quotation_reference: null, lines: [line] });
  stub(calls, ["sales.order.view", "sales.order.manage"], [], [o(1, "open"), o(2, "fulfilled")]);
  vi.spyOn(window, "prompt").mockReturnValue("Customer changed mind");
  wrap(<SalesOrdersPage />);
  await screen.findByText("SO/00001");
  expect(screen.queryByRole("button", { name: "Fulfil SO/00002" })).toBeNull();
  await userEvent.setup().click(screen.getByRole("button", { name: "Cancel SO/00001" }));
  await screen.findByText("SO/00001");
  expect(calls.find((c) => c.key === "POST /api/v1/sales/orders/1/cancel/")?.body).toEqual({ reason: "Customer changed mind" });
});
