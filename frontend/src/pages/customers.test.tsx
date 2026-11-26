import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { CustomerLoyaltyPage, CustomersPage } from "./customers";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

it("customers: lists name, phone and points, and a new customer is posted for the company", async () => {
  const calls: { key: string; body: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("customers.customer.view", "customers.customer.create")));
    if (key === "POST /api/v1/customers/customers/") return new Response(JSON.stringify({ id: 2 }), { status: 201 });
    if (url.startsWith("/api/v1/customers/customers/")) return new Response(page([{ id: 1, company: 1, name: "Ada", phone: "0803 123 4567", email: "", is_active: true, loyalty_balance: 42 }]));
    return new Response("{}", { status: 404 });
  }));
  render(<MemoryRouter><AuthProvider><CustomersPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText("Ada")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "42" })).toHaveAttribute("href", "/customers/1/loyalty");
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: /add customer|new customer/i }));
  await user.type(screen.getByLabelText(/^Name/), "Chi");
  await user.type(screen.getByLabelText("Phone"), "0803 999 0000");
  await user.click(screen.getByRole("button", { name: /^save|^add|^create/i }));
  await screen.findByText("Ada");
  expect(calls.find((c) => c.key === "POST /api/v1/customers/customers/")?.body).toMatchObject({ company: 1, name: "Chi", phone: "0803 999 0000" });
});

it("loyalty history shows entries, and a correction needs points and a reason and sends one key", async () => {
  const calls: { key: string; body: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("customers.customer.view", "customers.loyalty.post")));
    if (key === "POST /api/v1/customers/customers/1/loyalty-adjust/") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/customers/customers/1/loyalty/")) return new Response(page([{ id: 1, kind: "earn", points: 10, balance_after: 10, source_type: "sale", memo: "T01/000001", created_at: "2026-11-15T10:00:00Z" }]));
    if (url === "/api/v1/customers/customers/1/") return new Response(JSON.stringify({ name: "Ada" }));
    return new Response("{}", { status: 404 });
  }));
  render(<MemoryRouter initialEntries={["/customers/1/loyalty"]}><AuthProvider><Routes><Route path="/customers/:id/loyalty" element={<CustomerLoyaltyPage />} /></Routes></AuthProvider></MemoryRouter>);
  expect(await screen.findByText("Loyalty points: Ada")).toBeInTheDocument();
  expect(screen.getByText("Earned")).toBeInTheDocument();
  const user = userEvent.setup();
  expect(screen.getByRole("button", { name: "Adjust points" })).toBeDisabled();
  await user.type(screen.getByLabelText("Points (+ or −)"), "-5");
  await user.type(screen.getByLabelText("Reason"), "Wrong customer");
  await user.click(screen.getByRole("button", { name: "Adjust points" }));
  expect(await screen.findByText("Points adjusted.")).toBeInTheDocument();
  const sent = calls.find((c) => c.key.startsWith("POST"))?.body;
  expect(sent).toMatchObject({ points: -5, memo: "Wrong customer" });
  expect(typeof sent.key).toBe("string");
});
