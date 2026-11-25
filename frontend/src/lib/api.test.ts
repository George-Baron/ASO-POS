import { api } from "./api";

function clearCookies() { document.cookie.split(";").forEach((c) => { document.cookie = c.split("=")[0].trim() + "=; Max-Age=0; path=/"; }); }
afterEach(() => { vi.unstubAllGlobals(); clearCookies(); });

function capture() {
  const sent: Headers[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") { document.cookie = "csrftoken=fromserver; path=/"; return new Response(JSON.stringify({ csrf_token: "fromserver" })); }
    sent.push(init!.headers as Headers);
    return new Response("{}", { status: 200 });
  }));
  return sent;
}

describe("CSRF handling", () => {
  it("does not send a token on safe requests", async () => {
    const sent = capture(); await api("/auth/me/");
    expect(sent[0].get("X-CSRFToken")).toBeNull();
  });
  it("fetches a token only when no cookie exists yet", async () => {
    const sent = capture(); await api("/x/", { method: "POST", json: {} });
    expect(sent[0].get("X-CSRFToken")).toBe("fromserver");
    expect((fetch as unknown as { mock: { calls: unknown[][] } }).mock.calls.filter((c) => c[0] === "/api/v1/auth/csrf/")).toHaveLength(1);
  });
  it("uses the rotated token after login (regression: stale cached token caused 403)", async () => {
    const sent = capture();
    document.cookie = "csrftoken=before; path=/"; await api("/auth/login/", { method: "POST", json: {} });
    document.cookie = "csrftoken=after-login-rotation; path=/"; await api("/auth/mfa/enrol/", { method: "POST" });
    expect(sent.map((h) => h.get("X-CSRFToken"))).toEqual(["before", "after-login-rotation"]);
  });
});
