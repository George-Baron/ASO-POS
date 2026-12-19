import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { InspectionPlansPage, InspectionsPage, NonConformancesPage } from "./qualityDesk";
import { SupplierProfilesPage } from "./supplierDesk";
import { WorkOrdersPage } from "./maintenanceDesk";
import { MrpPage, RoutesPage } from "./mfgDesk";
import { AppraisalsPage, DirectoryPage, LeavePage } from "./hrDesk";
import { PayslipPrintPage } from "./printDocs";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso Stores", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
type Call = { key: string; body: any };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });
function stub(calls: Call[], perms: string[], routes: Record<string, () => Response>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    for (const [k, v] of Object.entries(routes)) if (key.startsWith(k)) return v();
    if (init?.method && init.method !== "GET") return new Response("{}", { status: 201 });
    return new Response(page([]));
  }));
}
const wrap = (el: React.ReactNode, at = "/") => render(<MemoryRouter initialEntries={[at]}><AuthProvider><Routes><Route path="*" element={el} /><Route path="/pay-runs/:runId/payslips/:slipId/print" element={el} /></Routes></AuthProvider></MemoryRouter>);

describe("quality", () => {
  it("saves a plan with a measured check and a pass or fail check", async () => {
    const calls: Call[] = []; stub(calls, ["quality.plan.manage", "quality.inspection.view"], {});
    wrap(<InspectionPlansPage />);
    await userEvent.type(await screen.findByLabelText("Code *"), "RM1"); await userEvent.type(screen.getByLabelText("Name *"), "Raw check");
    await userEvent.type(screen.getByLabelText("Checks, one per line *"), "Packaging intact{enter}Moisture % | | 12");
    await userEvent.click(screen.getByRole("button", { name: "Save plan" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/quality/plans/")?.body.criteria).toEqual([{ name: "Packaging intact", kind: "pass_fail" }, { name: "Moisture %", kind: "measure", min: null, max: "12" }]));
  });
  it("records an inspection result and shows the hold a failure placed", async () => {
    const calls: Call[] = [];
    stub(calls, ["quality.inspection.record", "quality.inspection.view"], {
      "GET /api/v1/quality/plans/": () => new Response(page([{ id: 1, code: "RM1", name: "Raw", criteria: [{ name: "Packaging intact", kind: "pass_fail" }], is_active: true }])),
      "GET /api/v1/quality/inspections/": () => new Response(page([{ id: 5, reference: "INS-1", plan: 1, variant: 2, quantity: "10", status: "open", hold_ref: "", source_id: "" }, { id: 6, reference: "INS-2", plan: 1, variant: 2, quantity: "4", status: "failed", hold_ref: "HLD-9", source_id: "" }])),
    });
    wrap(<InspectionsPage />);
    expect(await screen.findByText(/on hold HLD-9/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Packaging intact"), "fail");
    await userEvent.click(screen.getByRole("button", { name: "Record result" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/quality/inspections/5/result/")?.body).toEqual({ results: { "Packaging intact": "fail" } }));
  });
  it("does not offer the person who did an action the chance to verify it", async () => {
    stub([], ["quality.capa.verify", "quality.capa.manage", "quality.inspection.view"], {
      "GET /api/v1/quality/ncrs/": () => new Response(page([{ id: 1, reference: "NCR-1", description: "Seal leak", severity: "major", status: "open", disposition: "", hold_ref: "", actions: [{ id: 9, description: "Change seal", owner_name: "", status: "done", done_by: 1 }] }])),
    });
    wrap(<NonConformancesPage />);
    expect(await screen.findByText("Waiting for someone else to verify")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Verify/ })).toBeNull();
  });
});

describe("suppliers", () => {
  it("shows 'No data yet' for scores a supplier has no history for and hides approve from the submitter", async () => {
    stub([], ["suppliers.profile.view", "suppliers.profile.approve", "suppliers.profile.manage"], {
      "GET /api/v1/suppliers/profiles/?": () => new Response(page([{ id: 1, supplier: 4, supplier_name: "Acme", status: "submitted", tax_id: "", submitted_by: 1, suspended_reason: "" }])),
      "GET /api/v1/suppliers/profiles/1/": () => new Response(JSON.stringify({ id: 1, supplier: 4, supplier_name: "Acme", status: "submitted", tax_id: "", submitted_by: 1, suspended_reason: "", documents: [], contracts: [] })),
      "GET /api/v1/suppliers/scorecard/": () => new Response(JSON.stringify({ on_time_rate: null, fill_rate: null, quality_pass_rate: null, overall: null, receipts_with_due_date: 0, inspections: 0 })),
    });
    wrap(<SupplierProfilesPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Open Acme" }));
    expect((await screen.findAllByText("No data yet")).length).toBe(4);
    expect(screen.getByText("Waiting for someone else to approve")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve supplier" })).toBeNull();
  });
});

describe("maintenance and manufacturing", () => {
  it("creates a work order on an asset", async () => {
    const calls: Call[] = [];
    stub(calls, ["maintenance.asset.view", "maintenance.workorder.manage"], { "GET /api/v1/accounting/assets/": () => new Response(page([{ id: 7, code: "GEN1", name: "Generator", status: "active" }])) });
    wrap(<WorkOrdersPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Asset *"), "7"); await userEvent.type(screen.getByLabelText("What needs doing *"), "Replace belt");
    await userEvent.click(screen.getByRole("button", { name: "Create work order" }));
    await waitFor(() => expect(calls.find((c) => c.key === "POST /api/v1/maintenance/work-orders/")?.body).toEqual({ company: 1, asset: 7, description: "Replace belt" }));
  });
  it("prices a route from the server's figure and does not add anything up itself", async () => {
    stub([], ["manufacturing.bom.view", "manufacturing.route.manage"], {
      "GET /api/v1/manufacturing/boms/?": () => new Response(page([{ id: 3, code: "REC1", name: "Finished", version: 2, is_active: true }])),
      "GET /api/v1/manufacturing/boms/3/route/": () => new Response(JSON.stringify({ steps: [] })),
      "GET /api/v1/manufacturing/boms/3/costing/": () => new Response(JSON.stringify({ conversion_cost: "800.0000", total_hours: "1.5000", steps: [] })),
    });
    wrap(<RoutesPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Recipe"), "3");
    await userEvent.click(await screen.findByRole("button", { name: "Work out cost" }));
    expect(await screen.findByText(/800/)).toBeInTheDocument();
  });
  it("shows which materials are short and that no order was placed", async () => {
    stub([], ["planning.mrp.run"], { "GET /api/v1/planning/mrp/": () => new Response(page([{ id: 1, reference: "MRP-1", requisition: 12, created_at: "", lines: [{ variant: 1, sku: "FLOUR", required: "400.0000", available: "100.0000", incoming: "0.0000", shortage: "300.0000" }] }])) });
    wrap(<MrpPage />);
    expect(await screen.findByText(/Purchase request #12 was created/)).toBeInTheDocument();
    expect(screen.getByText("300")).toBeInTheDocument();
  });
});

describe("HR", () => {
  it("shows the directory without pay columns", async () => {
    stub([], ["hr.directory.view"], { "GET /api/v1/hr/directory/": () => new Response(page([{ id: 1, code: "E1", full_name: "Ada Test", department: "Sales", job_title: "Clerk", phone: "080", start_date: "2026-01-01", is_active: true }])) });
    wrap(<DirectoryPage />);
    expect(await screen.findByText("Ada Test")).toBeInTheDocument();
    expect(screen.queryAllByRole("columnheader").map((h) => h.textContent).join(" ")).not.toMatch(/basic|salary|bank|pay/i);
  });
  it("asks for leave and shows the server's refusal in plain words", async () => {
    const calls: Call[] = [];
    stub(calls, ["hr.leave.request", "hr.directory.view"], {
      "GET /api/v1/hr/directory/": () => new Response(page([{ id: 1, code: "E1", full_name: "Ada Test", department: "", job_title: "", phone: "", start_date: "2026-01-01", is_active: true }])),
      "GET /api/v1/hr/leave-types/": () => new Response(page([{ id: 2, name: "Annual leave", days_per_year: "10.00", is_active: true }])),
      "POST /api/v1/hr/leave-requests/": () => new Response(JSON.stringify({ detail: "Only 2.00 days of Annual leave are left this year.", code: "leave_balance_exceeded" }), { status: 409 }),
    });
    wrap(<LeavePage />);
    await userEvent.selectOptions(await screen.findByLabelText("Employee *"), "1"); await userEvent.selectOptions(screen.getByLabelText("Leave type *"), "2");
    await userEvent.click(screen.getByRole("button", { name: "Ask for leave" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/left this year/);
    expect(calls.find((c) => c.key === "POST /api/v1/hr/leave-requests/")?.body).toMatchObject({ employee: 1, leave_type: 2, days: "1" });
  });
  it("lets only the reviewer write a draft appraisal", async () => {
    stub([], ["hr.appraisal.manage", "hr.directory.view"], { "GET /api/v1/hr/appraisals/": () => new Response(page([{ id: 1, employee_name: "Ada Test", period_label: "2026 H1", rating: null, strengths: "", improvements: "", status: "draft", reviewer: 99 }])) });
    wrap(<AppraisalsPage />);
    expect(await screen.findByText(/Rating: not yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit appraisal" })).toBeNull();
  });
});

describe("payslip print", () => {
  it("prints the saved figures on the A4 layout and hides employer cost", async () => {
    stub([], ["payroll.run.view"], { "GET /api/v1/payroll/runs/4/": () => new Response(JSON.stringify({ reference: "PR-4", period_start: "2026-11-01", period_end: "2026-11-30", status: "posted", rule_set_name: "R", payslips: [{ id: 8, employee_code: "E1", employee_name: "Ada Test", basic: "200000.0000", gross: "250000.0000", deductions: "20000.0000", tax: "30000.0000", net: "200000.0000", lines: [{ kind: "earning", code: "BASIC", name: "Basic pay", amount: "200000.0000" }, { kind: "earning", code: "HOUSING", name: "Housing", amount: "50000.0000" }, { kind: "deduction", code: "PEN", name: "Pension", amount: "20000.0000" }, { kind: "tax", code: "PAYE", name: "Income tax", amount: "30000.0000" }, { kind: "employer", code: "EMP", name: "Employer pension", amount: "9999.0000" }] }] })) });
    const { container } = wrap(<PayslipPrintPage />, "/pay-runs/4/payslips/8/print");
    expect(await screen.findByLabelText("Payslip")).toBeInTheDocument();
    expect(container.querySelector(".print-doc")).not.toBeNull();
    expect(screen.getByText(/Net pay: .*200,000/)).toBeInTheDocument();
    expect(screen.queryByText("Employer pension")).toBeNull();
    expect(screen.queryByText(/not been posted/)).toBeNull();
  });
});
