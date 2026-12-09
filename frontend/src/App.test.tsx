import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { Sidebar } from "./components/Layout";
import RequirePermission from "./components/RequirePermission";
import { AuthProvider } from "./lib/auth";
import Login from "./pages/Login";

function mockFetch(routes: Record<string, { status?: number; body: unknown }>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${url}`;
    const hit = routes[key] ?? routes[url];
    if (!hit) return new Response(JSON.stringify({ detail: `unmocked ${key}` }), { status: 404 });
    return new Response(JSON.stringify(hit.body), { status: hit.status ?? 200 });
  }));
}

const me = (permissions: { permission: string; company_id: number | null; branch_id: number | null }[]) => ({
  id: 1, email: "u@x.com", full_name: "U", is_platform_admin: false, mfa_enabled: false, mfa_enrolment_required: false,
  permissions, companies: [{ id: 1, code: "A", name: "Aso", base_currency: "NGN", branches: [] }],
});

function renderWithAuth(ui: React.ReactNode) {
  return render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);
}

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

describe("permission-gated UI", () => {
  it("shows only the navigation a user's permissions allow", async () => {
    mockFetch({ "/api/v1/auth/me/": { body: me([{ permission: "core.approval.view", company_id: 1, branch_id: null }]) } });
    renderWithAuth(<Sidebar />);
    expect(await screen.findByText("Approvals")).toBeInTheDocument();
    expect(screen.getByText("Dashboard")).toBeInTheDocument();
    expect(screen.queryByText("Settings")).not.toBeInTheDocument(); // none of its screens is allowed
    expect(screen.queryByText("Sales")).not.toBeInTheDocument();
    expect(screen.queryByText("Purchasing")).not.toBeInTheDocument();
  });

  it("blocks a screen the user has no permission for", async () => {
    mockFetch({ "/api/v1/auth/me/": { body: me([{ permission: "core.branch.view", company_id: 1, branch_id: null }]) } });
    renderWithAuth(<RequirePermission perm="core.audit.view"><p>secret audit</p></RequirePermission>);
    expect(await screen.findByText("Not available")).toBeInTheDocument();
    expect(screen.queryByText("secret audit")).not.toBeInTheDocument();
  });

  it("wildcard role sees everything", async () => {
    mockFetch({ "/api/v1/auth/me/": { body: me([{ permission: "*", company_id: 1, branch_id: null }]) } });
    renderWithAuth(<Sidebar />);
    for (const label of ["Approvals", "Sales", "Online shop", "Products", "Inventory", "Purchasing", "Manufacturing", "Accounting", "People", "Reports", "Settings"]) {
      expect(await screen.findByText(label)).toBeInTheDocument();
    }
  });
});

describe("login", () => {
  it("asks for a verification code when the server requires MFA", async () => {
    mockFetch({
      "/api/v1/auth/me/": { status: 403, body: { code: "not_authenticated" } },
      "/api/v1/auth/csrf/": { body: { csrf_token: "t" } },
      "POST /api/v1/auth/login/": { status: 403, body: { code: "mfa_required", detail: "A verification code is required." } },
    });
    renderWithAuth(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "a@x.com");
    await userEvent.type(screen.getByLabelText("Password"), "correct-horse-battery-9");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByLabelText(/Verification code/)).toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows a generic error for bad credentials", async () => {
    mockFetch({
      "/api/v1/auth/csrf/": { body: { csrf_token: "t" } },
      "POST /api/v1/auth/login/": { status: 401, body: { code: "authentication_failed", detail: "Invalid email or password." } },
    });
    renderWithAuth(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "a@x.com");
    await userEvent.type(screen.getByLabelText("Password"), "wrong-password-here");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password.");
  });
});
