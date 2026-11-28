import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { PickListsPage, StartPicking } from "./picking";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const line = { line_no: 1, variant: 7, sku: "RICE-1", name: "Rice", quantity: "5.0000", picked: null, short_reason: "", bins: [{ location: "A1", quantity: "10.0000" }] };
const pl = (id: number, status: string, extra = {}) => ({ id, reference: `PCK/0000${id}`, status, order_reference: "SO/00001", order_kind: "customer_order", customer_name: "Ada Stores", delivery_address: "", packages: null, pack_note: "", carrier: "", waybill: "", closing_note: "", lines: [line], ...extra });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

function stub(calls: { key: string; body: any }[], perms: string[], lists: unknown[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ key: `${(init?.method ?? "GET").toUpperCase()} ${url}`, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST") return new Response("{}", { status: 201 });
    return new Response(page(lists));
  }));
}

it("shows the bins to pick from and sends only what was typed, with the short reason", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["sales.pick.view", "sales.pick.manage"], [pl(1, "open")]);
  const u = userEvent.setup();
  wrap(<PickListsPage />);
  await u.click(await screen.findByRole("button", { name: "Open PCK/00001" }));
  expect(screen.getByText("A1 (10)")).toBeInTheDocument();
  await u.type(screen.getByLabelText("Picked RICE-1"), "3"); await u.type(screen.getByLabelText("Reason RICE-1"), "only 3 on the shelf");
  await u.click(screen.getByRole("button", { name: "Save picks PCK/00001" }));
  expect(calls.find((c) => c.key === "POST /api/v1/sales/pick-lists/1/picks/")?.body).toEqual({ entries: [{ line_no: 1, picked: "3", short_reason: "only 3 on the shelf" }] });
});

it("offers only the next step: pack after picked, dispatch after packed, nothing once dispatched", async () => {
  stub([], ["sales.pick.view", "sales.pick.manage"], [pl(1, "picked"), pl(2, "packed"), pl(3, "dispatched", { carrier: "GIG", waybill: "W1", packages: 2 })]);
  const u = userEvent.setup();
  wrap(<PickListsPage />);
  await u.click(await screen.findByRole("button", { name: "Open PCK/00001" }));
  expect(screen.getByRole("button", { name: "Pack PCK/00001" })).toBeInTheDocument();
  await u.click(screen.getByRole("button", { name: "Open PCK/00002" }));
  expect(screen.getByRole("button", { name: "Dispatch PCK/00002" })).toBeInTheDocument();
  await u.click(screen.getByRole("button", { name: "Open PCK/00003" }));
  expect(screen.getByText(/Sent with GIG/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Cancel PCK/00003" })).toBeNull();
});

it("the start-picking button posts with one key and is hidden without the permission", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["sales.pick.manage"], []);
  const u = userEvent.setup();
  const { unmount } = wrap(<StartPicking kind="order" id={9} reference="SO/00009" />);
  await u.click(await screen.findByRole("button", { name: "Start picking SO/00009" }));
  const post = calls.find((c) => c.key === "POST /api/v1/sales/pick-lists/")!;
  expect(post.body).toMatchObject({ order: 9 }); expect(typeof post.body.client_key).toBe("string");
  unmount();
  stub([], ["sales.pick.view"], []);
  wrap(<StartPicking kind="order" id={9} reference="SO/00009" />);
  await screen.findByText("", { selector: "body" });
  expect(screen.queryByRole("button", { name: "Start picking SO/00009" })).toBeNull();
});
