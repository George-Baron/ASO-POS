import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../lib/auth";
import { RolesPage, UsersPage } from "./usersRoles";

const me = (admin: boolean, ...perms: string[]) => ({ id: 1, email: "u@x.com", full_name: "Ada", is_platform_admin: admin, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: perms.map((permission) => ({ permission, company_id: 1, branch_id: null })), companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }] });
const page = (rows: unknown[]) => JSON.stringify({ count: rows.length, results: rows });
const wrap = (ui: React.ReactElement) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
beforeEach(() => { document.cookie = "csrftoken=t"; });
afterEach(() => { vi.unstubAllGlobals(); document.cookie = "csrftoken=; max-age=0"; });

it("users: invite sends the chosen role and branch and shows the local link; deactivate says sessions end", async () => {
  const calls: { key: string; body: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(false, "core.user.view", "core.user.invite", "core.user.manage", "core.assignment.manage")));
    if (url.startsWith("/api/v1/users/?")) return new Response(page([{ id: 5, email: "c@x.com", full_name: "Chi", is_active: true, mfa_enabled: false }]));
    if (url.startsWith("/api/v1/roles/")) return new Response(page([{ id: 2, name: "Cashier", description: "", permissions: ["sales.sale.create"], requires_mfa: false, is_system: true }]));
    if (url.startsWith("/api/v1/role-assignments/")) return new Response(page([{ id: 9, user: 5, role: 2, company: 1, branch: 3 }]));
    if (url.startsWith("/api/v1/branches/")) return new Response(page([{ id: 3, code: "IKJ", name: "Ikeja" }]));
    if (url === "/api/v1/invitations/" && init?.method === "POST") return new Response(JSON.stringify({ id: 1, accept_link: "http://localhost:5173/accept-invite?token=abc" }), { status: 201 });
    if (url.startsWith("/api/v1/invitations/")) return new Response(page([]));
    if (url === "/api/v1/users/5/" && init?.method === "PATCH") return new Response("{}");
    return new Response("{}", { status: 404 });
  }));
  wrap(<UsersPage />);
  const user = userEvent.setup();
  expect(await screen.findByText(/Cashier · Ikeja/)).toBeInTheDocument();
  await screen.findAllByRole("option", { name: "Cashier" });
  await user.type(screen.getByLabelText("Email *"), "new@x.com");
  await user.selectOptions(screen.getByLabelText("Role *", { selector: "#i-role" }), "2");
  await user.selectOptions(screen.getByLabelText("Branch", { selector: "#i-branch" }), "3");
  await user.click(screen.getByRole("button", { name: "Send invitation" }));
  expect(await screen.findByDisplayValue(/accept-invite\?token=abc/)).toBeInTheDocument();
  expect(calls.find((c) => c.key === "POST /api/v1/invitations/")!.body).toEqual({ email: "new@x.com", assignments: [{ role: 2, company: 1, branch: 3 }] });
  await user.click(screen.getByRole("button", { name: "Deactivate" }));
  expect(await screen.findByText(/deactivated and signed out everywhere/)).toBeInTheDocument();
});

it("roles: only a platform admin sees Edit; saving sends the ticked permissions", async () => {
  const calls: { key: string; body: any }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`; calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(true, "core.role.view")));
    if (url.startsWith("/api/v1/roles/") && init?.method === "POST") return new Response("{}", { status: 201 });
    if (url.startsWith("/api/v1/roles/")) return new Response(page([{ id: 2, name: "Cashier", description: "", permissions: [], requires_mfa: false, is_system: false }]));
    if (url === "/api/v1/meta/permissions/") return new Response(JSON.stringify({ permissions: { "sales.sale.create": "Record sales", "sales.refund.view": "View refunds" } }));
    return new Response("{}", { status: 404 });
  }));
  wrap(<RolesPage />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "New role" }));
  await user.type(screen.getByLabelText("Name *"), "Supervisor");
  await user.click(await screen.findByLabelText(/Record sales/));
  await user.click(screen.getByRole("button", { name: "Save role" }));
  expect(await screen.findByText("Role saved.")).toBeInTheDocument();
  expect(calls.find((c) => c.key === "POST /api/v1/roles/")!.body).toEqual({ name: "Supervisor", description: "", requires_mfa: true, permissions: ["sales.sale.create"] });
});

it("roles: a non-admin sees no edit buttons", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/v1/auth/me/") return new Response(JSON.stringify(me(false, "core.role.view")));
    if (url.startsWith("/api/v1/roles/")) return new Response(page([{ id: 2, name: "Cashier", description: "", permissions: [], requires_mfa: false, is_system: false }]));
    return new Response(JSON.stringify({ permissions: {} }));
  }));
  wrap(<RolesPage />);
  expect(await screen.findByText("Cashier")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  expect(screen.getByText(/Only a platform administrator/)).toBeInTheDocument();
});
