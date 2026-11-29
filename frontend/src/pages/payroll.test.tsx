import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { EmployeesPage, PayRunsPage, PayrollRulesPage } from "./payroll";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const run = (status: string, ruleStatus = "reviewed") => ({ id: 5, reference: "PAY-R/00001", period_start: "2026-11-01", period_end: "2026-11-30", rule_set_name: "Rules", rule_set_status: ruleStatus, status,
  total_gross: "125000.0000", total_deductions: "12000.0000", total_tax: "30600.0000", total_net: "82400.0000", total_employer: "6250.0000", reason: "",
  payslips: [{ id: 1, employee_code: "E1", employee_name: "Ada Test", basic: "100000", gross: "125000.0000", deductions: "12000.0000", tax: "30600.0000", net: "82400.0000", employer_cost: "6250.0000",
    lines: [{ kind: "earning", code: "BASIC", name: "Basic pay", amount: "100000.0000" }] }] });
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider>{el}</AuthProvider></MemoryRouter>);

function stub(calls: { key: string; body: any }[], perms: string[], runs: unknown[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ key: `${(init?.method ?? "GET").toUpperCase()} ${url}`, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    if (init?.method === "POST" || init?.method === "PATCH") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/payroll/employees/")) return new Response(page([{ id: 2, branch: 1, code: "E1", full_name: "Ada Test", department: "Ops", job_title: "", start_date: "2025-01-01", end_date: null, monthly_basic: "100000.0000", is_active: true, component_amounts: {} }]));
    if (url.startsWith("/api/v1/payroll/rule-sets/")) return new Response(page([
      { id: 8, name: "Draft rules", valid_from: "2026-01-01", valid_to: null, status: "draft", source_note: "from the accountant", reviewed_by_name: "", annual_fixed_relief: "0", annual_relief_percent: "0",
        components: [{ id: 1, code: "P", name: "Pension", kind: "deduction", calc: "percent_of_basic", rate: "8.0000", amount: "0" }], bands: [{ id: 1, lower: "0", upper: "100000", rate: "5.0000" }] },
      { id: 9, name: "Signed rules", valid_from: "2025-01-01", valid_to: "2025-12-31", status: "reviewed", source_note: "", reviewed_by_name: "Bola", annual_fixed_relief: "0", annual_relief_percent: "0", components: [], bands: [] }]));
    if (url.startsWith("/api/v1/payroll/runs/")) return new Response(page(runs));
    return new Response(page([]));
  }));
}

it("lists employees with their basic pay", async () => {
  stub([], ["payroll.employee.view"]);
  wrap(<EmployeesPage />);
  await screen.findByText(/Ada Test/);
  expect(screen.getByText(/100,000/)).toBeInTheDocument();
});

it("offers review only on draft rule sets and only to reviewers", async () => {
  stub([], ["payroll.rules.view", "payroll.rules.review"]);
  wrap(<PayrollRulesPage />);
  await screen.findByText("Draft rules");
  expect(screen.getByRole("button", { name: "Review Draft rules" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Review Signed rules" })).toBeNull();
  expect(screen.getByText("by Bola")).toBeInTheDocument();
});

it("shows a calculated run and offers approval, but warns when the rules are unreviewed", async () => {
  stub([], ["payroll.run.view", "payroll.run.approve"], [run("calculated", "draft")]);
  const u = userEvent.setup();
  wrap(<PayRunsPage />);
  await u.click(await screen.findByRole("button", { name: "Open PAY-R/00001" }));
  expect(screen.getByText(/have not been reviewed yet/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Post to ledger" })).toBeNull();
});

it("posts an approved run only for people allowed to post", async () => {
  const calls: { key: string; body: any }[] = [];
  stub(calls, ["payroll.run.view", "payroll.run.post"], [run("approved")]);
  const u = userEvent.setup();
  wrap(<PayRunsPage />);
  await u.click(await screen.findByRole("button", { name: "Open PAY-R/00001" }));
  await u.click(screen.getByRole("button", { name: "Post to ledger" }));
  expect(calls.some((c) => c.key === "POST /api/v1/payroll/runs/5/post/")).toBe(true);
});
