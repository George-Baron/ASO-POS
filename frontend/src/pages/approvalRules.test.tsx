import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import ApprovalRulesPage from "./approvalRules";

const me = { id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: ["core.approvalpolicy.view", "core.approvalpolicy.manage"].map((permission) => ({ permission, company_id: 1, branch_id: null })),
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] };

it("quick start adds one rule per document type, strict by default, and the self-approve box is explicit", async () => {
  document.cookie = "csrftoken=t";
  const posts: any[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me));
    if (url.startsWith("/api/v1/roles/")) return new Response(JSON.stringify({ count: 1, results: [{ id: 7, name: "Owner" }] }));
    if (url.startsWith("/api/v1/approval-policies/") && init?.method === "POST") { posts.push(JSON.parse(String(init.body))); return new Response("{}", { status: 201 }); }
    if (url.startsWith("/api/v1/approval-policies/")) return new Response(JSON.stringify({ count: 0, results: [] }));
    return new Response("{}", { status: 404 });
  }));
  render(<MemoryRouter><AuthProvider><ApprovalRulesPage /></AuthProvider></MemoryRouter>);
  const user = userEvent.setup();
  expect(await screen.findByText(/No active rule yet for/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("Approving role *", { selector: "#q-role" }), "7");
  await user.click(screen.getByRole("button", { name: "Add rules" }));
  expect(await screen.findByText(/Rules added for every document type/)).toBeInTheDocument();
  expect(posts.map((p) => p.doc_type).sort()).toEqual(["price_list", "purchase_order", "sale_return", "stock_adjustment"]);
  expect(posts.every((p) => p.creator_cannot_approve === true && p.poster_cannot_approve === true && p.steps[0].approver_role === 7)).toBe(true);
  vi.unstubAllGlobals();
});

it("quick start with a second role makes two levels around an amount the person chooses", async () => {
  document.cookie = "csrftoken=t";
  const posts: any[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me));
    if (url.startsWith("/api/v1/roles/")) return new Response(JSON.stringify({ count: 2, results: [{ id: 7, name: "Branch Manager" }, { id: 8, name: "Finance Manager" }] }));
    if (url.startsWith("/api/v1/approval-policies/") && init?.method === "POST") { posts.push(JSON.parse(String(init.body))); return new Response("{}", { status: 201 }); }
    if (url.startsWith("/api/v1/approval-policies/")) return new Response(JSON.stringify({ count: 0, results: [] }));
    return new Response("{}", { status: 404 });
  }));
  render(<MemoryRouter><AuthProvider><ApprovalRulesPage /></AuthProvider></MemoryRouter>);
  const user = userEvent.setup();
  await screen.findByText(/No active rule yet for/);
  await user.selectOptions(screen.getByLabelText("Approving role *", { selector: "#q-role" }), "7");
  await user.selectOptions(screen.getByLabelText(/Second approving role/), "8");
  expect(screen.getByRole("button", { name: "Add rules" })).toBeDisabled(); // no limit yet, and none is assumed
  await user.type(screen.getByLabelText(/Amount from which/), "50000");
  await user.click(screen.getByRole("button", { name: "Add rules" }));
  expect(await screen.findByText(/Rules added for every document type/)).toBeInTheDocument();
  const sale = posts.filter((p) => p.doc_type === "sale_return");
  expect(sale).toHaveLength(2);
  expect(sale[0]).toMatchObject({ min_amount: "0", max_amount: "50000" });
  expect(sale[0].steps.map((s: any) => s.approver_role)).toEqual([7]);
  expect(sale[1]).toMatchObject({ min_amount: "50000", max_amount: null });
  expect(sale[1].steps.map((s: any) => s.approver_role)).toEqual([7, 8]);
  vi.unstubAllGlobals();
});
