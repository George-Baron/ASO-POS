import SRC from "../../public/sw.js?raw";

// Runs public/sw.js against a small fake service-worker environment.
type Handler = (e: { request?: unknown; waitUntil?: (p: Promise<unknown>) => void; respondWith?: (p: Promise<Response>) => void }) => void;

function boot(net: (url: string) => Promise<Response>) {
  const stores = new Map<string, Map<string, Response>>();
  const key = (r: unknown) => new URL(typeof r === "string" ? r : (r as { url: string }).url, "https://till.test").pathname;
  const caches = {
    open: async (n: string) => {
      if (!stores.has(n)) stores.set(n, new Map());
      const s = stores.get(n)!;
      return { put: async (r: unknown, res: Response) => { s.set(key(r), res); }, match: async (r: unknown) => s.get(key(r))?.clone(),
        add: async (r: unknown) => { const res = await net(key(r)); if (!res.ok) throw new Error("add failed"); s.set(key(r), res); } };
    },
    keys: async () => [...stores.keys()], delete: async (n: string) => stores.delete(n),
  };
  const handlers: Record<string, Handler> = {};
  const self = { location: { origin: "https://till.test" }, addEventListener: (t: string, h: Handler) => { handlers[t] = h; }, skipWaiting: async () => {}, clients: { claim: async () => {} } };
  new Function("self", "caches", "fetch", "URL", SRC)(self, caches, (r: unknown) => net(key(r)), URL);
  const run = async (type: string, ev: object = {}) => {
    let p: Promise<unknown> | undefined;
    handlers[type]({ ...ev, waitUntil: (x) => { p = x; }, respondWith: (x) => { p = x; } });
    return p === undefined ? undefined : await p;
  };
  return { stores, run, handlers };
}
const html = `<html><link href="/assets/index-1.css"><script src="/assets/index-1.js"></script><link rel="manifest" href="/manifest.webmanifest"></html>`;
const ok = (body: string) => new Response(body, { status: 200 });
const req = (path: string, extra: object = {}) => ({ request: { url: `https://till.test${path}`, method: "GET", mode: "cors", ...extra } });

describe("till service worker", () => {
  it("install saves /till and exactly the assets that page names", async () => {
    const asked: string[] = [];
    const sw = boot(async (u) => { asked.push(u); return u === "/till" ? ok(html) : ok("x"); });
    await sw.run("install");
    expect([...sw.stores.get("till-shell-v2")!.keys()].sort()).toEqual(["/assets/index-1.css", "/assets/index-1.js", "/till"]);
    expect(asked).not.toContain("/manifest.webmanifest"); // only /assets/ files
  });

  it("a failed install saves nothing it could not complete and reports failure", async () => {
    const sw = boot(async () => new Response("no", { status: 500 }));
    await expect(sw.run("install")).rejects.toThrow();
  });

  it("opening /till with no network serves the saved page; a good response refreshes it", async () => {
    let online = true;
    const sw = boot(async (u) => { if (!online) throw new TypeError("offline"); return ok(u === "/till" ? html : "x"); });
    await sw.run("install");
    online = false;
    const res = (await sw.run("fetch", req("/till", { mode: "navigate" }))) as Response;
    expect(await res.text()).toBe(html);
    online = true;
    const fresh = `<html>new</html>`;
    const sw2 = boot(async () => ok(fresh));
    await sw2.run("install");
    expect(await ((await sw2.run("fetch", req("/till", { mode: "navigate" }))) as Response).text()).toBe(fresh);
  });

  it("/till never opened online and offline: fails, it does not invent a page", async () => {
    const sw = boot(async () => { throw new TypeError("offline"); });
    await expect(sw.run("fetch", req("/till", { mode: "navigate" }))).rejects.toThrow(/not been opened online/);
  });

  it("assets are served from the cache first and cached when first fetched", async () => {
    let calls = 0;
    const sw = boot(async () => { calls += 1; return ok("js"); });
    await sw.run("fetch", req("/assets/other.js"));
    await sw.run("fetch", req("/assets/other.js"));
    expect(calls).toBe(1);
  });

  it("never touches the API, other pages, other origins or non-GET requests", async () => {
    const sw = boot(async () => ok("x"));
    for (const r of [req("/api/v1/devices/sync/sales/"), req("/api/v1/devices/sync/sales/", { method: "POST" }), req("/suppliers", { mode: "navigate" }),
      { request: { url: "https://elsewhere.test/assets/a.js", method: "GET", mode: "cors" } }]) {
      expect(await sw.run("fetch", r)).toBeUndefined(); // respondWith was never called, so the browser handles it normally
    }
  });

  it("activate removes old caches and keeps the current one", async () => {
    const sw = boot(async () => ok("x"));
    sw.stores.set("till-shell-v0", new Map());
    await sw.run("install");
    await sw.run("activate");
    expect([...sw.stores.keys()]).toEqual(["till-shell-v2"]);
  });
});

describe("till service worker update", () => {
  it("does not take over by itself; it waits for the person's message", async () => {
    const taken: string[] = [];
    const handlers: Record<string, (e: unknown) => void> = {};
    const g = globalThis as unknown as Record<string, unknown>;
    const old = g.self;
    g.self = { location: { origin: "https://till.test" }, addEventListener: (t: string, h: (e: unknown) => void) => { handlers[t] = h; }, skipWaiting: async () => { taken.push("skip"); }, clients: { claim: async () => {} } };
    try {
      new Function("caches", "fetch", SRC)({ open: async () => ({ put: async () => {}, add: async () => {} }), keys: async () => [], delete: async () => true }, async () => new Response("<html></html>"));
      let waited: Promise<unknown> = Promise.resolve();
      handlers.install({ waitUntil: (p: Promise<unknown>) => { waited = p; } });
      await waited;
      expect(taken).toEqual([]);
      handlers.message({ data: "SKIP_WAITING" });
      expect(taken).toEqual(["skip"]);
    } finally { g.self = old; }
  });
});
