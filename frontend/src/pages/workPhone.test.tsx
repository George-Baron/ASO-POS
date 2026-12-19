import "fake-indexeddb/auto";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { discard, waiting } from "../lib/outbox";
import { DeliverWork, PickWork, WorkHub } from "./workPhone";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const pick = { id: 7, reference: "PK/00007", status: "open", order_reference: "SO/00001", customer_name: "Ada Stores", lines: [{ line_no: 1, variant: 1, sku: "S1", name: "Shelf", quantity: "2.0000", picked: null, bins: [{ location: "A-01", quantity: "5" }] }] };
const drop = { id: 8, reference: "PK/00008", order_reference: "SO/00002", customer_name: "Bola", delivery_address: "5 Lagos Rd", packages: 1, carrier: "Dele" };

beforeEach(async () => { document.cookie = "csrftoken=t"; for (const c of await waiting()) await discard(c.id!); });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

// `online` false: the list loads, then every other call fails like a phone with no signal.
function stub(perms: string[], list: unknown[], online: { v: boolean }, posts: string[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST") { if (!online.v) throw new TypeError("Failed to fetch"); posts.push(url); return new Response("{}", { status: 200 }); }
    if (url.startsWith("/api/v1/sales/pick-lists/")) return new Response(page(list));
    return new Response(page([]));
  }));
}
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

it("shows each phone tile only to people who hold its permission", async () => {
  stub(["sales.pick.deliver"], [], { v: true });
  wrap(<WorkHub />);
  expect(await screen.findByRole("link", { name: /Deliver/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Pick/ })).toBeNull();
  expect(screen.queryByRole("link", { name: /Count/ })).toBeNull();
});

it("picks by scanning, refuses a short line without a reason, and keeps the work on the phone while offline", async () => {
  const online = { v: false }; stub(["sales.pick.manage"], [pick], online);
  wrap(<PickWork />);
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Open PK/00007" }));
  const scan = screen.getByLabelText("Scan an item");
  await u.type(scan, "S1{enter}");
  expect(await screen.findByText("S1 picked.")).toBeInTheDocument();
  await u.click(screen.getByRole("button", { name: "Finish picking" }));
  expect(await screen.findByText("Say why each short line is short.")).toBeInTheDocument();
  expect(await waiting()).toHaveLength(0);
  await u.type(screen.getByLabelText("Why short?"), "damaged");
  await u.click(screen.getByRole("button", { name: "Finish picking" }));
  await screen.findByText("PK/00007 done.");
  const q = await waiting();
  expect(q.map((c) => c.path)).toEqual(["/sales/pick-lists/7/picks/", "/sales/pick-lists/7/picked/"]); // still waiting: no signal
  expect((q[0].body as any).entries[0]).toMatchObject({ picked: "1", short_reason: "damaged" });
});

it("rejects an item that is not on the list", async () => {
  stub(["sales.pick.manage"], [pick], { v: true });
  wrap(<PickWork />);
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Open PK/00007" }));
  await u.type(screen.getByLabelText("Scan an item"), "ZZ{enter}");
  expect(await screen.findByText("ZZ is not on this list.")).toBeInTheDocument();
});

it("asks who received the goods, then sends the delivery once online", async () => {
  const posts: string[] = []; stub(["sales.pick.deliver"], [drop], { v: true }, posts);
  wrap(<DeliverWork />);
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Open PK/00008" }));
  await u.click(screen.getByRole("button", { name: "Confirm delivered" }));
  expect(await waiting()).toHaveLength(0);
  expect(posts).toHaveLength(0); // nothing is sent without a name
  await u.type(screen.getByLabelText("Who received it? *"), "Mrs Bola");
  await u.click(screen.getByRole("button", { name: "Confirm delivered" }));
  await waitFor(() => expect(posts).toContain("/api/v1/sales/pick-lists/8/deliver/"));
});
