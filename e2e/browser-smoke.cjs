const { chromium } = require("playwright");
const crypto = require("crypto");

function totp(secret, offsetSteps = 0) {
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = "";
  for (const c of secret.replace(/=+$/, "")) bits += A.indexOf(c).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const step = Math.floor(Date.now() / 30000) + offsetSteps;
  const buf = Buffer.alloc(8); buf.writeBigUInt64BE(BigInt(step));
  const h = crypto.createHmac("sha1", key).update(buf).digest(); const o = h[19] & 0xf;
  return String(((h.readUInt32BE(o) & 0x7fffffff) % 1e6)).padStart(6, "0");
}
const log = (ok, msg) => { console.log((ok ? "PASS " : "FAIL ") + msg); if (!ok) process.exitCode = 1; };

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const apiErrors = [];
  page.on("response", (r) => { if (r.url().includes("/api/v1/") && r.status() >= 400 && !(r.url().endsWith('/auth/me/') && [401,403].includes(r.status())))
    apiErrors.push(`${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}`); });
  await page.goto("http://127.0.0.1:5173/");
  await page.getByLabel("Email").fill(process.env.E2E_USER);
  await page.getByLabel("Password").fill("e2e-passphrase-12345");
  await page.getByRole("button", { name: "Sign in" }).click();

  await page.getByRole("heading", { name: "Set up two-step verification" }).waitFor({ timeout: 8000 });
  log(true, "owner role forces MFA enrolment screen after login");
  await page.getByRole("button", { name: "Begin setup" }).click();
  const secretEl = page.locator("code");
  try { await secretEl.waitFor({ timeout: 5000 }); } catch { /* handled below */ }
  const secret = (await secretEl.count()) ? await secretEl.innerText() : "";
  log(!!secret, "enrolment secret shown (POST right after login succeeded, i.e. CSRF token valid post-login)");
  if (!secret) { console.log("API errors:", apiErrors); await page.screenshot({ path: "/tmp/e2e-fail.png" }); await browser.close(); return; }
  await page.getByLabel("6-digit code").fill(totp(secret));
  await page.getByRole("button", { name: "Confirm" }).click();
  await page.getByText(/recovery codes/i).waitFor({ timeout: 5000 });
  log(true, "TOTP confirmed, recovery codes displayed");
  await page.getByRole("button", { name: /continue/ }).click();

  await page.getByRole("heading", { name: /Welcome/ }).waitFor({ timeout: 5000 });
  log(true, "dashboard after enrolment");
  for (const l of ["Approvals", "Branches", "Warehouses", "Audit trail", "Users & roles"])
    log(await page.getByRole("navigation", { name: "Main" }).getByText(l).isVisible(), `owner sees nav: ${l}`);
  await page.getByRole("navigation", { name: "Main" }).getByText("Audit trail").click();
  await page.getByText("auth.mfa_enabled").first().waitFor({ timeout: 5000 });
  log(true, "audit trail page lists real events (auth.mfa_enabled)");
  await page.getByRole("link", { name: "E2E Admin" }).click();
  await page.getByRole("heading", { name: "My account" }).waitFor();
  let sess = true; try { await page.getByText("this device").waitFor({ timeout: 5000 }); } catch { sess = false; }
  log(sess, "account page shows current session");

  await page.getByRole("button", { name: "Sign out" }).first().click();
  await page.getByRole("heading", { name: "Sign in to Aso ERP" }).waitFor({ timeout: 5000 });
  log(true, "signed out");
  await page.getByLabel("Email").fill(process.env.E2E_USER);
  await page.getByLabel("Password").fill("e2e-passphrase-12345");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByLabel(/Verification code/).waitFor({ timeout: 5000 });
  log(true, "second login asks for verification code");
  await page.getByLabel(/Verification code/).fill(totp(secret, +1)); // next step: the current one was consumed at enrolment
  await page.getByRole("button", { name: "Verify" }).click();
  await page.getByRole("heading", { name: "My account" }).waitFor({ timeout: 5000 }); // returns to the page we were on
  log(await page.getByRole("navigation", { name: "Main" }).isVisible(), "login with TOTP succeeds and app is usable");
  // Stage 1B: a brand-new company has no branches, warehouses or locations; the owner creates them in the UI.
  await page.goto("http://127.0.0.1:5173/branches");
  log(await page.getByText(/No branches yet/).isVisible({ timeout: 5000 }).catch(() => false) || await page.getByText(/No branches yet/).waitFor({ timeout: 5000 }).then(() => true, () => false), "branches start empty with a how-to-begin message (no seed data)");
  await page.getByRole("button", { name: "New branch" }).click();
  let f = page.getByRole("form", { name: "New branch" });
  await f.getByLabel(/Company/).selectOption({ index: 1 });
  await f.getByLabel(/Code/).fill("IKJ"); await f.getByLabel(/^Name/).fill("Ikeja");
  await f.getByRole("button", { name: "Save" }).click();
  log(await page.getByRole("cell", { name: "Ikeja", exact: true }).waitFor({ timeout: 5000 }).then(() => true, () => false), "branch created from the UI");
  await page.getByRole("link", { name: "Warehouses" }).click();
  await page.getByRole("button", { name: "New warehouse" }).click();
  f = page.getByRole("form", { name: "New warehouse" });
  await f.getByLabel(/Branch/).selectOption({ index: 1 });
  await f.getByLabel(/Code/).fill("MAIN"); await f.getByLabel(/^Name/).fill("Main warehouse");
  await f.getByRole("button", { name: "Save" }).click();
  log(await page.getByRole("cell", { name: "Main warehouse", exact: true }).waitFor({ timeout: 5000 }).then(() => true, () => false), "warehouse created from the UI");
  await page.getByRole("link", { name: "Locations" }).click();
  await page.getByRole("button", { name: "New location" }).click();
  f = page.getByRole("form", { name: "New location" });
  await f.getByLabel(/Warehouse/).selectOption({ index: 1 });
  await f.getByLabel(/Kind/).selectOption("receiving");
  await f.getByLabel(/Code/).fill("RCV-1"); await f.getByLabel(/^Name/).fill("Receiving bay");
  await f.getByLabel(/Barcode/).fill("LOC-RCV-1");
  await f.getByRole("button", { name: "Save" }).click();
  log(await page.getByRole("cell", { name: "Receiving bay", exact: true }).waitFor({ timeout: 5000 }).then(() => true, () => false), "receiving location with barcode created from the UI");
  await page.getByRole("button", { name: "Edit RCV-1" }).click();
  f = page.getByRole("form", { name: "Edit location" });
  await f.getByLabel(/^Name/).fill("Receiving bay 1"); await f.getByRole("button", { name: "Save" }).click();
  log(await page.getByRole("cell", { name: "Receiving bay 1", exact: true }).waitFor({ timeout: 5000 }).then(() => true, () => false), "location edited from the UI");
  await page.getByRole("button", { name: "Collapse sidebar" }).click();
  log(await page.locator("nav.sidebar.collapsed").count() === 1, "sidebar collapses in a real browser");
  await page.getByLabel("Theme").selectOption("dark");
  log((await page.evaluate(() => getComputedStyle(document.body).backgroundColor)) === "rgb(10, 21, 48)", "dark theme applies (navy background)");
  const expected = "403 POST /api/v1/auth/login/"; // the server asking for the TOTP code, exactly once
  const rest = [...apiErrors]; const i = rest.indexOf(expected); if (i >= 0) rest.splice(i, 1);
  log(i >= 0 && rest.length === 0, "only API error is the single expected MFA prompt" + (rest.length ? ": " + rest.join(", ") : ""));
  await browser.close();
})().catch((e) => { console.error("E2E crashed:", e.message); process.exit(2); });
