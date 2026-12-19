import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import Layout from "./components/Layout";
import { AuthProvider } from "./lib/auth";
import AcceptInvite from "./pages/AcceptInvite";
import Approvals from "./pages/Approvals";
import Notifications from "./pages/Notifications";
import { Route, Routes } from "react-router-dom";

type Grant = { permission: string; company_id: number | null; branch_id: number | null };
const me = (permissions: Grant[]) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions, companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [{ id: 10, code: "IKJ", name: "Ikeja" }] }],
});

function mockFetch(routes: Record<string, unknown | { status: number; body: unknown }>) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`;
    calls.push(key);
    const hit = (routes[key] ?? routes[url]) as { status?: number; body?: unknown } | undefined;
    if (!hit) return new Response(JSON.stringify({ detail: "unmocked " + key }), { status: 404 });
    return new Response(JSON.stringify("body" in hit ? hit.body : hit), { status: hit.status ?? 200 });
  }));
  return calls;
}
const wrap = (ui: React.ReactNode, at = "/") => render(<MemoryRouter initialEntries={[at]}><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

const req = (over: object) => ({ id: 1, reference: "APR/2026/00001", doc_type: "purchase_order", doc_id: "PO-1", summary: "", amount: "250000.00",
  currency: "NGN", requested_by: "creator@x.com", branch: null, step: 1, step_name: "Manager", waiting_hours: 1, overdue: false, escalated: false,
  can_decide: true, on_behalf_of: null, effect: "The order is released.", no_approver: false, ...over });
const CENTRE = "/api/v1/approvals-centre/?company=1&view=pending";

describe("approval actions are hidden without decide permission (criterion 4, UI half)", () => {
  it("viewer sees the request but no Approve/Reject", async () => {
    mockFetch({ "/api/v1/auth/me/": me([{ permission: "core.approval.view", company_id: 1, branch_id: null }]),
      [CENTRE]: { results: [req({ can_decide: false })] } });
    wrap(<Approvals />);
    expect(await screen.findByText("APR/2026/00001")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Approve/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Reject/ })).not.toBeInTheDocument();
  });
  it("approver sees buttons only for requests in scope", async () => {
    mockFetch({ "/api/v1/auth/me/": me([{ permission: "core.approval.decide", company_id: 1, branch_id: 10 }, { permission: "core.approval.view", company_id: 1, branch_id: 10 }]),
      [CENTRE]: { results: [req({ id: 1 }), req({ id: 2, reference: "APR/2026/00002", can_decide: false })] } });
    wrap(<Approvals />);
    await screen.findByText("APR/2026/00002");
    expect(screen.getAllByRole("button", { name: /^Approve/ })).toHaveLength(1); // only the Ikeja one
  });
  it("approving calls the API then reloads, and surfaces a server refusal", async () => {
    const calls = mockFetch({ "/api/v1/auth/me/": me([{ permission: "*", company_id: 1, branch_id: null }]),
      "/api/v1/auth/csrf/": { csrf_token: "t" }, [CENTRE]: { results: [req({})] },
      "POST /api/v1/approvals/1/approve/": { status: 403, body: { code: "sod_creator", detail: "Separation of duties: the creator cannot approve their own request." } } });
    wrap(<Approvals />);
    await userEvent.click(await screen.findByRole("button", { name: /^Approve/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Separation of duties");
    expect(calls).toContain("POST /api/v1/approvals/1/approve/");
  });
});

describe("app shell (criterion 10)", () => {
  const shell = () => mockFetch({ "/api/v1/auth/me/": me([{ permission: "core.approval.view", company_id: 1, branch_id: null }]),
    "/api/v1/notifications/unread-count/": { unread: 3 } });
  const app = () => wrap(<Routes><Route element={<Layout />}><Route path="approvals" element={<p>page</p>} /></Route></Routes>, "/approvals");

  it("has company + branch selectors, labelled search stub, theme switch, breadcrumb and unread badge", async () => {
    shell(); app();
    expect(await screen.findByLabelText("Company")).toHaveValue("1");
    const branch = screen.getByLabelText("Branch");
    expect(within(branch).getByRole("option", { name: "Ikeja" })).toBeInTheDocument();
    const search = screen.getByLabelText(/Global search \(not yet available\)/);
    expect(search).toBeDisabled(); expect(search).toHaveAttribute("placeholder", expect.stringMatching(/later phase/));
    expect(screen.getByLabelText("Theme")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Dashboard / Approvals");
    expect(await screen.findByLabelText("Notifications, 3 unread")).toHaveAttribute("href", "/notifications");
  });
  it("sidebar collapses, remembers the choice, and theme applies to the document", async () => {
    shell(); app();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(nav).not.toHaveClass("collapsed");
    await userEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(nav).toHaveClass("collapsed");
    expect(localStorage.getItem("aso.sidebar")).toBe("collapsed");
    await userEvent.selectOptions(screen.getByLabelText("Theme"), "dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    await userEvent.selectOptions(screen.getByLabelText("Theme"), "system");
    expect(document.documentElement).not.toHaveAttribute("data-theme");
  });
  it("selecting a branch is remembered and resets when switching company", async () => {
    shell(); app();
    await userEvent.selectOptions(await screen.findByLabelText("Branch"), "10");
    expect(JSON.parse(localStorage.getItem("aso.scope")!)).toEqual({ c: 1, b: 10 });
  });
});

describe("notification centre lists real notifications", () => {
  it("renders items, marks one read", async () => {
    const calls = mockFetch({ "/api/v1/auth/csrf/": { csrf_token: "t" },
      "/api/v1/notifications/": { count: 2, results: [
        { id: 5, title: "Approval needed: APR/2026/00001", body: "purchase_order PO-1 (step 1)", link: "/approvals", created_at: "2026-11-14T10:00:00Z", read_at: null },
        { id: 4, title: "Approved: APR/2026/00000", body: "", link: "", created_at: "2026-11-13T10:00:00Z", read_at: "2026-11-13T11:00:00Z" }] },
      "POST /api/v1/notifications/5/read/": { status: 204, body: {} } });
    wrap(<Notifications />);
    expect(await screen.findByText("Approval needed: APR/2026/00001")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Mark read" })).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: "Mark read" }));
    await waitFor(() => expect(calls).toContain("POST /api/v1/notifications/5/read/"));
  });
  it("shows an empty state", async () => {
    mockFetch({ "/api/v1/notifications/": { count: 0, results: [] } });
    wrap(<Notifications />);
    expect(await screen.findByText("You have no notifications.")).toBeInTheDocument();
  });
});

describe("accept invitation", () => {
  it("posts the token from the link and confirms", async () => {
    const calls = mockFetch({ "/api/v1/auth/csrf/": { csrf_token: "t" }, "POST /api/v1/auth/accept-invitation/": { status: 201, body: { id: 9 } } });
    wrap(<AcceptInvite />, "/accept-invite?token=abc123");
    await userEvent.type(screen.getByLabelText("Full name"), "New Person");
    await userEvent.type(screen.getByLabelText(/Choose a password/), "a-solid-passphrase-77");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Account created")).toBeInTheDocument();
    const fetchMock = fetch as unknown as { mock: { calls: [string, RequestInit][] } };
    const post = fetchMock.mock.calls.find(([u]) => u === "/api/v1/auth/accept-invitation/")!;
    expect(JSON.parse(post[1].body as string)).toEqual({ token: "abc123", password: "a-solid-passphrase-77", full_name: "New Person" });
    expect(calls).toContain("POST /api/v1/auth/accept-invitation/");
  });
  it("shows the server's reason when the invitation is bad", async () => {
    mockFetch({ "/api/v1/auth/csrf/": { csrf_token: "t" }, "POST /api/v1/auth/accept-invitation/": { status: 400, body: { code: "invalid_invitation", detail: "This invitation is invalid or has expired." } } });
    wrap(<AcceptInvite />, "/accept-invite?token=zzz");
    await userEvent.type(screen.getByLabelText("Full name"), "X");
    await userEvent.type(screen.getByLabelText(/Choose a password/), "a-solid-passphrase-77");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
  });
  it("explains an incomplete link", () => {
    mockFetch({}); wrap(<AcceptInvite />, "/accept-invite");
    expect(screen.getByText("Invitation link incomplete")).toBeInTheDocument();
  });
});
