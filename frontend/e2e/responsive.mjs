// Layout and accessibility check in a real Chromium at 360, 768, 1024 and 1440 px wide.
//   Needs:  npm i -D playwright   and   npx playwright install chromium     (already present in the build sandbox)
//   Run:    npm run check:responsive
// It starts the dev server, answers /api/v1 with fixed sample data (no backend needed), and for the till, a table page,
// a form, the approvals centre and the dashboard checks: no sideways page scroll, no overlapping controls, touch targets of
// at least 44px on phone and tablet, and axe-core accessibility (fails on critical or serious). Screenshots go to e2e/out.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { pbkdf2Sync } from "node:crypto";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const axeSource = readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");
const PORT = 5199, BASE = `http://localhost:${PORT}`, OUT = new URL("./out/", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
mkdirSync(OUT, { recursive: true });

const me = { id: 1, email: "owner@aso.test", full_name: "Ada Owner", is_platform_admin: true, mfa_enabled: true, mfa_enrolment_required: false,
  permissions: [{ permission: "*", company_id: 1, branch_id: null }], companies: [{ id: 1, code: "ASO", name: "Aso Retail Ltd", base_currency: "NGN", branches: [{ id: 3, code: "IKJ", name: "Ikeja" }] }] };
const days = Array.from({ length: 7 }, (_, i) => ({ date: `2026-12-0${i + 1}`, net_sales: String(120000 + i * 15000) }));
const HASH = `pbkdf2_sha256$1000$salt$${pbkdf2Sync("1234", "salt", 1000, 32, "sha256").toString("base64")}`;
const VARIANT = { id: 1, sku: "MILK-1L", name: "Fresh milk 1 litre", product_name: "Fresh milk 1 litre long product name for wrapping", unit: "pcs", kind: "stock", track_batches: false, track_expiry: false, is_active: true, barcodes: ["111"], price: "1500.0000", price_list_id: 1, packs: [] };
const SAMPLE = {
  "/devices/sync/catalog/": { results: [VARIANT], next_after: null },
  "/devices/sync/cashiers/": { cashiers: [{ id: 7, name: "Tunde", pin_hash: HASH }], valid_until: "2099-01-01T00:00:00Z", max_discount_percent: "10", vat: { enabled: false, rate: "0" } },
  "/devices/sync/customers/": { rule: { earn_points: 1, per_amount: "100.0000" }, customers: [] },
  "/auth/me/": me,
  "/notifications/unread-count/": { unread: 3 },
  "/approvals/?status=pending": { count: 2, results: [] },
  "/reports/dashboard/": { sales: { today: { net_sales: "245000.0000", gross_profit: "61000.0000", sales: 31 }, month_to_date: { net_sales: "4200000.0000", gross_profit: "980000.0000", sales: 512 }, last_7_days: days }, stock_value: "18250000.0000", owed_to_us: "640000.0000", owed_by_us: "1120000.0000" },
  "/approvals/": { count: 2, results: [
    { id: 1, reference: "APR-000001", doc_type: "inventory.adjustment", doc_id: "12", summary: "Stock count adjustment for Ikeja main warehouse, bin A-01 to A-14, 38 lines", amount: "184500.0000", currency: "NGN", status: "pending", current_step: 1, requested_by: "storekeeper.with.a.long.email@aso.test", company: 1, branch: 3 },
    { id: 2, reference: "APR-000002", doc_type: "purchasing.po", doc_id: "40", summary: "Purchase order 40", amount: "2500000.0000", currency: "NGN", status: "approved", current_step: null, requested_by: "buyer@aso.test", company: 1, branch: 3 }] },
  "/branches/": { count: 2, results: [
    { id: 1, company: 1, code: "IKJ", name: "Ikeja main branch with a very long descriptive name to test wrapping", is_active: true, closed_reason: "" },
    { id: 2, company: 1, code: "OLD", name: "Old shop", is_active: false, closed_reason: "lease ended" }] },
};

async function waitForServer() {
  for (let i = 0; i < 60; i++) { try { if ((await fetch(BASE)).ok) return; } catch { /* not yet */ } await new Promise((r) => setTimeout(r, 500)); }
  throw new Error("dev server did not start");
}

const server = spawn(process.platform === "win32" ? "npx.cmd" : "npx", ["vite", "--port", String(PORT), "--strictPort"], { stdio: "ignore", shell: process.platform === "win32" });
const failures = [], rows = [];
try {
  await waitForServer();
  const browser = await chromium.launch();
  const WIDTHS = [[360, 740], [768, 1024], [1024, 768], [1440, 900]];

  async function newPage(w, h) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1, hasTouch: w < 1024 });
    const page = await ctx.newPage();
    await page.route("**/api/v1/**", (route) => {
      const u = new URL(route.request().url()); const key = u.pathname.replace("/api/v1", "") + (u.search.startsWith("?status=pending") ? "?status=pending" : "");
      const body = SAMPLE[key] ?? SAMPLE[u.pathname.replace("/api/v1", "")] ?? { count: 0, results: [] };
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    });
    return page;
  }

  const SCREENS = {
    dashboard: { path: "/", ready: "text=Sales today" },
    "table page": { path: "/branches", ready: "text=Ikeja main branch" },
    form: { path: "/branches", ready: "text=Ikeja main branch", before: async (p) => { await p.getByRole("button", { name: "New branch" }).click(); await p.getByRole("form", { name: "New branch" }).waitFor(); } },
    approvals: { path: "/approvals", ready: "text=APR-000001" },
    till: { path: "/till", till: true },
  };

  async function seedTill(page) {
    await page.goto(`${BASE}/till`);
    await page.evaluate(async () => { const st = await import("/src/pos/store.ts"); await st.setToken("test-token"); });
  }

  async function tillToSell(page) {
    await seedTill(page);
    await page.goto(`${BASE}/till`);
    await page.getByRole("button", { name: "Sync now" }).click();
    await page.locator("#till-cashier").selectOption("7", { timeout: 10000 });
    await page.locator("#till-pin").fill("1234");
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.locator("#float").fill("0");
    await page.getByRole("button", { name: "Open shift" }).click();
    const box = page.locator("#till-search");
    await box.waitFor();
    // The catalogue arrives with the first sync; search again until it has.
    for (let i = 0; i < 8; i++) {
      await box.fill("MILK"); await box.press("Enter");
      if (await page.locator("table").first().waitFor({ timeout: 1500 }).then(() => true, () => false)) break;
      await page.getByRole("button", { name: "Sync now" }).click().catch(() => undefined);
    }
    if (!(await page.locator("table").count())) throw new Error("till cart did not show the item");
    await page.waitForTimeout(200);
  }

  const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];
  async function checks(page, name, w) {
    const out = [];
    const over = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
    if (over.sw > over.cw + 1) out.push(`page scrolls sideways (${over.sw} > ${over.cw})`);
    const overlaps = await page.evaluate(() => {
      const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 2 && r.height > 2 && s.visibility !== "hidden" && s.display !== "none" && !e.closest("[inert]") && e.getAttribute("aria-hidden") !== "true"; };
      const els = [...document.querySelectorAll("button, a[href], input:not([type=hidden]), select, textarea")].filter(vis);
      const bad = [];
      for (let i = 0; i < els.length; i++) for (let j = i + 1; j < els.length; j++) {
        const a = els[i], b = els[j];
        const fixed = (e) => { for (let n = e; n && n !== document.body; n = n.parentElement) { const ps = getComputedStyle(n).position; if (ps === "sticky" || ps === "fixed") return n; } return null; };
        if (fixed(a) !== fixed(b)) continue; // a sticky bar sits over content only while scrolling; it is not a layout overlap
        if (a.contains(b) || b.contains(a) || a.closest("label") === b.closest("label") && a.closest("label")) continue;
        const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
        const ox = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left), oy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (ox > 3 && oy > 3) bad.push(`${(a.getAttribute("aria-label") || a.textContent || a.id || a.tagName).trim().slice(0, 25)} / ${(b.getAttribute("aria-label") || b.textContent || b.id || b.tagName).trim().slice(0, 25)}`);
      }
      return bad.slice(0, 5);
    });
    if (overlaps.length) out.push(`overlapping controls: ${overlaps.join("; ")}`);
    if (w <= 1024) {
      const small = await page.evaluate(() => [...document.querySelectorAll("button, a[href], input:not([type=hidden]):not([type=checkbox]):not([type=radio]), select")]
        .filter((e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && s.visibility !== "hidden" && !e.closest("[inert]") && !e.closest(".sr-only") && r.height < 43.5 && !(e.tagName === "A" && e.closest("p, li, .crumbs, h1, h2, td, span")); })
        .map((e) => `${(e.getAttribute("aria-label") || e.textContent || e.id).trim().slice(0, 25)} (${Math.round(e.getBoundingClientRect().height)}px)`).slice(0, 5));
      if (small.length) out.push(`touch targets under 44px: ${small.join("; ")}`);
    }
    await page.evaluate(axeSource);
    const res = await page.evaluate(async (tags) => { const r = await window.axe.run(document, { runOnly: { type: "tag", values: tags } }); return r.violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, first: v.nodes[0]?.target?.join(" ") })); }, AXE_TAGS);
    for (const v of res) if (v.impact === "critical" || v.impact === "serious") out.push(`axe ${v.impact}: ${v.id} (${v.n}) e.g. ${v.first}`);
    const minor = res.filter((v) => v.impact !== "critical" && v.impact !== "serious").map((v) => `${v.id}(${v.impact})`);
    return { out, minor };
  }

  for (const [w, h] of WIDTHS) {
    for (const [name, cfg] of Object.entries(SCREENS)) {
      const page = await newPage(w, h);
      try {
        if (cfg.till) await tillToSell(page); else { await page.goto(BASE + cfg.path); await page.waitForSelector(cfg.ready, { timeout: 15000 }); if (cfg.before) await cfg.before(page); }
        await page.waitForTimeout(250);
        const { out, minor } = await checks(page, name, w);
        await page.screenshot({ path: `${OUT}${name.replace(" ", "-")}-${w}.png`, fullPage: true });
        rows.push({ screen: name, width: w, problems: out.length, notes: minor.join(",") });
        for (const o of out) failures.push(`${name} @${w}: ${o}`);
      } catch (e) { failures.push(`${name} @${w}: could not be checked: ${String(e.message).split("\n")[0]}`); rows.push({ screen: name, width: w, problems: 1, notes: "could not run" }); }
      await page.context().close();
    }
  }

  // The menu button opens and closes the sidebar below 1024px, and the sidebar is unreachable while closed.
  {
    const page = await newPage(768, 1024);
    await page.goto(BASE + "/"); await page.waitForSelector("text=Sales today");
    const menu = page.getByRole("button", { name: "Open menu" });
    if (!(await menu.isVisible())) failures.push("menu button missing at 768");
    if (await page.locator(".sidebar a").first().isVisible().catch(() => false) && (await page.locator(".sidebar").boundingBox()).x >= 0) failures.push("sidebar is open by default at 768");
    await menu.click();
    await page.waitForTimeout(250);
    if ((await page.locator(".sidebar").boundingBox()).x < -1) failures.push("sidebar did not open at 768");
    await page.keyboard.press("Escape"); await page.waitForTimeout(250);
    if ((await page.locator(".sidebar").boundingBox()).x >= 0) failures.push("Escape did not close the sidebar");
    await page.close();
  }
  // Phone tables are cards: the header row is hidden and cells carry their labels.
  {
    const page = await newPage(360, 740);
    await page.goto(BASE + "/branches"); await page.waitForSelector("text=Ikeja main branch");
    const lab = await page.locator("td[data-label='Code']").first().getAttribute("data-label");
    if (lab !== "Code") failures.push("phone table cells have no labels");
    if (await page.locator("tbody tr").first().evaluate((e) => getComputedStyle(e).display) !== "block") failures.push("phone table is not a card list");
    await page.close();
  }
  // Print: the shell is gone when printing.
  {
    const page = await newPage(1440, 900);
    await page.goto(BASE + "/branches"); await page.waitForSelector("text=Ikeja main branch");
    await page.emulateMedia({ media: "print" });
    if (await page.locator(".sidebar").isVisible()) failures.push("sidebar would print");
    if (await page.locator(".topbar").isVisible()) failures.push("top bar would print");
    await page.close();
  }
  await browser.close();
} finally { server.kill(); }

writeFileSync(`${OUT}report.json`, JSON.stringify({ rows, failures }, null, 2));
console.table(rows);
if (failures.length) { console.error("\nFAILED:\n" + failures.map((f) => " - " + f).join("\n")); process.exit(1); }
console.log("\nAll responsive and accessibility checks passed.");
