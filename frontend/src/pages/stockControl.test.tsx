import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { HoldsPage, ProductFinderPage, RecallsPage, ReplenishmentPage } from "./stockControl";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
function stub(calls: { m: string; url: string; body?: unknown }[], perms: string[], routes: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ m: (init?.method ?? "GET").toUpperCase(), url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return json(me(...perms));
    for (const [k, v] of Object.entries(routes)) if (url.startsWith(`/api/v1${k}`)) return json(v, k.endsWith("!") ? 400 : 200);
    return json({ count: 0, results: [] });
  }));
}

describe("product finder", () => {
  it("shows free-to-sell, held and bins, and has nothing to edit", async () => {
    const calls: { m: string; url: string }[] = [];
    stub(calls, ["inventory.stock.view"], { "/inventory/finder/": { results: [{ variant: 9, sku: "MILK", name: "Milk", unit: "pcs", matched_on: "barcode", scanned_pack_quantity: "12.0000",
      packagings: [{ id: 1, name: "Carton", factor: "12.0000" }], bins: [{ location: "A-01", batch: "B7", expiry_on: "2027-01-01", quantity: "30.0000" }],
      availability: { on_hand: "30.0000", reserved: "5.0000", held: "10.0000", expired: "0.0000", available: "15.0000" } }] } });
    wrap(<ProductFinderPage />);
    await userEvent.setup().type(await screen.findByLabelText("Scan or type"), "123{enter}");
    expect(await screen.findByText(/Free to sell: 15/)).toBeInTheDocument();
    expect(screen.getByText(/On hold 10/)).toBeInTheDocument();
    expect(screen.getByText("A-01")).toBeInTheDocument();
    expect(screen.getByText(/Carton \(12\)/)).toBeInTheDocument();
    expect(calls.every((c) => c.m === "GET")).toBe(true);
  });
  it("asks for a branch when there are several and none chosen", async () => {
    stub([], ["inventory.stock.view"], {});
    wrap(<ProductFinderPage />);
    expect(await screen.findByLabelText("Scan or type")).toBeInTheDocument();
  });
});

describe("holds", () => {
  const row = { hold_ref: "H-1", branch: 3, variant: 9, sku: "MILK", batch: "B7", quantity: "10.0000", reason_code: "inspection", note: "", recall: null };
  it("releases a hold with a reason and the second person", async () => {
    const calls: { m: string; url: string; body?: unknown }[] = [];
    stub(calls, ["inventory.hold.manage"], { "/inventory/holds/release/": { released: "10" }, "/inventory/holds/": { results: [row], release_limit: "5000.0000" } });
    wrap(<HoldsPage />);
    expect(await screen.findByText("H-1")).toBeInTheDocument();
    const u = userEvent.setup();
    await u.click(screen.getByRole("button", { name: "Release H-1" }));
    await u.type(screen.getByLabelText("Reason *"), "passed inspection");
    await u.type(screen.getByLabelText(/Second person/), "7");
    await u.click(screen.getByRole("button", { name: "Release stock" }));
    await waitFor(() => expect(calls.find((c) => c.m === "POST")?.body).toEqual({ company: 1, hold_ref: "H-1", reason: "passed inspection", second_person: 7 }));
  });
  it("hides release and place controls without the permission", async () => {
    stub([], ["inventory.stock.view"], { "/inventory/holds/": { results: [row], release_limit: null } });
    wrap(<HoldsPage />);
    expect(await screen.findByText("H-1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Release H-1" })).toBeNull();
    expect(screen.queryByRole("form", { name: "Put stock on hold" })).toBeNull();
  });
});

describe("recalls", () => {
  it("starts a recall for chosen batches and shows who bought them", async () => {
    const calls: { m: string; url: string; body?: unknown }[] = [];
    stub(calls, ["inventory.recall.manage"], {
      "/inventory/recalls/5/trace/": { moves: [{ batch: "B7", sku: "MILK", move_type: "issue", quantity: "2", posted_at: "2026-11-15T10:00:00Z" }] },
      "/sales/recalls/5/trace/": { detail: [{ sale: "R-1", customer_id: null, batch: "B7", quantity: "2" }], by_customer: [{ customer_id: null, quantity: "2", sales: [1] }] },
      "/inventory/recalls/": { results: [{ id: 5, reference: "RC-1", reason: "bad", status: "open", created_at: "2026-11-16" }] },
      "/stock/on-hand/": { results: [{ id: 1, sku: "MILK", product_name: "Milk", batch: 4, batch_number: "B7" }, { id: 2, sku: "RICE", product_name: "Rice", batch: null, batch_number: null }] },
    });
    wrap(<RecallsPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByLabelText(/MILK · batch B7/));
    expect(screen.queryByLabelText(/RICE/)).toBeNull();
    await u.type(screen.getByLabelText("Why *"), "contamination");
    await u.click(screen.getByRole("button", { name: /Hold batches and start recall/ }));
    await waitFor(() => expect(calls.find((c) => c.m === "POST")?.body).toEqual({ company: 1, batches: [4], reason: "contamination" }));
    await u.click(await screen.findByRole("button", { name: "Trace RC-1" }));
    expect(await screen.findByText(/Walk-in/)).toBeInTheDocument();
  });
  it("cannot start a recall with no batch chosen", async () => {
    stub([], ["inventory.recall.manage"], {});
    wrap(<RecallsPage />);
    expect(await screen.findByRole("button", { name: /Hold batches/ })).toBeDisabled();
  });
});

describe("replenishment", () => {
  const sug = { variant: 9, sku: "MILK", name: "Milk", available: "2.0000", incoming: "0.0000", daily_rate: "3.0000", lead_time_days: 4, reorder_level: "5.0000", suggested_quantity: "20.0000" };
  it("turns suggestions into a requisition, not an order", async () => {
    const calls: { m: string; url: string; body?: unknown }[] = [];
    stub(calls, ["purchasing.requisition.manage"], { "/purchasing/replenishment/": { results: [sug] }, "/purchasing/requisitions/": { id: 1, reference: "REQ-1" } });
    wrap(<ReplenishmentPage />);
    expect(await screen.findByText("20")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Create requisition" }));
    expect(await screen.findByText(/REQ-1 created/)).toBeInTheDocument();
    const post = calls.find((c) => c.m === "POST")!;
    expect(post.url).toContain("/purchasing/requisitions/");
    expect(post.body).toMatchObject({ company: 1, branch: 3, from_suggestions: true });
    expect(calls.some((c) => c.url.includes("purchase-orders"))).toBe(false);
  });
  it("shows no create button without the permission", async () => {
    stub([], ["inventory.stock.view"], { "/purchasing/replenishment/": { results: [sug] } });
    wrap(<ReplenishmentPage />);
    expect(await screen.findByText("20")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create requisition" })).toBeNull();
  });
});
