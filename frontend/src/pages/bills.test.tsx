import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { SupplierBillsPage } from "./bills";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const receipt = { id: 5, company: 1, branch: 3, reference: "GRN/00001", supplier: 9, reversed: false, lines: [
  { id: 11, line_no: 1, sku: "RICE-1", quantity: "10.0000", unit_cost: "100.0000", billed: "4.0000" }, { id: 12, line_no: 2, sku: "OIL-1", quantity: "2.0000", unit_cost: "50.0000", billed: "2.0000" }] };
const bill = { id: 2, company: 1, reference: "BILL/00001", supplier_name: "Lagos Wholesale", supplier_invoice_no: "INV-7", invoice_date: "2026-11-16", due_date: "2026-12-16", total: "1000.0000", variance_total: "0", paid: "0", outstanding: "1000.0000", status: "unpaid", reversed: false };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: { key: string; body: any }[], perms: string[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (key === "POST /api/v1/purchasing/bills/" || key === "POST /api/v1/purchasing/payments/") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/purchasing/bills/aging/")) return new Response(JSON.stringify({ total: "1000.0000", buckets: { current: "1000.0000", "1_30": "0" } }));
    if (url.startsWith("/api/v1/purchasing/bills/")) return new Response(page([bill]));
    if (url.startsWith("/api/v1/purchasing/suppliers/")) return new Response(page([{ id: 9, company: 1, code: "SUP1", name: "Lagos Wholesale", is_active: true }]));
    if (url.startsWith("/api/v1/purchasing/receipts/")) return new Response(page([receipt]));
    if (url.startsWith("/api/v1/accounting/accounts/")) return new Response(page([{ id: 40, code: "1150", name: "Bank", type: "asset", is_postable: true, is_active: true }]));
    return new Response("{}", { status: 404 });
  }));
}
const wrap = () => render(<MemoryRouter><AuthProvider><SupplierBillsPage /></AuthProvider></MemoryRouter>);

it("lists bills with what we owe, and a bill is entered against only the quantity left on a receipt", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["purchasing.bill.view", "purchasing.bill.create"]);
  wrap();
  expect(await screen.findByText("BILL/00001")).toBeInTheDocument();
  expect(await screen.findByText(/What we owe/)).toBeInTheDocument();
  const u = userEvent.setup();
  await u.click(screen.getByRole("button", { name: "Enter a bill" }));
  await u.selectOptions(screen.getByLabelText("Supplier *"), "9");
  await u.type(screen.getByLabelText("Supplier's invoice number *"), "INV-8");
  expect(await screen.findByLabelText("Bill RICE-1 on GRN/00001")).toBeInTheDocument();
  expect(screen.queryByLabelText("Bill OIL-1 on GRN/00001")).toBeNull(); // fully billed already
  await u.click(screen.getByLabelText("Bill RICE-1 on GRN/00001"));
  expect(screen.getByLabelText("Quantity RICE-1")).toHaveValue("6"); // 10 received less 4 billed
  await u.clear(screen.getByLabelText("Price RICE-1")); await u.type(screen.getByLabelText("Price RICE-1"), "105");
  expect(screen.getByText(/received at 100/)).toBeInTheDocument();
  await u.click(screen.getByRole("button", { name: "Enter bill" }));
  await screen.findByText("BILL/00001");
  const sent = calls.find((c) => c.key === "POST /api/v1/purchasing/bills/")?.body;
  expect(sent).toMatchObject({ company: 1, branch: 3, supplier: 9, supplier_invoice_no: "INV-8", lines: [{ receipt_line: 11, quantity: "6", unit_cost: "105" }] });
  expect(typeof sent.client_key).toBe("string");
});

it("paying a bill sends the account, amount and one key; buttons follow permissions", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["purchasing.bill.view", "purchasing.payment.create"]);
  wrap();
  await screen.findByText("BILL/00001");
  expect(screen.queryByRole("button", { name: "Enter a bill" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Reverse BILL/00001" })).toBeNull();
  const u = userEvent.setup();
  await u.click(screen.getByRole("button", { name: "Pay BILL/00001" }));
  await u.selectOptions(await screen.findByLabelText("Paid from (cash or bank account) *"), "40");
  await u.clear(screen.getByLabelText("Amount *")); await u.type(screen.getByLabelText("Amount *"), "400");
  await u.click(screen.getByRole("button", { name: "Pay" }));
  await screen.findByText("BILL/00001");
  expect(calls.find((c) => c.key === "POST /api/v1/purchasing/payments/")?.body).toMatchObject({ bill: 2, paid_from: 40, amount: "400" });
});
