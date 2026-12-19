/* Aso till shell: lets /till open with no internet once it has been opened online one time.
 *
 * What it does:
 *  - install: fetches /till and every /assets/ file that page names (the app's JS and CSS) into one versioned cache.
 *  - /assets/*  (build output, named by content hash): cache first, filled as files are used.
 *  - navigation to /till: network first, falling back to the saved copy when the network is down. A good response refreshes
 *    the saved copy, so the till picks up a new release the next time it is opened with a connection.
 *  - everything else, above all /api/: never touched. Sales, sync and sign-in always go to the network, so no stale answer
 *    can ever be shown for them. The till keeps its own data in IndexedDB.
 * Raise VERSION to drop old caches on the next release. */
const VERSION = "till-shell-v2";
const TILL = "/till";

function assetsIn(html) {
  const out = new Set();
  for (const m of html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)) out.add(m[1]);
  return [...out];
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(VERSION);
    const res = await fetch(TILL, { cache: "reload" });
    if (!res.ok) throw new Error(`Could not fetch ${TILL}: ${res.status}`);
    const html = await res.clone().text();
    await cache.put(TILL, res);
    await Promise.all(assetsIn(html).map((u) => cache.add(u)));
    // A new version waits until the person taps "Update" (message below), so a sale is never interrupted by a reload.
  })());
});

self.addEventListener("message", (event) => { if (event.data === "SKIP_WAITING") self.skipWaiting(); });

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== VERSION) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/assets/")) {
    event.respondWith((async () => {
      const cache = await caches.open(VERSION);
      const hit = await cache.match(req);
      if (hit) return hit;
      const res = await fetch(req);
      if (res.ok) await cache.put(req, res.clone());
      return res;
    })());
    return;
  }
  if (req.mode === "navigate" && url.pathname === TILL) {
    event.respondWith((async () => {
      const cache = await caches.open(VERSION);
      try {
        const res = await fetch(req);
        if (res.ok) await cache.put(TILL, res.clone());
        return res;
      } catch {
        const saved = await cache.match(TILL);
        if (saved) return saved;
        throw new Error("The till has not been opened online on this device yet.");
      }
    })());
  }
});
