import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { BranchesPage, LocationsPage, WarehousesPage } from "./setupPages";

const me = (perm: string) => ({
  id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: false, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: [{ permission: perm, company_id: 1, branch_id: null }],
  companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});

function mock(routes: Record<string, unknown | { status: number; body: unknown }>) {
  const calls: { key: string; body?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`;
    calls.push({ key, body: init?.body as string | undefined });
    const hit = (routes[key] ?? routes[url]) as { status?: number; body?: unknown } | undefined;
    if (!hit) return new Response(JSON.stringify({ detail: "unmocked " + key }), { status: 404 });
    return new Response(JSON.stringify("body" in hit ? hit.body : hit), { status: hit.status ?? 200 });
  }));
  return calls;
}
const wrap = (ui: React.ReactNode) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });
beforeEach(() => { document.cookie = "csrftoken=t"; });

describe("setup screens with no seed data", () => {
  it("empty branches list tells the owner how to start and lets them create the first branch", async () => {
    const calls = mock({
      "/api/v1/auth/me/": me("core.branch.manage"),
      "GET /api/v1/branches/": { count: 0, results: [] },
      "POST /api/v1/branches/": { status: 201, body: { id: 1 } },
    });
    wrap(<BranchesPage />);
    expect(await screen.findByText(/No branches yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New branch" }));
    const form = screen.getByRole("form", { name: "New branch" });
    await userEvent.selectOptions(within(form).getByLabelText(/Company/), "1");
    await userEvent.type(within(form).getByLabelText(/Code/), "IKJ");
    await userEvent.type(within(form).getByLabelText(/^Name/), "Ikeja");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    const post = calls.find((c) => c.key === "POST /api/v1/branches/");
    expect(JSON.parse(post!.body!)).toEqual({ company: 1, code: "IKJ", name: "Ikeja" });
  });

  it("a viewer without manage permission gets no create or edit controls", async () => {
    mock({ "/api/v1/auth/me/": me("core.branch.view"),
      "GET /api/v1/branches/": { count: 1, results: [{ id: 1, company: 1, code: "IKJ", name: "Ikeja", is_active: true }] } });
    wrap(<BranchesPage />);
    expect(await screen.findByText("Ikeja")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New branch" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit/ })).not.toBeInTheDocument();
  });

  it("server validation errors (duplicate code) are shown, not swallowed", async () => {
    mock({ "/api/v1/auth/me/": me("core.branch.manage"),
      "GET /api/v1/branches/": { count: 0, results: [] },
      "POST /api/v1/branches/": { status: 400, body: { code: ["Branch with this code already exists."] } } });
    wrap(<BranchesPage />);
    await userEvent.click(await screen.findByRole("button", { name: "New branch" }));
    await userEvent.selectOptions(screen.getByLabelText(/Company/), "1");
    await userEvent.type(screen.getByLabelText(/Code/), "IKJ");
    await userEvent.type(screen.getByLabelText(/^Name/), "Ikeja");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
  });

  it("editing patches the record and keeps create-only fields locked", async () => {
    const calls = mock({ "/api/v1/auth/me/": me("core.warehouse.manage"),
      "GET /api/v1/branches/": { count: 1, results: [{ id: 10, code: "IKJ", name: "Ikeja" }] },
      "GET /api/v1/warehouses/": { count: 1, results: [{ id: 5, branch: 10, code: "MAIN", name: "Main", is_active: true }] },
      "PATCH /api/v1/warehouses/5/": { id: 5 } });
    wrap(<WarehousesPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Edit MAIN" }));
    const form = screen.getByRole("form", { name: "Edit warehouse" });
    expect(within(form).getByLabelText(/Branch/)).toBeDisabled();
    await userEvent.clear(within(form).getByLabelText(/^Name/));
    await userEvent.type(within(form).getByLabelText(/^Name/), "Main store");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    const patch = calls.find((c) => c.key === "PATCH /api/v1/warehouses/5/");
    const sent = JSON.parse(patch!.body!);
    expect(sent.name).toBe("Main store");
    expect("branch" in sent).toBe(false);
  });

  it("locations offer the five kinds and a scan barcode", async () => {
    mock({ "/api/v1/auth/me/": me("core.location.manage"),
      "GET /api/v1/locations/": { count: 0, results: [] },
      "GET /api/v1/warehouses/": { count: 1, results: [{ id: 5, code: "MAIN", name: "Main" }] } });
    wrap(<LocationsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "New location" }));
    const kind = screen.getByLabelText(/Kind/);
    expect(within(kind).getAllByRole("option").map((o) => o.textContent)).toEqual(
      expect.arrayContaining(["Zone", "Bin", "Receiving", "Packing", "Dispatch"]));
    expect(screen.getByLabelText(/Barcode/)).toBeInTheDocument();
  });
});

describe("pack sizes", () => {
  it("starts empty with guidance and creates a pack for a product variant", async () => {
    const calls = mock({
      "/api/v1/auth/me/": me("catalog.product.manage"),
      "GET /api/v1/packagings/": { count: 0, results: [] },
      "GET /api/v1/variants/?page_size=200": { count: 1, results: [{ id: 5, sku: "A-1", name: "" }] },
      "POST /api/v1/packagings/": { status: 201, body: { id: 1 } },
    });
    const { PackagingPage } = await import("./inventory");
    wrap(<PackagingPage />);
    expect(await screen.findByText(/No pack sizes yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New pack size" }));
    const form = screen.getByRole("form", { name: "New pack size" });
    await userEvent.selectOptions(within(form).getByLabelText(/Company/), "1");
    await userEvent.selectOptions(await within(form).findByRole("option", { name: "A-1" }).then(() => within(form).getByLabelText(/Product variant/)), "5");
    await userEvent.type(within(form).getByLabelText(/^Name/), "Carton");
    await userEvent.type(within(form).getByLabelText(/^Code/), "CTN");
    await userEvent.type(within(form).getByLabelText(/Units in one pack/), "12");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    const post = calls.find((c) => c.key === "POST /api/v1/packagings/");
    expect(post).toBeTruthy();
    expect(JSON.parse(post!.body!)).toMatchObject({ variant: 5, name: "Carton", code: "CTN", factor: 12, company: 1 });
  });

  it("a person who may not manage products sees the list but no New button", async () => {
    mock({ "/api/v1/auth/me/": me("catalog.product.view"), "GET /api/v1/packagings/": { count: 0, results: [] } });
    const { PackagingPage } = await import("./inventory");
    wrap(<PackagingPage />);
    expect(await screen.findByText(/No pack sizes yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New pack size" })).toBeNull();
  });
});
