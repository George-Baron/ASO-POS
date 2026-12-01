import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import ReorderLevelsPage from "./reorder";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
function stub(calls: string[], perms: string[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${(init?.method ?? "GET").toUpperCase()} ${url}`);
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    if (url.startsWith("/api/v1/inventory/reorder-levels/")) return new Response(JSON.stringify({ count: 1, results: [{ id: 4, branch: 3, variant: 9, sku: "I1", min_quantity: "5.0000", reorder_quantity: null }] }));
    return new Response(JSON.stringify({ count: 0, results: [] }));
  }));
}

it("lists levels read-only for someone who may only view", async () => {
  stub([], ["inventory.reorder.view"]);
  wrap(<ReorderLevelsPage />);
  await screen.findByText("I1");
  expect(screen.getByText("Main")).toBeInTheDocument();
  expect(screen.getByText("5")).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "Set reorder level" })).toBeNull();
  expect(screen.queryByRole("button", { name: /remove/i })).toBeNull();
});

it("removes a level for someone who may manage them", async () => {
  const calls: string[] = [];
  stub(calls, ["inventory.reorder.view", "inventory.reorder.manage"]);
  const u = userEvent.setup();
  wrap(<ReorderLevelsPage />);
  await u.click(await screen.findByRole("button", { name: "Remove level I1" }));
  expect(calls).toContain("DELETE /api/v1/inventory/reorder-levels/4/");
});
