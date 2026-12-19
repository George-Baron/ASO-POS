import { render, screen } from "@testing-library/react";
import axe from "axe-core";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import Dashboard from "./Dashboard";
import { ApiKeysPage, DataJobsPage, DocumentLibraryPage, ReportBuilderPage, WebhooksPage } from "./step10Desks";
import { InspectionPlansPage } from "./qualityDesk";
import { WorkOrdersPage } from "./maintenanceDesk";
import { DirectoryPage, LeavePage } from "./hrDesk";
import { ExpensesPage, TaxRulesPage } from "./financeDesk";
import { LeadsPage } from "./salesDesk";

// Automated accessibility rules (labels, names, roles, table structure, ARIA use). Colour contrast needs real rendering, so it is not checked here.
const ALL = ["*"];
const me = { id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: ALL.map(() => null).length ? [] : [], companies: [{ id: 1, code: "A", name: "Aso Stores", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] };
const PERMS = ["reports.builder.manage", "documents.library.view", "documents.library.upload", "documents.retention.manage", "integration.apikey.manage", "integration.webhook.manage", "integration.log.view",
  "datajobs.import.run", "datajobs.export.run", "quality.plan.manage", "quality.inspection.view", "maintenance.workorder.manage", "maintenance.asset.view", "hr.employee.view", "hr.leave.view",
  "hr.leave.manage", "accounting.expense.view", "accounting.expense.create", "accounting.taxrule.view", "accounting.taxrule.manage", "sales.lead.view", "sales.lead.manage", "reports.sales.view", "reports.stock.view"];
const full = { ...me, permissions: PERMS.map((permission) => ({ permission, company_id: 1, branch_id: null })) };
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(full));
    if (url.includes("/reports/builder/metrics/")) return new Response(JSON.stringify({ count: 1, results: [{ key: "ledger_revenue", label: "Revenue (ledger)", groupings: ["month"] }] }));
    if (url.includes("/documents/?")) return new Response(JSON.stringify({ count: 1, results: [{ id: 5, title: "Lease", category: "Contracts", version: 1, filename: "lease.pdf", size: 10, retention_until: null, linked_type: "", linked_id: "" }] }));
    if (url.includes("/integration/keys/")) return new Response(JSON.stringify({ count: 1, results: [{ id: 2, name: "Sync", prefix: "ak_1", scopes: ["catalog.product.view"], rate_per_minute: 60, revoked_at: null, last_used_at: null }] }));
    return new Response(JSON.stringify({ count: 0, results: [] }));
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

const SCREENS: [string, React.ReactNode, string][] = [
  ["Dashboard", <Dashboard />, "Welcome"], ["Report builder", <ReportBuilderPage />, "Report builder"], ["Document library", <DocumentLibraryPage />, "Document library"],
  ["API keys", <ApiKeysPage />, "API keys"], ["Webhooks", <WebhooksPage />, "Webhooks"], ["Import and export", <DataJobsPage />, "Import and export"],
  ["Inspection plans", <InspectionPlansPage />, "Inspection plans"], ["Work orders", <WorkOrdersPage />, "Maintenance work orders"], ["Directory", <DirectoryPage />, "Staff directory"],
  ["Leave", <LeavePage />, "Leave"], ["Expenses", <ExpensesPage />, "Expenses"], ["Tax rules", <TaxRulesPage />, "Tax rules"], ["Leads", <LeadsPage />, "Leads"],
];

describe("accessibility (automated rules)", () => {
  it.each(SCREENS)("%s has no automated accessibility violations", async (_n, el, heading) => {
    const { container } = render(<MemoryRouter><AuthProvider><Routes><Route path="*" element={el} /></Routes></AuthProvider></MemoryRouter>);
    await screen.findByRole("heading", { name: new RegExp(heading, "i") }, { timeout: 3000 });
    const res = await axe.run(container, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } });
    expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });
});
