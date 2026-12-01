import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import PutawayPage from "./putaway";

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
    if (url.startsWith("/api/v1/inventory/putaway-rules/")) return new Response(JSON.stringify({ count: 2, results: [
      { id: 1, branch: 3, variant: 9, sku: "I1", location: 5, location_code: "A1", priority: 1, max_quantity: "10.0000" },
      { id: 2, branch: 3, variant: 9, sku: "I1", location: 6, location_code: "A2", priority: 2, max_quantity: null }] }));
    return new Response(JSON.stringify({ count: 0, results: [] }));
  }));
}

it("lists rules with capacity or no limit", async () => {
  stub([], ["inventory.putaway.view"]);
  wrap(<PutawayPage />);
  await screen.findByText("A1");
  expect(screen.getByText("10")).toBeInTheDocument();
  expect(screen.getByText("No limit")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "New rule" })).toBeNull();
});

it("removes a rule for someone who may manage them", async () => {
  const calls: string[] = [];
  stub(calls, ["inventory.putaway.view", "inventory.putaway.manage"]);
  const u = userEvent.setup();
  wrap(<PutawayPage />);
  await u.click(await screen.findByRole("button", { name: "Remove rule I1 A1" }));
  expect(calls).toContain("DELETE /api/v1/inventory/putaway-rules/1/");
});
