import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import UpdatePrompt from "../components/UpdatePrompt";
import { AccessReviewPage, BackupsPage, PermissionMatrixPage } from "./adminSecurity";
import { BranchesPage } from "./setupPages";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
type Call = { m: string; url: string; body?: unknown };
function stub(calls: Call[], perms: string[], routes: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ m: (init?.method ?? "GET").toUpperCase(), url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return json(me(...perms));
    for (const [k, v] of Object.entries(routes)) if (url.startsWith(`/api/v1${k}`)) return json(v);
    return json({ count: 0, results: [] });
  }));
}

describe("branches: close and reopen", () => {
  const rows = { count: 2, results: [{ id: 1, company: 1, code: "IKJ", name: "Ikeja", is_active: true, closed_reason: "" }, { id: 2, company: 1, code: "OLD", name: "Old", is_active: false, closed_reason: "lease ended" }] };
  it("closing needs a reason and posts to the close action", async () => {
    const calls: Call[] = [];
    stub(calls, ["core.branch.manage"], { "/branches/1/close/": { is_active: false }, "/branches/": rows });
    wrap(<BranchesPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Close IKJ" }));
    const group = screen.getByRole("group", { name: "Close IKJ" });
    expect(within(group).getByRole("button", { name: "Close it" })).toBeDisabled();
    await u.type(within(group).getByLabelText("Reason"), "lease ended");
    await u.click(within(group).getByRole("button", { name: "Close it" }));
    await waitFor(() => expect(calls.find((c) => c.m === "POST")).toMatchObject({ url: "/api/v1/branches/1/close/", body: { reason: "lease ended" } }));
  });
  it("a closed branch shows its reason and can be reopened", async () => {
    stub([], ["core.branch.manage"], { "/branches/": rows });
    wrap(<BranchesPage />);
    expect(await screen.findByText(/Closed: lease ended/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reopen OLD" })).toBeInTheDocument();
  });
  it("a viewer sees no close buttons", async () => {
    stub([], ["core.branch.view"], { "/branches/": rows });
    wrap(<BranchesPage />);
    await screen.findByText("Ikeja");
    expect(screen.queryByRole("button", { name: /Close|Reopen/ })).toBeNull();
  });
});

describe("access review", () => {
  const review = { results: [{ user: 5, email: "temp@x.com", full_name: "T", is_active: true, mfa_enabled: false, locked: true, last_seen_at: null,
    roles: [{ assignment: 9, role: "Viewer", branch: null, temporary: true, expires_at: "2026-12-20T10:00:00Z", expired: false, delegated_by: "boss@x.com", reason: "leave" }] }] };
  it("shows temporary access, who lent it, and lets an admin unlock", async () => {
    const calls: Call[] = [];
    stub(calls, ["core.accessreview.view", "core.session.manage"], { "/access-review/": review, "/users/5/unlock/": {} });
    wrap(<AccessReviewPage />);
    expect(await screen.findByText(/until 2026-12-20 10:00/)).toBeInTheDocument();
    expect(screen.getByText(/lent by boss@x.com/)).toBeInTheDocument();
    expect(screen.getByText(/locked/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Unlock temp@x.com" }));
    await waitFor(() => expect(calls.some((c) => c.m === "POST" && c.url === "/api/v1/users/5/unlock/")).toBe(true));
  });
  it("lends a role with an end time and a reason", async () => {
    const calls: Call[] = [];
    stub(calls, ["core.accessreview.view", "core.assignment.delegate"], { "/access-review/": review, "/roles/": { results: [{ id: 2, name: "Viewer", permissions: [] }] }, "/role-assignments/delegate/": { id: 1 } });
    wrap(<AccessReviewPage />);
    const u = userEvent.setup();
    await u.selectOptions(await screen.findByLabelText("Person *"), "5");
    await waitFor(() => expect(screen.getByRole("option", { name: "Viewer" })).toBeInTheDocument());
    await u.selectOptions(screen.getByLabelText("Role *"), "2");
    await u.type(screen.getByLabelText("Ends *"), "2026-12-20T10:00");
    await u.type(screen.getByLabelText("Why *"), "leave cover");
    await u.click(screen.getByRole("button", { name: "Give access" }));
    await waitFor(() => expect(calls.find((c) => c.url.includes("delegate"))?.body).toMatchObject({ user: 5, role: 2, company: 1, reason: "leave cover" }));
  });
  it("hides lending and unlock without the permissions", async () => {
    stub([], ["core.accessreview.view"], { "/access-review/": review });
    wrap(<AccessReviewPage />);
    await screen.findByText("temp@x.com");
    expect(screen.queryByRole("form", { name: "Give temporary access" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Unlock|Sign out/ })).toBeNull();
  });
});

describe("permission matrix", () => {
  it("shows each role against each permission; the wildcard role has all", async () => {
    stub([], ["core.role.view"], { "/roles/": { results: [{ id: 1, name: "Admin", permissions: ["*"] }, { id: 2, name: "Clerk", permissions: ["a.b.view"] }] },
      "/meta/permissions/": { permissions: { "a.b.view": "See b", "a.b.manage": "Edit b" } } });
    wrap(<PermissionMatrixPage />);
    expect(await screen.findByLabelText("Clerk a.b.view")).toHaveTextContent("Yes");
    expect(screen.getByLabelText("Clerk a.b.manage")).toHaveTextContent("–");
    expect(screen.getByLabelText("Admin a.b.manage")).toHaveTextContent("Yes");
  });
});

describe("backups", () => {
  const b = { results: [{ id: 1, file_name: "x.dump", size_bytes: 2048, status: "ok", error: "", created_at: "2026-12-13T01:00:00Z", tested: false, tested_at: null, test_ok: null, test_result: "" }] };
  const r = { results: [{ id: 4, backup: 1, file_name: "x.dump", reason: "lost data", status: "pending", requested_by: "a@x.com", decided_by: null }] };
  it("marks a never-tested backup and warns", async () => {
    stub([], ["core.backup.view"], { "/backups/": b, "/restore-requests/": { results: [] }, "/system/status/": { email_provider_connected: false, sms_provider_connected: false, never_tested: true } });
    wrap(<BackupsPage />);
    expect(await screen.findByText("Never tested")).toBeInTheDocument();
    expect(screen.getByText(/No backup has been test-restored yet/)).toBeInTheDocument();
    expect(screen.getByText(/Email: not connected/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Take a backup/ })).toBeNull();
  });
  it("asks for a restore with a reason; approving is a separate permission", async () => {
    const calls: Call[] = [];
    stub(calls, ["core.backup.view", "core.backup.manage"], { "/backups/1/": {}, "/backups/": b, "/restore-requests/": r, "/system/status/": { never_tested: false } });
    wrap(<BackupsPage />);
    const u = userEvent.setup();
    await u.click(await screen.findByRole("button", { name: "Ask to restore 1" }));
    await u.type(screen.getByLabelText(/Why do you need/), "lost data");
    await u.click(screen.getByRole("button", { name: "Send request" }));
    await waitFor(() => expect(calls.find((c) => c.m === "POST")).toMatchObject({ url: "/api/v1/restore-requests/", body: { backup: 1, reason: "lost data" } }));
    expect(screen.queryByRole("button", { name: "Approve restore 4" })).toBeNull();
  });
  it("an approver can approve a pending request", async () => {
    const calls: Call[] = [];
    stub(calls, ["core.backup.view", "core.backup.approve"], { "/backups/": b, "/restore-requests/4/decide/": {}, "/restore-requests/": r, "/system/status/": { never_tested: false } });
    wrap(<BackupsPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Approve restore 4" }));
    await waitFor(() => expect(calls.find((c) => c.url.includes("decide"))?.body).toEqual({ approve: true }));
  });
});

describe("update prompt", () => {
  it("appears when a new version is waiting and tells it to take over on request", async () => {
    const worker = { postMessage: vi.fn() };
    render(<UpdatePrompt />);
    expect(screen.queryByRole("status")).toBeNull();
    window.dispatchEvent(new CustomEvent("aso-update-ready", { detail: worker }));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Update now" }));
    expect(worker.postMessage).toHaveBeenCalledWith("SKIP_WAITING");
  });
});
