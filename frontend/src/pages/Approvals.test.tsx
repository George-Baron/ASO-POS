import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import Approvals from "./Approvals";

const perms = (...p: string[]) => p.map((permission) => ({ permission, company_id: 1, branch_id: null }));
const me = (...p: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms(...p), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const row = (o: object = {}) => ({ id: 5, reference: "APR-1", doc_type: "sale_return", doc_id: "9", summary: "Return RET-9", amount: "1500.0000", currency: "NGN",
  requested_by: "cashier@x.com", branch: null, step: 1, step_name: "Manager", waiting_hours: 30, overdue: true, escalated: true, can_decide: true,
  on_behalf_of: null, effect: "Refund is released and stock goes back.", no_approver: false, ...o });

function stub(who: object, rows: object[], calls: string[]) {
  document.cookie = "csrftoken=t";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(who));
    if (url.startsWith("/api/v1/approvals-centre/")) return new Response(JSON.stringify({ results: rows }));
    if (url.startsWith("/api/v1/workflow/history/")) return new Response(JSON.stringify({ results: [{ id: 1, from: "draft", to: "submitted", by: null, reason: "", at: "2026-11-20T10:00:00Z" }] }));
    if (url.startsWith("/api/v1/approval-delegations/")) return new Response(JSON.stringify({ results: [] }));
    if (url.startsWith("/api/v1/users/")) return new Response(JSON.stringify({ count: 0, results: [] }));
    return new Response("{}", { status: init?.method && init.method !== "GET" ? 200 : 404 });
  }));
}

it("shows amount, requester, what changes if approved, overdue and escalated flags, and lets a decider approve", async () => {
  const calls: string[] = [];
  stub(me("core.approval.view", "core.approval.decide"), [row()], calls);
  render(<MemoryRouter><AuthProvider><Approvals /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText("Refund is released and stock goes back.")).toBeInTheDocument();
  expect(screen.getByText("cashier@x.com")).toBeInTheDocument();
  expect(screen.getAllByText("Overdue")).toHaveLength(2); // the tab and the flag
  expect(screen.getByText("Escalated")).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("button", { name: "Approve APR-1" }));
  expect(calls).toContain("POST /api/v1/approvals/5/approve/");
  vi.unstubAllGlobals();
});

it("a person who cannot decide sees no approve or reject buttons", async () => {
  stub(me("core.approval.view"), [row({ can_decide: false })], []);
  render(<MemoryRouter><AuthProvider><Approvals /></AuthProvider></MemoryRouter>);
  await screen.findByText("APR-1");
  expect(screen.queryByRole("button", { name: /Approve APR-1/ })).toBeNull();
  expect(screen.queryByText("Delegate my approvals")).toBeNull();
  vi.unstubAllGlobals();
});

it("warns when no one can approve, asks the delegated view, and shows who acted in the history", async () => {
  const calls: string[] = [];
  stub(me("core.approval.view", "core.approval.decide"), [row({ no_approver: true, on_behalf_of: "boss@x.com" })], calls);
  render(<MemoryRouter><AuthProvider><Approvals /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText(/No one can approve this step/)).toBeInTheDocument();
  expect(screen.getByText("On behalf of boss@x.com")).toBeInTheDocument();
  const user = userEvent.setup();
  await user.click(screen.getByRole("tab", { name: "Delegated to me" }));
  expect(calls.some((c) => c.includes("view=delegated"))).toBe(true);
  await user.click(screen.getByRole("button", { name: "History of APR-1" }));
  expect(await screen.findByText("not recorded")).toBeInTheDocument();
  vi.unstubAllGlobals();
});

it("the company manager can set the escalation time; empty means off", async () => {
  const calls: string[] = [];
  stub(me("core.approval.view", "core.company.manage"), [], calls);
  render(<MemoryRouter><AuthProvider><Approvals /></AuthProvider></MemoryRouter>);
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Hours a step may wait"), "24");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(calls).toContain("PATCH /api/v1/companies/1/");
  vi.unstubAllGlobals();
});
