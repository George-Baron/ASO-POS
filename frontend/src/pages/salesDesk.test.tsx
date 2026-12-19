import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { CommissionPage, CreditTermsPage, DeliveryZonesPage, LeadsPage, OpportunitiesPage } from "./salesDesk";
import { DeliveryNotePrintPage, InvoicePrintPage } from "./printDocs";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso Stores", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
const page = (rows: unknown[], extra: object = {}) => JSON.stringify({ count: rows.length, results: rows, ...extra });
type Call = { key: string; body: any };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });

function stub(calls: Call[], perms: string[], routes: Record<string, () => Response>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    for (const [k, v] of Object.entries(routes)) if (key.startsWith(k)) return v();
    if (init?.method && init.method !== "GET") return new Response("{}", { status: 201 });
    return new Response(page([]));
  }));
}
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
const custs = () => new Response(page([{ id: 5, name: "Ada Stores" }]));

describe("customer credit", () => {
  const terms = (hold: boolean) => () => new Response(page([{ id: 1, customer: 5, credit_limit: "1000.0000", terms_days: 14, on_hold: hold, hold_reason: hold ? "Cheque bounced" : "", exposure: "250.0000" }]));
  it("puts a customer on hold only with a reason, and releases one", async () => {
    const calls: Call[] = []; stub(calls, ["sales.invoice.view", "sales.credit.manage"], { "GET /api/v1/customers/customers/": custs, "GET /api/v1/sales/credit-terms/": terms(false) });
    vi.spyOn(window, "prompt").mockReturnValue("Cheque bounced");
    wrap(<CreditTermsPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Hold Ada Stores" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/sales/credit-terms/hold/")?.body).toMatchObject({ customer: 5, reason: "Cheque bounced" }));
  });
  it("does not hold without a reason", async () => {
    const calls: Call[] = []; stub(calls, ["sales.credit.manage"], { "GET /api/v1/customers/customers/": custs, "GET /api/v1/sales/credit-terms/": terms(false) });
    vi.spyOn(window, "prompt").mockReturnValue("  ");
    wrap(<CreditTermsPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Hold Ada Stores" }));
    expect(calls.some((c) => c.key.includes("/hold/"))).toBe(false);
  });
  it("releases a held customer", async () => {
    const calls: Call[] = []; stub(calls, ["sales.credit.manage"], { "GET /api/v1/customers/customers/": custs, "GET /api/v1/sales/credit-terms/": terms(true) });
    wrap(<CreditTermsPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Release Ada Stores" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/sales/credit-terms/release/")).toBe(true));
  });
  it("shows no hold or release buttons without the permission", async () => {
    stub([], ["sales.invoice.view"], { "GET /api/v1/customers/customers/": custs, "GET /api/v1/sales/credit-terms/": terms(true) });
    wrap(<CreditTermsPage />);
    await screen.findByText("Cheque bounced");
    expect(screen.queryByRole("button", { name: /Release|Hold/ })).toBeNull();
    expect(screen.queryByLabelText("Set credit terms")).toBeNull();
  });
});

describe("delivery zones", () => {
  it("adds a zone with the typed fee", async () => {
    const calls: Call[] = []; stub(calls, ["sales.delivery.manage"], {});
    wrap(<DeliveryZonesPage />);
    const u = userEvent.setup();
    await u.type(await screen.findByLabelText("Zone name *"), "Island"); await u.clear(screen.getByLabelText("Fee *")); await u.type(screen.getByLabelText("Fee *"), "1500");
    await u.click(screen.getByRole("button", { name: "Add zone" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/sales/delivery-zones/")?.body).toMatchObject({ name: "Island", fee: "1500", is_active: true }));
  });
  it("is read-only without the permission", async () => {
    stub([], ["sales.pick.view"], { "GET /api/v1/sales/delivery-zones/": () => new Response(page([{ id: 1, name: "Mainland", areas: "", fee: "500.0000", is_active: true }])) });
    wrap(<DeliveryZonesPage />);
    await screen.findByText("Mainland");
    expect(screen.queryByRole("button", { name: /Edit|Turn off/ })).toBeNull();
  });
});

describe("commission", () => {
  const run = (status: string) => () => new Response(page([{ id: 9, reference: "COM/00001", period_start: "2026-11-01", period_end: "2026-11-30", status, total: "300.0000", note: "", lines: [{ rep: 1, rep_name: "Ola", sales_base: "3000.0000", returns_base: "0", rate_percent: "10.0000", amount: "300.0000" }] }]));
  it("lets a manager send a draft for approval but not post it", async () => {
    const calls: Call[] = []; stub(calls, ["sales.commission.view", "sales.commission.manage"], { "GET /api/v1/sales/commission-runs/": run("draft") });
    wrap(<CommissionPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Send COM/00001 for approval" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/sales/commission-runs/9/submit/")).toBe(true));
    expect(screen.queryByRole("button", { name: "Post COM/00001" })).toBeNull();
  });
  it("shows Post only to a poster and only once approved", async () => {
    const calls: Call[] = []; stub(calls, ["sales.commission.view", "sales.commission.post"], { "GET /api/v1/sales/commission-runs/": run("approved") });
    wrap(<CommissionPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Post COM/00001" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/sales/commission-runs/9/post/")).toBe(true));
  });
  it("refuses the screen without view permission", async () => {
    stub([], ["sales.invoice.view"], {});
    wrap(<CommissionPage />);
    expect(await screen.findByText(/do not have permission/)).toBeInTheDocument();
  });
});

