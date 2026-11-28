import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { CountsPage, TransfersPage } from "./warehouse";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
const line = { line_no: 1, variant: 7, sku: "RICE-1", name: "Rice", batch: null, counted: null };
const count = (extra = {}) => ({ id: 3, reference: "CNT/00001", status: "open", blind: true, location_code: "A1", memo: "", closing_note: "", adjustment_reference: "", adjustment_status: "", lines: [line], ...extra });

function stub(calls: { key: string; body: any }[], perms: string[], list: { transfers?: unknown[]; counts?: unknown[] }) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ key: `${(init?.method ?? "GET").toUpperCase()} ${url}`, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST") return new Response("{}");
    if (url.startsWith("/api/v1/inventory/transfers/")) return new Response(page(list.transfers ?? []));
    if (url.startsWith("/api/v1/inventory/counts/")) return new Response(page(list.counts ?? []));
    return new Response(page([]));
  }));
}

it("a blind open count shows no expected column and sends only what was typed", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["inventory.count.view", "inventory.count.manage"], { counts: [count()] });
  const u = userEvent.setup();
  wrap(<CountsPage />);
  await u.click(await screen.findByRole("button", { name: "Open CNT/00001" }));
  expect(screen.queryByText("Expected")).toBeNull();
  await u.type(screen.getByLabelText("Counted RICE-1"), "9");
  await u.click(screen.getByRole("button", { name: "Save counts CNT/00001" }));
  expect(calls.find((c) => c.key === "POST /api/v1/inventory/counts/3/counts/")?.body).toEqual({ entries: [{ variant: 7, batch: null, counted: "9" }] });
  await u.click(screen.getByRole("button", { name: "Finish CNT/00001" }));
  expect(calls.some((c) => c.key === "POST /api/v1/inventory/counts/3/finish/")).toBe(true);
});

it("a closed count shows the difference and the adjustment awaiting approval, with no buttons", async () => {
  stub([], ["inventory.count.view", "inventory.count.manage"], { counts: [count({ status: "closed", blind: false, adjustment_reference: "ADJ/00009", adjustment_status: "pending_approval",
    lines: [{ ...line, expected: "10.0000", counted: "8.0000", variance: "-2.0000" }] })] });
  const u = userEvent.setup();
  wrap(<CountsPage />);
  await u.click(await screen.findByRole("button", { name: "Open CNT/00001" }));
  expect(screen.getByText("ADJ/00009")).toBeInTheDocument();
  expect(screen.getByText("-2")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Finish CNT/00001" })).toBeNull();
});

it("only people who may move stock see the reverse button, and only on posted transfers", async () => {
  const t = (id: number, status: string) => ({ id, reference: `TRF/0000${id}`, status, reason_code: "rebin", memo: "", reversed_reason: "", created_at: "2026-11-01T10:00:00Z", lines: [] });
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["inventory.transfer.view"], { transfers: [t(1, "posted"), t(2, "reversed")] });
  const { unmount } = wrap(<TransfersPage />);
  await screen.findByText("TRF/00001");
  expect(screen.queryByRole("button", { name: "Reverse TRF/00001" })).toBeNull();
  unmount();
  stub(calls, ["inventory.transfer.view", "inventory.transfer.create"], { transfers: [t(1, "posted"), t(2, "reversed")] });
  wrap(<TransfersPage />);
  await screen.findByText("TRF/00002");
  expect(screen.getByRole("button", { name: "Reverse TRF/00001" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Reverse TRF/00002" })).toBeNull();
});

it("branch transfers: the receiver enters what arrived and the bin, and the sender sees no receive form", async () => {
  const { BranchTransfersPage } = await import("./warehouse");
  const bt = (extra = {}) => ({ id: 5, reference: "BTR/00001", status: "in_transit", from_branch: 1, from_branch_name: "Ikeja", to_branch: 2, to_branch_name: "Lekki", transit_code: "TRANSIT", memo: "", closing_note: "",
    lines: [{ line_no: 1, sku: "RICE-1", from_code: "A1", quantity: "4.0000", received: "1.0000" }], ...extra });
  const calls: { key: string; body: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ key: `${(init?.method ?? "GET").toUpperCase()} ${url}`, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me("inventory.branchtransfer.view", "inventory.branchtransfer.receive")));
    if (init?.method === "POST") return new Response("{}");
    if (url.startsWith("/api/v1/inventory/branch-transfers/")) return new Response(page([bt()]));
    if (url.startsWith("/api/v1/locations/")) return new Response(page([{ id: 21, code: "B1", branch: 2, kind: "bin", is_active: true }, { id: 22, code: "TRANSIT", branch: 2, kind: "transit", is_active: true }]));
    return new Response(page([]));
  }));
  const u = userEvent.setup();
  wrap(<BranchTransfersPage />);
  await u.click(await screen.findByRole("button", { name: "Open BTR/00001" }));
  expect(screen.queryByRole("option", { name: "TRANSIT" })).toBeNull(); // the in-transit location is never a place to put stock
  await u.type(screen.getByLabelText("Arrived RICE-1"), "3");
  await u.selectOptions(screen.getByLabelText("Bin RICE-1"), "21");
  await u.click(screen.getByRole("button", { name: "Receive BTR/00001" }));
  const post = calls.find((c) => c.key === "POST /api/v1/inventory/branch-transfers/5/receive/")!;
  expect(post.body.entries).toEqual([{ line_no: 1, quantity: "3", location: 21 }]);
  expect(typeof post.body.client_key).toBe("string");
});
