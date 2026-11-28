import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { LandedCostsPage } from "./landedCost";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const lc = (id: number, reversed = false) => ({ id, reference: `LC/0000${id}`, receipt_reference: "GRN/00001", charge_type: "freight", description: "", method: "value", amount: "120.0000", inventory_value: "80.0000", expensed_value: "40.0000", entry_date: "2026-11-15", reversed, reversal_reason: reversed ? "oops" : "" });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

function stub(calls: { key: string; body: any }[], perms: string[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ key: `${(init?.method ?? "GET").toUpperCase()} ${url}`, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/purchasing/landed-costs/")) return new Response(page([lc(1), lc(2, true)]));
    if (url.startsWith("/api/v1/purchasing/receipts/")) return new Response(page([{ id: 4, company: 1, reference: "GRN/00001", supplier_name: "Lagos Wholesale", reversed: false }, { id: 5, company: 1, reference: "GRN/00002", supplier_name: "X", reversed: true }]));
    if (url.startsWith("/api/v1/accounting/accounts/")) return new Response(page([{ id: 21, code: "2100", name: "Payable", type: "liability", is_postable: true, is_active: true }, { id: 22, code: "5100", name: "Cost of sales", type: "expense", is_postable: true, is_active: true }, { id: 23, code: "4100", name: "Sales", type: "income", is_postable: true, is_active: true }]));
    return new Response("{}", { status: 404 });
  }));
}

it("lists landed costs, shows the stock/expensed split and offers reverse only on live ones", async () => {
  stub([], ["purchasing.landed.view", "purchasing.landed.reverse"]);
  wrap(<LandedCostsPage />);
  await screen.findByText("LC/00001");
  expect(screen.getByRole("button", { name: "Reverse LC/00001" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Reverse LC/00002" })).toBeNull();
  expect(screen.getByText("Reversed")).toBeInTheDocument();
});

it("posts the charge with one client key, offers only sensible accounts and hides reversed receipts", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["purchasing.landed.view", "purchasing.landed.create"]);
  const u = userEvent.setup();
  wrap(<LandedCostsPage />);
  await u.click(await screen.findByRole("button", { name: "Add landed cost" }));
  expect(screen.queryByRole("option", { name: /GRN\/00002/ })).toBeNull(); // reversed receipt
  expect(screen.queryByRole("option", { name: /4100/ })).toBeNull(); // income account is never offered
  await u.selectOptions(screen.getByLabelText("Goods receipt *"), "4");
  await u.type(screen.getByLabelText("Amount *"), "120");
  await u.selectOptions(screen.getByLabelText(/Credited to/), "21");
  await u.click(screen.getByRole("button", { name: "Add landed cost" }));
  const post = calls.find((c) => c.key === "POST /api/v1/purchasing/landed-costs/")!;
  expect(post.body).toMatchObject({ company: 1, receipt: 4, charge_type: "freight", method: "value", amount: "120", credit_account: 21, expense_account: null });
  expect(typeof post.body.client_key).toBe("string");
});
