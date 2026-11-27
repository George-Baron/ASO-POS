import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { CustomerInvoicesPage } from "./invoices";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const inv = (id: number, status: string, outstanding = "200.0000") => ({ id, company: 1, reference: `INV/0000${id}`, order_reference: "SO/00001", customer_name: "Ada Stores", invoice_date: "2026-11-01", due_date: "2026-11-11", total: "200.0000", paid: "0", outstanding, status, reversed: status === "reversed" });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: { key: string; body: any }[], perms: string[], rows: unknown[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (url.startsWith("/api/v1/sales/receivable-account/")) return new Response(JSON.stringify({ till_accounts_set: true, account: init?.method === "PUT" ? { id: 3, code: "1150", name: "Receivables" } : null, options: [{ id: 3, code: "1150", name: "Receivables" }] }));
    if (init?.method === "POST") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/sales/invoices/aging/")) return new Response(JSON.stringify({ total: "200.0000", buckets: { current: "0", "1_30": "200.0000" } }));
    if (url.startsWith("/api/v1/sales/invoices/")) return new Response(page(rows));
    if (url.startsWith("/api/v1/sales/orders/")) return new Response(page([{ id: 7, company: 1, reference: "SO/00007", status: "open", customer_name: "Ada Stores", total: "200.0000" }, { id: 8, company: 1, reference: "SO/00008", status: "cancelled", customer_name: "X", total: "5" }]));
    if (url.startsWith("/api/v1/sales/receivable-account/")) return new Response(JSON.stringify({ till_accounts_set: true, account: null, options: [{ id: 3, code: "1150", name: "Receivables" }] }));
    if (url.startsWith("/api/v1/accounting/accounts/")) return new Response(page([{ id: 40, code: "1100", name: "Cash", type: "asset", is_postable: true, is_active: true }]));
    return new Response("{}", { status: 404 });
  }));
}
const wrap = () => render(<MemoryRouter><AuthProvider><CustomerInvoicesPage /></AuthProvider></MemoryRouter>);

it("invoices an order that is not cancelled, with the chosen terms and one key", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["sales.invoice.view", "sales.invoice.create"], [inv(1, "unpaid")]);
  wrap();
  await screen.findByText("INV/00001");
  expect(await screen.findByText(/What customers owe/)).toBeInTheDocument();
  const u = userEvent.setup();
  await u.click(screen.getByRole("button", { name: "New invoice" }));
  const sel = await screen.findByLabelText("Order *");
  expect(screen.queryByRole("option", { name: /SO\/00008/ })).toBeNull();
  await u.selectOptions(sel, "7");
  await u.clear(screen.getByLabelText("Days to pay (0 = due now) *")); await u.type(screen.getByLabelText("Days to pay (0 = due now) *"), "30");
  await u.click(screen.getByRole("button", { name: "Raise invoice" }));
  await screen.findByText("INV/00001");
  const sent = calls.find((c) => c.key === "POST /api/v1/sales/invoices/")?.body;
  expect(sent).toMatchObject({ order: 7, terms_days: 30 });
  expect(typeof sent.client_key).toBe("string");
});

it("receives part payment into a chosen account; only owing, live invoices offer actions", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["sales.invoice.view", "sales.receipt.create"], [inv(1, "unpaid"), inv(2, "paid", "0.0000"), inv(3, "reversed", "0.0000")]);
  wrap();
  await screen.findByText("INV/00001");
  expect(screen.queryByRole("button", { name: "Receive INV/00002" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Receive INV/00003" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Reverse INV/00001" })).toBeNull();
  const u = userEvent.setup();
  await u.click(screen.getByRole("button", { name: "Receive INV/00001" }));
  await u.selectOptions(await screen.findByLabelText("Paid into (cash or bank account) *"), "40");
  await u.clear(screen.getByLabelText("Amount *")); await u.type(screen.getByLabelText("Amount *"), "80");
  await u.click(screen.getByRole("button", { name: "Record receipt" }));
  await screen.findByText("INV/00001");
  expect(calls.find((c) => c.key === "POST /api/v1/sales/customer-receipts/")?.body).toMatchObject({ invoice: 1, deposited_to: 40, amount: "80" });
});

it("the receivable account can be chosen by someone who may set up sales", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["sales.invoice.view", "sales.setup.manage"], []);
  wrap();
  const u = userEvent.setup();
  await u.selectOptions(await screen.findByLabelText("Receivable account"), "3");
  await u.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(calls.find((c) => c.key === "PUT /api/v1/sales/receivable-account/")?.body).toEqual({ company: 1, account: 3 });
});
