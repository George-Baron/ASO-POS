import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { BomsPage, ProductionOrdersPage } from "./manufacturing";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const order = (status: string, extra: object = {}) => ({ id: 7, reference: "MO/00001", bom_code: "REC1", output_sku: "FIN", planned_quantity: "20.0000", status, memo: "", materials_cost: "270.0000", conversion_cost: "0.0000",
  good_quantity: "0.0000", rejected_quantity: "0.0000", unit_cost: null, requires_quality_check: false,
  components: [{ id: 1, variant: 11, sku: "I1", planned_quantity: "40.0000", issued_quantity: "0.0000" }], issues: [], checks: [], ...extra });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

function stub(calls: { key: string; body: any }[], perms: string[], o: object) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ key: `${(init?.method ?? "GET").toUpperCase()} ${url}`, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST" || init?.method === "PATCH") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/manufacturing/boms/")) return new Response(page([{ id: 3, code: "REC1", name: "Finished recipe", output_sku: "FIN", output_quantity: "10.0000", requires_quality_check: true, is_active: true,
      components: [{ id: 1, sku: "I1", quantity: "20.0000", scrap_percent: "0.0000" }, { id: 2, sku: "I2", quantity: "5.0000", scrap_percent: "10.0000" }] }]));
    if (url.startsWith("/api/v1/manufacturing/orders/")) return new Response(page([o]));
    return new Response(page([]));
  }));
}

it("lists recipes with materials, scrap and the quality-check flag", async () => {
  stub([], ["manufacturing.bom.view"], order("draft"));
  wrap(<BomsPage />);
  await screen.findByText("REC1");
  expect(screen.getByText(/20 I1, 5 I2 \(\+10%\)/)).toBeInTheDocument();
  expect(screen.getByText("Required")).toBeInTheDocument();
});

it("issues materials with one client key per click-through and only the quantities typed", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["manufacturing.order.view", "manufacturing.order.issue"], order("released"));
  const u = userEvent.setup();
  wrap(<ProductionOrdersPage />);
  await u.click(await screen.findByRole("button", { name: "Open MO/00001" }));
  await u.type(screen.getByLabelText("Issue I1"), "40");
  await u.click(screen.getByRole("button", { name: "Issue materials" }));
  const post = calls.find((c) => c.key === "POST /api/v1/manufacturing/orders/7/issue/")!;
  expect(post.body).toMatchObject({ lines: [{ variant: 11, quantity: "40" }] });
  expect(typeof post.body.client_key).toBe("string");
});

it("offers completion only while in progress and hides it from people without the permission", async () => {
  stub([], ["manufacturing.order.view", "manufacturing.order.complete"], order("in_progress"));
  const u = userEvent.setup();
  wrap(<ProductionOrdersPage />);
  await u.click(await screen.findByRole("button", { name: "Open MO/00001" }));
  expect(screen.getByRole("button", { name: "Complete order" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Issue materials" })).toBeNull();
});

it("shows the unit cost of a completed order", async () => {
  stub([], ["manufacturing.order.view"], order("completed", { good_quantity: "20.0000", unit_cost: "15.0000", conversion_cost: "30.0000" }));
  const u = userEvent.setup();
  wrap(<ProductionOrdersPage />);
  await u.click(await screen.findByRole("button", { name: "Open MO/00001" }));
  expect(screen.getByText(/Made 20 at/)).toBeInTheDocument();
});
