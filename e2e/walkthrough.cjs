// Live walk-through of doc 21 section C (C1-C9), driven through the real screens against a running backend.
// Usage: E2E_USER=... E2E_PASS=... node e2e/walkthrough.cjs   (scripts/dev must be running; the company must be freshly set up)
const { chromium } = require("playwright");
const crypto = require("crypto");
const BASE = process.env.BASE || "http://127.0.0.1:5173";
const USER = process.env.E2E_USER, PASS = process.env.E2E_PASS;
const SHOTS = process.env.SHOTS || "/tmp";

function totp(secret, off = 0) {
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = "";
  for (const c of secret.replace(/=+$/, "")) bits += A.indexOf(c).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const buf = Buffer.alloc(8); buf.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + off));
  const h = crypto.createHmac("sha1", key).update(buf).digest(); const o = h[19] & 0xf;
  return String(((h.readUInt32BE(o) & 0x7fffffff) % 1e6)).padStart(6, "0");
}
const results = [];
async function step(id, name, fn, page) {
  try { await fn(); results.push([id, true, name]); console.log(`PASS ${id} ${name}`); }
  catch (e) {
    results.push([id, false, name, String(e.message).split("\n")[0]]); console.log(`FAIL ${id} ${name}\n     ${String(e.message).split("\n").slice(0, 3).join("\n     ")}`);
    try { await page.screenshot({ path: `${SHOTS}/fail-${id.replace(/\W/g, "_")}.png` }); console.log("     page text:", (await page.locator("main, body").first().innerText()).replace(/\s+/g, " ").slice(0, 600)); } catch { /* ignore */ }
  }
}
const nav = (page) => page.getByRole("navigation", { name: "Main" });
async function go(page, label) { await nav(page).getByRole("link", { name: label, exact: true }).click(); }
async function fillForm(page, formName, values) {
  const f = page.getByRole("form", { name: formName });
  await f.waitFor({ timeout: 8000 });
  for (const [label, v] of Object.entries(values)) {
    const el = f.getByLabel(new RegExp(label, "i")).first();
    const tag = await el.evaluate((n) => n.tagName);
    if (tag === "SELECT") { if (typeof v === "number") await el.selectOption({ index: v }); else await el.selectOption({ label: v }).catch(async () => { const opts = await el.locator("option").allInnerTexts(); const i = opts.findIndex((t) => t.includes(v)); if (i < 0) throw new Error(`no option ${v} in ${label}: ${opts}`); await el.selectOption({ index: i }); }); }
    else await el.fill(String(v));
  }
  return f;
}
async function create(page, link, noun, values, expectCell) {
  await go(page, link);
  await page.getByRole("button", { name: `New ${noun}` }).click();
  const f = await fillForm(page, `New ${noun}`, values);
  await f.getByRole("button", { name: "Save" }).click();
  await page.getByRole("cell", { name: expectCell, exact: true }).first().waitFor({ timeout: 8000 });
}
async function pickVariant(page, scope, text) {
  await scope.getByPlaceholder(/Search name, SKU/).first().fill(text);
  await scope.locator("ul.picker button").first().click({ timeout: 8000 });
}
async function confirmDialogs(page, answer) { page.on("dialog", (d) => d.accept(answer || "ok")); }

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const apiErrors = [];
  page.on("response", (r) => { if (r.url().includes("/api/v1/") && r.status() >= 400 && !(r.url().endsWith("/auth/me/") && [401, 403].includes(r.status()))) apiErrors.push(`${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}`); });
  page.on("dialog", (d) => d.accept("walkthrough"));
  page.on("pageerror", (e) => console.log("     [browser error]", String(e.message).slice(0, 300)));
  let secret = "";

  await step("C1", "sign in as the first administrator and enrol MFA", async () => {
    await page.goto(BASE + "/");
    await page.getByLabel("Email").fill(USER); await page.getByLabel("Password").fill(PASS);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Set up two-step verification" }).waitFor({ timeout: 10000 });
    await page.getByRole("button", { name: "Begin setup" }).click();
    await page.locator("code").waitFor({ timeout: 5000 });
    secret = await page.locator("code").innerText();
    await page.getByLabel("6-digit code").fill(totp(secret));
    await page.getByRole("button", { name: "Confirm" }).click();
    await page.getByText(/recovery codes/i).waitFor({ timeout: 5000 });
    await page.getByRole("button", { name: /continue/ }).click();
    await page.getByRole("heading", { name: /Welcome/ }).waitFor({ timeout: 8000 });
  }, page);

  await step("C2", "branch, warehouse and location created from the screens", async () => {
    await create(page, "Branches", "branch", { Company: 1, Code: "IKJ", "^Name": "Ikeja" }, "Ikeja");
    await create(page, "Warehouses", "warehouse", { Branch: 1, Code: "MAIN", "^Name": "Main warehouse" }, "Main warehouse");
    await create(page, "Locations", "location", { Warehouse: 1, Kind: "Bin", Code: "A1", "^Name": "Shelf A1" }, "Shelf A1");
  }, page);

  await step("C3", "unit, category, product, and a barcode", async () => {
    await create(page, "Units", "unit", { Company: 1, Code: "PCS", "^Name": "Pieces" }, "Pieces");
    await create(page, "Categories", "category", { Company: 1, Code: "GEN", "^Name": "General" }, "General");
    await create(page, "Products", "product", { Company: 1, "^Name": "Test Widget", SKU: "WID-1", Unit: "PCS", Category: "GEN" }, "Test Widget");
    await create(page, "Barcodes", "barcode", { Company: 1, "Product variant": "WID-1", "^Barcode": "5012345678900" }, "5012345678900");
  }, page);

  await step("C3b", "approval rules: owner-only quick start (otherwise nothing can be approved)", async () => {
    await go(page, "Approval rules");
    const f = page.getByRole("form", { name: "Quick start" });
    await f.getByLabel("Approving role *").selectOption({ label: "Owner" });
    await f.getByLabel(/only person who works here/).check();
    await f.getByRole("button", { name: "Add rules" }).click();
    await page.getByText(/Rules added for every document type/).waitFor({ timeout: 8000 });
  }, page);

  await step("C3c", "books: load chart, create the year's periods, set purchasing and sales accounts", async () => {
    await go(page, "Chart of accounts");
    const csv = ["code,name,type,parent_code", "1000,Current assets,asset,", "1100,Cash on hand,asset,1000", "1200,Inventory,asset,1000", "2000,Current liabilities,liability,",
      "2100,VAT payable,liability,2000", "2200,Goods received not invoiced,liability,2000", "3000,Equity,equity,", "4000,Revenue,income,", "4100,Sales,income,4000",
      "5000,Cost of sales,expense,", "5100,Cost of goods sold,expense,5000"].join("\n");
    await page.getByRole("textbox", { name: "CSV" }).fill(csv);
    await page.getByRole("button", { name: "Load chart" }).click();
    await page.getByText(/Chart loaded/).waitFor({ timeout: 8000 });
    await go(page, "Fiscal periods");
    await page.getByRole("button", { name: "Create 12 periods" }).click();
    await page.getByText(/Created 12 monthly periods/).waitFor({ timeout: 8000 });
    await go(page, "Sales accounts");
    const f = page.getByRole("form", { name: "Sales accounts" });
    await f.waitFor();
    const pick = async (label, text) => { const el = f.getByLabel(label); const opts = await el.locator("option").allInnerTexts(); const ix = opts.findIndex((t) => t.startsWith(text)); await el.selectOption({ index: ix }); if (process.env.DEBUG_PICK) console.log("     pick", String(label), ix, JSON.stringify(opts), "->", await el.inputValue()); };
    await pick(/Cash received/, "1100"); await pick(/Card and transfer/, "1100"); await pick(/Sales revenue/, "4100");
    await pick(/VAT payable/, "2100"); await pick(/Cost of goods sold/, "5100"); await pick(/Inventory \(stock/, "1200");
    console.log("     sales-account selects:", JSON.stringify(await f.locator("select").evaluateAll((els) => els.map((e) => e.id + "=" + e.value + "[" + e.options.length + "]"))));
    if (process.env.DEBUG_PICK) { await page.screenshot({ path: `${SHOTS}/sales-form.png`, fullPage: true }); console.log("     buttons:", JSON.stringify(await f.locator("button").evaluateAll((b) => b.map((x) => x.textContent + (x.disabled ? "(disabled)" : ""))))); }
    await f.getByRole("button", { name: "Save" }).click({ timeout: 5000 });
    await page.getByText(/Till sales can now post/).waitFor({ timeout: 8000 });
    await go(page, "Inventory accounts");
    const ia = page.getByRole("form", { name: "Inventory accounts" });
    await ia.getByLabel(/Inventory \(stock value\)/).selectOption({ label: "1200 Inventory" });
    await ia.getByLabel(/gains and losses/).selectOption({ label: "5100 Cost of goods sold" });
    await ia.getByRole("button", { name: "Save" }).click();
    await page.getByText(/adjustments can now be posted/).waitFor({ timeout: 8000 });
    await Promise.all([page.waitForResponse((r) => r.url().includes("/purchasing/accounts/") && r.request().method() === "GET"), go(page, "Goods receipts")]);
    const pa = page.getByRole("form", { name: "Purchasing accounts" });
    await pa.getByLabel(/Inventory account/).selectOption({ label: "1200 Inventory" });
    await pa.getByLabel(/Goods received, not invoiced/).selectOption({ label: "2200 Goods received not invoiced" });
    await pa.getByRole("button", { name: "Save accounts" }).click();
    await pa.getByText("Saved.").waitFor({ timeout: 8000 });
  }, page);

  if (process.env.STOP_AFTER === "C3c") { await browser.close(); return; }
  await step("C4", "stock adjustment +10 at cost 500: submit, approve, post; stock on hand shows 10", async () => {
    await go(page, "Adjustments");
    await page.getByRole("button", { name: "New adjustment" }).click();
    const f = page.getByRole("form", { name: "New adjustment" });
    await f.getByLabel(/Branch/).selectOption({ index: 1 });
    await f.getByLabel(/Reason/).selectOption({ index: 0 });
    await pickVariant(page, f, "WID-1");
    await f.getByLabel("Location 1").selectOption({ index: 1 });
    await f.getByLabel("Quantity change 1").fill("10"); await f.getByLabel("Unit cost 1").fill("500");
    await f.getByRole("button", { name: "Save draft" }).click();
    await page.getByRole("button", { name: "Submit for approval" }).click();
    await go(page, "Approvals");
    await page.getByRole("button", { name: "Approve" }).first().click({ timeout: 8000 });
    await go(page, "Adjustments");
    await page.getByRole("button", { name: "Post to stock" }).click({ timeout: 8000 });
    await go(page, "Stock on hand");
    await page.getByRole("cell", { name: /^10(\.0+)?$/ }).first().waitFor({ timeout: 8000 });
  }, page);

  await step("C5", "price level and a published price list with a selling price", async () => {
    await go(page, "Price levels");
    await page.getByRole("button", { name: "Add standard levels" }).click();
    await page.getByRole("cell", { name: /Retail/i }).first().waitFor({ timeout: 8000 });
    await go(page, "Price lists");
    await page.getByRole("button", { name: "New price list" }).click();
    const f = page.getByRole("form", { name: "New price list" });
    await f.getByLabel(/Level/).selectOption({ index: 1 });
    await f.getByLabel(/Name/).fill("Retail Nov");
    await f.getByLabel(/Starts on/).fill("2026-01-01");
    await pickVariant(page, f, "WID-1");
    await f.getByLabel("Method 1").selectOption({ index: 0 });
    await f.getByLabel("Value 1").fill("1000");
    await f.getByRole("button", { name: "Save draft" }).click();
    await page.getByRole("button", { name: "Submit for approval" }).click();
    await go(page, "Approvals");
    await page.getByRole("button", { name: "Approve" }).first().click({ timeout: 8000 });
    await go(page, "Price lists");
    await page.getByRole("button", { name: "Publish" }).click({ timeout: 8000 });
    await page.getByText(/Live/).first().waitFor({ timeout: 8000 });
  }, page);

  await step("C6", "supplier, purchase order approved, goods received: stock goes up by 5", async () => {
    await create(page, "Suppliers", "supplier", { Company: 1, "^Name": "Acme Supplies", Code: "ACME" }, "Acme Supplies");
    await go(page, "Purchase orders");
    await page.getByRole("button", { name: "New purchase order" }).click();
    const f = page.getByRole("form", { name: "New purchase order" });
    await f.getByLabel(/Deliver to branch/).selectOption({ index: 1 });
    await f.getByLabel(/Supplier \*/).selectOption({ index: 1 });
    await f.getByLabel(/Order date/).fill("2026-11-24");
    await pickVariant(page, f, "WID-1");
    await f.getByLabel("Quantity 1").fill("5"); await f.getByLabel("Unit cost 1").fill("450");
    await f.getByRole("button", { name: "Save draft" }).click();
    await page.getByRole("button", { name: "Submit for approval" }).click();
    await go(page, "Approvals");
    await page.getByRole("button", { name: "Approve" }).first().click({ timeout: 8000 });
    await go(page, "Purchase orders");
    await page.getByRole("button", { name: "Receive goods" }).click({ timeout: 8000 });
    const r = page.getByRole("form", { name: "Receive goods" });
    await r.getByLabel(/Put into location/).selectOption({ index: 1 });
    await r.getByRole("button", { name: "Receive into stock" }).click();
    await page.getByRole("cell", { name: /^GRN\// }).first().waitFor({ timeout: 8000 });
    await go(page, "Stock on hand");
    await page.getByRole("cell", { name: /^15(\.0+)?$/ }).first().waitFor({ timeout: 8000 });
  }, page);

  await step("C7a", "till setup: terminal, register device (token shown once), cashier PIN", async () => {
    await create(page, "Terminals", "terminal", { Company: 1, Branch: 1, "Stock location": 1, Code: "T01", "^Name": "Front till" }, "Front till");
    await go(page, "Tills and displays");
    const f = page.getByRole("form", { name: "Register device" });
    await f.getByLabel(/Terminal \*/).selectOption({ index: 1 }); await f.getByLabel(/Name \*/).fill("Front till tablet");
    await f.getByRole("button", { name: "Register" }).click();
    const tok = page.getByLabel("Device token");
    await tok.waitFor({ timeout: 8000 });
    global.TOKEN = await tok.inputValue();
    if (!global.TOKEN || global.TOKEN.length < 20) throw new Error("token missing or short");
    await page.getByRole("button", { name: "I have copied it" }).click();
    await go(page, "Cashier PINs");
    const c = page.getByRole("form", { name: "Set cashier PIN" });
    await c.getByLabel(/Person/).selectOption({ index: 1 }); await c.getByLabel(/PIN \*/).fill("4821");
    await c.getByRole("button", { name: "Set PIN" }).click();
    await page.getByText("PIN saved.").waitFor({ timeout: 8000 });
  }, page);

  const till = await ctx.newPage();
  till.on("dialog", (d) => d.accept());
  let receiptNo = "";
  const signIn = async () => {
    await till.getByLabel("Cashier", { exact: true }).selectOption({ index: 1 }); await till.getByLabel("PIN", { exact: true }).fill("4821");
    await till.getByRole("button", { name: "Sign in" }).click();
  };
  await step("C7b", "till: pair, sign in with PIN, open shift, cash sale, receipt", async () => {
    await till.goto(BASE + "/till");
    await till.getByLabel("Device token").fill(global.TOKEN);
    await till.getByRole("button", { name: "Pair till" }).click();
    await till.getByRole("form", { name: "Cashier sign in" }).waitFor({ timeout: 15000 });
    await signIn();
    await till.getByLabel("Opening float").fill("1000");
    await till.getByRole("button", { name: "Open shift" }).click();
    await till.getByLabel("Scan or search").waitFor({ timeout: 8000 });
    await till.getByLabel("Scan or search").fill("5012345678900");
    await till.getByLabel("Scan or search").press("Enter");
    await till.getByLabel("Quantity WID-1").waitFor({ timeout: 8000 });
    await till.getByLabel("Amount received").fill("1000");
    await till.getByRole("button", { name: "Add payment" }).click();
    await till.getByRole("button", { name: "Complete sale" }).click();
    await till.getByRole("button", { name: "Print receipt" }).waitFor({ timeout: 8000 });
    await till.getByRole("button", { name: "Print receipt" }).click();
    await till.getByText(/Test Widget/).first().waitFor({ timeout: 5000 });
    await till.getByRole("button", { name: /Sync now/ }).click().catch(() => {});
  }, till);

  await step("C8", "offline: sale queues with internet off, syncs when back on", async () => {
    await till.reload();
    await till.getByRole("form", { name: "Cashier sign in" }).waitFor({ timeout: 10000 });
    await signIn();
    await till.getByLabel("Scan or search").waitFor({ timeout: 8000 });
    await ctx.setOffline(true);
    await till.getByLabel("Scan or search").fill("WID-1");
    await till.getByLabel("Scan or search").press("Enter");
    await till.getByLabel("Quantity WID-1").waitFor({ timeout: 8000 });
    await till.getByLabel("Amount received").fill("1000");
    await till.getByRole("button", { name: "Add payment" }).click();
    await till.getByRole("button", { name: "Complete sale" }).click();
    await till.getByRole("button", { name: "Print receipt" }).waitFor({ timeout: 8000 });
    await till.getByRole("button", { name: "Sales", exact: true }).click();
    await till.getByText(/pending|waiting|not yet/i).first().waitFor({ timeout: 5000 });
    await ctx.setOffline(false);
    await till.getByRole("button", { name: "Back to till" }).click();
    await till.getByRole("button", { name: "Sync now" }).click();
    await till.getByRole("button", { name: "Sales", exact: true }).click();
    await till.getByText(/synced/i).first().waitFor({ timeout: 15000 });
    const text = await till.locator("table").first().innerText();
    receiptNo = (text.match(/[A-Z0-9]{2,8}\/\d{5,}/) || [""])[0];
    if (!receiptNo) throw new Error("no server receipt number shown after sync: " + text.slice(0, 200));
  }, till);

  await step("C9", "refund: return one item (needs approval), pay out; stock goes 13 -> 14", async () => {
    await go(page, "Stock on hand");
    await page.getByRole("cell", { name: /^13(\.0+)?$/ }).first().waitFor({ timeout: 8000 }); // 10 + 5 received - 2 sold
    await go(page, "Returns and refunds");
    await page.getByRole("button", { name: "New return" }).click();
    await page.getByLabel("Receipt number").fill(receiptNo);
    await page.getByRole("button", { name: "Find sale" }).click();
    await page.getByLabel(/^Return WID-1/).fill("1");
    await page.getByLabel(/Reason/).fill("Customer changed mind");
    await page.getByRole("button", { name: "Save return" }).click();
    await page.getByRole("button", { name: "Submit for approval" }).click();
    await go(page, "Approvals");
    await page.getByRole("button", { name: "Approve" }).first().click({ timeout: 8000 });
    await go(page, "Returns and refunds");
    await page.getByRole("button", { name: "Pay out refund" }).click({ timeout: 8000 });
    await page.getByText(/completed/i).first().waitFor({ timeout: 8000 });
    await go(page, "Stock on hand");
    await page.getByRole("cell", { name: /^14(\.0+)?$/ }).first().waitFor({ timeout: 8000 });
  }, page);

  require("fs").writeFileSync(`${SHOTS}/walk-state.json`, JSON.stringify({ secret }));
  await page.screenshot({ path: `${SHOTS}/walk-part1.png` });
  console.log("API errors seen:", apiErrors.length ? apiErrors.join(", ") : "none");
  await browser.close();
  if (results.some((r) => !r[1])) process.exitCode = 1;
})();