describe("leads", () => {
  it("warns about a duplicate and adds only after confirmation", async () => {
    const calls: Call[] = []; let n = 0;
    stub(calls, ["sales.crm.view", "sales.crm.manage"], { "POST /api/v1/sales/leads/": () => (++n === 1
      ? new Response(JSON.stringify({ code: "duplicate_warning", detail: "dup", matches: [{ kind: "customer", id: 5, name: "Ada Stores", why: "same phone" }] }), { status: 409 })
      : new Response("{}", { status: 201 })) });
    wrap(<LeadsPage />);
    const u = userEvent.setup();
    await u.type(await screen.findByLabelText("Name *"), "Ada"); await u.type(screen.getByLabelText("Phone"), "0803 111 2222");
    await u.click(screen.getByRole("button", { name: "Add lead" }));
    expect(await screen.findByText(/Ada Stores \(same phone\)/)).toBeInTheDocument();
    expect(calls.filter((c) => c.key === "POST /api/v1/sales/leads/")[0].body.confirm_duplicate).toBe(false);
    await u.click(screen.getByRole("button", { name: "Add anyway" }));
    await waitFor(() => expect(calls.filter((c) => c.key === "POST /api/v1/sales/leads/")[1].body.confirm_duplicate).toBe(true));
  });
  it("needs a reason to mark a lead lost, and converts in one step", async () => {
    const calls: Call[] = []; stub(calls, ["sales.crm.view", "sales.crm.manage"], { "GET /api/v1/sales/leads/": () => new Response(page([{ id: 4, name: "Bola", phone: "080", email: "", source: "", status: "qualified", lost_reason: "", customer: null }])) });
    const p = vi.spyOn(window, "prompt").mockReturnValueOnce("").mockReturnValueOnce("No budget");
    wrap(<LeadsPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Lose Bola" }));
    expect(calls.some((c) => c.key.includes("/lose/"))).toBe(false);
    await u.click(screen.getByRole("button", { name: "Lose Bola" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/sales/leads/4/lose/")?.body).toEqual({ reason: "No budget" }));
    await u.click(screen.getByRole("button", { name: "Convert Bola" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/sales/leads/4/convert/")).toBe(true));
    expect(p).toHaveBeenCalledTimes(2);
  });
  it("hides actions without sales.crm.manage", async () => {
    stub([], ["sales.crm.view"], { "GET /api/v1/sales/leads/": () => new Response(page([{ id: 4, name: "Bola", phone: "080", email: "", source: "", status: "new", lost_reason: "", customer: null }])) });
    wrap(<LeadsPage />);
    await screen.findByText("Bola");
    expect(screen.queryByRole("button", { name: /Convert|Lose/ })).toBeNull();
  });
});

describe("opportunities", () => {
  it("offers a quotation only for a won opportunity", async () => {
    stub([], ["sales.crm.view", "sales.crm.manage"], { "GET /api/v1/customers/customers/": custs, "GET /api/v1/sales/opportunities/": () => new Response(page([
      { id: 1, title: "Shelves", customer: 5, expected_value: "900.0000", status: "open", lost_reason: "", quotation: null, quotation_reference: null },
      { id: 2, title: "Desks", customer: 5, expected_value: "500.0000", status: "won", lost_reason: "", quotation: null, quotation_reference: null }])) });
    wrap(<OpportunitiesPage />);
    expect(await screen.findByRole("button", { name: "Quote Desks" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Quote Shelves" })).toBeNull();
    expect(screen.getByRole("button", { name: "Win Shelves" })).toBeInTheDocument();
  });
});

describe("A4 documents", () => {
  it("prints an invoice from the saved figures with the company name", async () => {
    stub([], ["sales.invoice.view"], { "GET /api/v1/sales/invoices/3/": () => new Response(JSON.stringify({ reference: "INV/00003", order_reference: "SO/00001", customer_name: "Ada Stores", invoice_date: "2026-11-01", due_date: "2026-11-15", memo: "", subtotal: "100.0000", tax_total: "7.5000", total: "107.5000", paid: "0", outstanding: "107.5000", status: "unpaid",
      lines: [{ line_no: 1, sku: "S1", name: "Shelf", quantity: "2.0000", unit_price: "50.0000", discount_percent: "0", tax_rate: "7.5000", line_subtotal: "100.0000", line_tax: "7.5000" }] })) });
    render(<MemoryRouter initialEntries={["/i/3"]}><AuthProvider><Routes><Route path="/i/:id" element={<InvoicePrintPage />} /></Routes></AuthProvider></MemoryRouter>);
    const doc = await screen.findByLabelText("Invoice");
    expect(doc).toHaveClass("print-doc");
    expect(doc).toHaveTextContent("Aso Stores"); expect(doc).toHaveTextContent("INV/00003"); expect(doc).toHaveTextContent("Shelf");
  });
  it("prints a delivery note with no prices and a signature line", async () => {
    stub([], ["sales.pick.view"], { "GET /api/v1/sales/pick-lists/4/": () => new Response(JSON.stringify({ reference: "PK/00004", status: "dispatched", order_reference: "SO/00001", customer_name: "Ada Stores", delivery_address: "5 Lagos Rd", packages: 2, carrier: "Dele", waybill: "W1", delivered_at: null, delivered_to: "",
      lines: [{ line_no: 1, sku: "S1", name: "Shelf", quantity: "2.0000", picked: "2.0000" }] })) });
    render(<MemoryRouter initialEntries={["/p/4"]}><AuthProvider><Routes><Route path="/p/:id" element={<DeliveryNotePrintPage />} /></Routes></AuthProvider></MemoryRouter>);
    const doc = await screen.findByLabelText("Delivery note");
    expect(doc).toHaveClass("print-doc");
    expect(doc).toHaveTextContent("5 Lagos Rd"); expect(doc).toHaveTextContent("Signature");
    expect(doc).not.toHaveTextContent(/Price|VAT/);
  });
});
