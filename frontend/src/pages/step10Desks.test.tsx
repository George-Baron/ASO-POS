import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import Dashboard from "./Dashboard";
import { ApiKeysPage, DataJobsPage, DocumentLibraryPage, ReleaseCheckPage, ReportBuilderPage, WebhooksPage } from "./step10Desks";

const me = (...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso Stores", base_currency: "NGN", branches: [{ id: 3, name: "Main" }] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
type Call = { key: string; body: any };
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); document.cookie = "csrftoken=; max-age=0"; });
function stub(calls: Call[], perms: string[], routes: Record<string, () => Response>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body && typeof init.body === "string" ? JSON.parse(init.body) : init?.body });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(...perms)));
    for (const [k, v] of Object.entries(routes)) if (key.startsWith(k)) return v();
    if (init?.method && init.method !== "GET") return new Response("{}", { status: 201 });
    return new Response(page([]));
  }));
}
const wrap = (el: React.ReactNode) => render(<MemoryRouter><AuthProvider><Routes><Route path="*" element={el} /></Routes></AuthProvider></MemoryRouter>);

describe("report builder", () => {
  it("runs a report, shows the total and offers downloads", async () => {
    const calls: Call[] = [];
    stub(calls, ["reports.builder.manage"], {
      "GET /api/v1/reports/builder/metrics/": () => new Response(page([{ key: "ledger_revenue", label: "Revenue (ledger)", groupings: ["month", "account"] }])),
      "GET /api/v1/reports/builder/run/": () => new Response(JSON.stringify({ metric: "ledger_revenue", label: "Revenue (ledger)", date_from: "2026-11-01", date_to: "2026-11-20", total: "1500.0000", rows: [{ label: "4000 Sales", value: "1500.0000" }] })),
    });
    wrap(<ReportBuilderPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Measure *"), "ledger_revenue");
    await userEvent.selectOptions(screen.getByLabelText("Group by *"), "account");
    await userEvent.click(screen.getByRole("button", { name: "Run report" }));
    expect(await screen.findByText("4000 Sales")).toBeInTheDocument();
    expect(screen.getAllByText("1500.0000").length).toBeGreaterThan(1);
    expect(screen.getByRole("link", { name: "Download XLSX" }).getAttribute("href")).toContain("format=xlsx");
  });
  it("shows the refusal in words when the measure is not allowed", async () => {
    const calls: Call[] = [];
    stub(calls, ["reports.builder.manage"], {
      "GET /api/v1/reports/builder/metrics/": () => new Response(page([{ key: "payroll_net", label: "Payroll", groupings: ["month"] }])),
      "GET /api/v1/reports/builder/run/": () => new Response(JSON.stringify({ code: "permission_denied", detail: "You may not view payroll figures." }), { status: 403 }),
    });
    wrap(<ReportBuilderPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Measure *"), "payroll_net");
    await userEvent.selectOptions(screen.getByLabelText("Group by *"), "month");
    await userEvent.click(screen.getByRole("button", { name: "Run report" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You may not view payroll figures.");
  });
});

describe("document library", () => {
  it("lists documents, uploads a file and says so when none is chosen", async () => {
    const calls: Call[] = [];
    stub(calls, ["documents.library.view", "documents.library.upload"], { "GET /api/v1/documents/?": () => new Response(page([{ id: 5, title: "Lease", category: "Contracts", version: 2, filename: "lease.pdf", size: 2048, retention_until: null, linked_type: "", linked_id: "" }])) });
    wrap(<DocumentLibraryPage />);
    expect(await screen.findByText("Lease")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download Lease" }).getAttribute("href")).toBe("/api/v1/documents/5/download/");
    await userEvent.type(screen.getByLabelText("Title *"), "Receipt"); await userEvent.type(screen.getByLabelText("Category *"), "Receipts");
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose a file first.");
    await userEvent.upload(screen.getByLabelText(/File \*/), new File(["x"], "r.pdf", { type: "application/pdf" }));
    await userEvent.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/documents/")).toBe(true));
  });
});

describe("integration", () => {
  it("shows a new API key once and lets the user revoke one", async () => {
    const calls: Call[] = [];
    stub(calls, ["integration.apikey.manage", "catalog.product.view"], {
      "GET /api/v1/integration/keys/": () => new Response(page([{ id: 2, name: "Shop sync", prefix: "ak_1234", scopes: ["catalog.product.view"], rate_per_minute: 60, revoked_at: null, last_used_at: null }])),
      "POST /api/v1/integration/keys/": () => new Response(JSON.stringify({ id: 3, secret: "ak_abcd.SECRETVALUE" }), { status: 201 }),
    });
    wrap(<ApiKeysPage />);
    await userEvent.type(await screen.findByLabelText("Name *"), "ERP link"); await userEvent.type(screen.getByLabelText(/Permissions it may use/), "catalog.product.view");
    await userEvent.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByText("ak_abcd.SECRETVALUE")).toBeInTheDocument();
    expect(calls.find((c) => c.key === "POST /api/v1/integration/keys/")?.body.scopes).toEqual(["catalog.product.view"]);
    await userEvent.click(screen.getByRole("button", { name: "Revoke Shop sync" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/integration/keys/2/revoke/")).toBe(true));
  });
  it("shows a webhook secret once and offers to send a failed delivery again", async () => {
    const calls: Call[] = [];
    stub(calls, ["integration.webhook.manage"], {
      "GET /api/v1/integration/deliveries/": () => new Response(page([{ id: 9, event_type: "approval.approved", event_id: "approval.approved:7", status: "failed", attempts: 6, next_attempt_at: "2026-11-20T00:00:00Z", last_error: "Receiver answered 500" }])),
      "POST /api/v1/integration/webhooks/": () => new Response(JSON.stringify({ id: 1, secret: "whsec_TOPSECRET" }), { status: 201 }),
    });
    wrap(<WebhooksPage />);
    await userEvent.type(await screen.findByLabelText("Address (https) *"), "https://hooks.example.com/aso");
    await userEvent.click(screen.getByRole("button", { name: "Add webhook" }));
    expect(await screen.findByText("whsec_TOPSECRET")).toBeInTheDocument();
    expect(await screen.findByText("Receiver answered 500")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send approval.approved:7 again" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /api/v1/integration/deliveries/9/retry/")).toBe(true));
  });
});

describe("import and export", () => {
  it("imports a file and lists the rows with problems", async () => {
    const calls: Call[] = [];
    stub(calls, ["datajobs.import.run", "datajobs.export.run"], {
      "POST /api/v1/datajobs/imports/": () => new Response(JSON.stringify({ id: 4, kind: "customers", filename: "c.csv", total: 3, created: 1, skipped: 1, errors: 1, at: "x" }), { status: 201 }),
      "GET /api/v1/datajobs/imports/4/errors/": () => new Response(page([{ row: 3, code: "value_required", message: "name is empty." }])),
    });
    wrap(<DataJobsPage />);
    await userEvent.upload(await screen.findByLabelText("CSV file *"), new File(["name\nAda"], "c.csv", { type: "text/csv" }));
    await userEvent.click(screen.getByRole("button", { name: "Import file" }));
    expect(await screen.findByText("name is empty.")).toBeInTheDocument();
    expect(screen.getByText(/1 created, 1 already there, 1 with a problem, out of 3 rows/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Export customers" }).getAttribute("href")).toContain("kind=customers");
  });
});

describe("dashboard", () => {
  it("says No data yet instead of showing zero when nothing is behind a tile", async () => {
    const calls: Call[] = [];
    stub(calls, ["reports.sales.view", "reports.stock.view"], {
      "GET /api/v1/reports/dashboard/": () => new Response(JSON.stringify({ has_data: { sales: false, stock: false, ledger: false }, sales: { today: { net_sales: "0", gross_profit: "0", sales: 0 }, month_to_date: { net_sales: "0", gross_profit: "0", sales: 0 }, last_7_days: [] }, stock_value: "0.0000" })),
    });
    wrap(<Dashboard />);
    expect(await screen.findByText(/No data yet. Figures appear after the first sale/)).toBeInTheDocument();
    expect(screen.getByText(/Stock value: no data yet/)).toBeInTheDocument();
    expect(screen.queryByText("Stock at cost")).not.toBeInTheDocument();
  });
});

describe("go-live check", () => {
  it("lists open items and person items without ticking them", async () => {
    const calls: Call[] = [];
    stub(calls, ["reports.release.view"], { "GET /api/v1/reports/release-check/": () => new Response(JSON.stringify({ ok: 1, open: 1, person: 1, ready: false, items: [
      { key: "chart_review", title: "Accountant reviewed the chart", status: "open", detail: "No review recorded." },
      { key: "uat", title: "UAT signed off", status: "person", detail: "Only a person can confirm this." },
      { key: "roles", title: "Roles chosen", status: "ok", detail: "ok" }] })) });
    wrap(<ReleaseCheckPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Check now" }));
    expect(await screen.findByText(/Not ready to go live/)).toBeInTheDocument();
    expect(screen.getByText("Needs a signature")).toBeInTheDocument();
  });
});
