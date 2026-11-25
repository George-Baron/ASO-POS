import "fake-indexeddb/auto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { format, mul, parse, percent } from "./decimal";
import { newLine, totals } from "./cart";
import { resetDb } from "./db";
import { pinMatches } from "./pin";
import { allSales, enqueueSale, pendingSales } from "./queue";
import { MAX_FAILURES, SignInError, signIn } from "./session";
import { findVariants, getToken, saveRoster, saveVariants, setToken, type Variant } from "./store";
import { DeviceAuthError, OfflineError, syncAll, syncCatalogue, uploadSales } from "./sync";

// produced by the server's own hasher: PBKDF2PasswordHasher().encode("739152", "saltysaltsalty16", iterations=1000)
const HASH = "pbkdf2_sha256$1000$saltysaltsalty16$LYlWobxAXvymtv8/uTNM7CzekoT4MChLqnRQ9I/x02U=";
const v = (id: number, sku: string, price: string | null, extra: Partial<Variant> = {}): Variant => ({
  id, sku, name: "", product_name: `Product ${sku}`, unit: "PCS", kind: "goods", track_batches: false, track_expiry: false,
  is_active: true, barcodes: [], price, price_list_id: price ? 1 : null, ...extra });

beforeEach(async () => { await resetDb(); vi.unstubAllGlobals(); });

describe("exact money", () => {
  it("parses, formats and rounds half up like the server", () => {
    expect(format(parse("10"))).toBe("10.0000");
    expect(format(parse("0.00005"))).toBe("0.0001");   // 5th digit 5 rounds up
    expect(format(parse("0.00004"))).toBe("0.0000");
    expect(format(mul(parse("3"), parse("19.99")))).toBe("59.9700");
    expect(format(mul(parse("0.3333"), parse("3")))).toBe("0.9999");
    expect(format(percent(parse("10.00"), parse("7.5")))).toBe("0.7500");
    expect(format(percent(parse("0.01"), parse("7.5")))).toBe("0.0008"); // 0.00075 → 0.0008
    expect(() => parse("abc")).toThrow();
  });

  it("totals add up per line, tax per line, with no floating point drift", () => {
    const t = totals([newLine(v(1, "A", "0.10"), "3"), newLine(v(2, "B", "0.20"), "3", "7.5")]);
    expect(t.subtotal).toBe("0.9000"); // 0.1*3 + 0.2*3 would be 0.9000000000000001 in floats
    expect(t.lines.map((l) => l.tax)).toEqual(["0.0000", "0.0450"]);
    expect(t.total).toBe("0.9450");
  });

  it("refuses to total a line with no price", () => {
    expect(() => totals([newLine(v(1, "A", null))])).toThrow(/price/);
  });
});

describe("PIN check", () => {
  it("accepts the right PIN and rejects wrong ones and malformed hashes", async () => {
    expect(await pinMatches("739152", HASH)).toBe(true);
    expect(await pinMatches("739153", HASH)).toBe(false);
    expect(await pinMatches("739152", "md5$abc$def")).toBe(false);
    expect(await pinMatches("739152", "")).toBe(false);
  });
});

describe("offline sign-in", () => {
  const roster = (valid_until: string) => saveRoster({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until, fetched_at: new Date().toISOString() });
  const future = () => new Date(Date.now() + 86_400_000).toISOString();

  it("signs in with the right PIN, with no network at all", async () => {
    vi.stubGlobal("fetch", vi.fn(() => { throw new Error("no network"); }));
    await roster(future());
    expect(await signIn(7, "739152")).toEqual({ id: 7, name: "Ada" });
  });

  it("needs a downloaded roster, and refuses once it has expired", async () => {
    await expect(signIn(7, "739152")).rejects.toMatchObject({ code: "roster_missing" });
    await roster(new Date(Date.now() - 1000).toISOString());
    await expect(signIn(7, "739152")).rejects.toMatchObject({ code: "roster_expired" });
  });

  it("wrong PIN and unknown cashier look the same", async () => {
    await roster(future());
    await expect(signIn(7, "000000")).rejects.toMatchObject({ code: "invalid_pin" });
    await expect(signIn(99, "739152")).rejects.toMatchObject({ code: "invalid_pin" });
  });

  it("locks after five wrong PINs even for the right PIN, and unlocks after 15 minutes", async () => {
    await roster(future());
    for (let i = 0; i < MAX_FAILURES; i++) await expect(signIn(7, "000000")).rejects.toBeInstanceOf(SignInError);
    await expect(signIn(7, "739152")).rejects.toMatchObject({ code: "locked" });
    expect(await signIn(7, "739152", new Date(Date.now() + 16 * 60_000))).toMatchObject({ id: 7 });
  });

  it("a right PIN resets the failure count", async () => {
    await roster(future());
    for (let i = 0; i < MAX_FAILURES - 1; i++) await expect(signIn(7, "000000")).rejects.toBeInstanceOf(SignInError);
    await signIn(7, "739152");
    for (let i = 0; i < MAX_FAILURES - 1; i++) await expect(signIn(7, "000000")).rejects.toBeInstanceOf(SignInError);
    expect(await signIn(7, "739152")).toMatchObject({ id: 7 });
  });
});

describe("catalogue lookup", () => {
  it("finds by barcode or SKU exactly, by name loosely, and never returns inactive items", async () => {
    await saveVariants([v(1, "RICE-1", "10", { barcodes: ["6001"], product_name: "Long grain rice" }), v(2, "RICE-2", "12", { product_name: "Brown rice", is_active: false }),
      v(3, "OIL-1", null, { product_name: "Palm oil" })]);
    expect((await findVariants("6001")).map((x) => x.id)).toEqual([1]);
    expect((await findVariants("oil-1")).map((x) => x.id)).toEqual([3]);
    expect((await findVariants("rice")).map((x) => x.id)).toEqual([1]);
    expect(await findVariants("   ")).toEqual([]);
  });
});

describe("selling offline", () => {
  it("a sale is saved on the till as pending and needs no network", async () => {
    vi.stubGlobal("fetch", vi.fn(() => { throw new Error("no network"); }));
    const s = await enqueueSale({ cashier: 7, cart: [newLine(v(1, "A", "10"), "2")], payments: [{ method: "cash", amount: "20" }] });
    expect(s.total).toBe("20.0000");
    expect((await pendingSales()).map((x) => x.id)).toEqual([s.id]);
    expect(s.body.lines).toEqual([{ variant: 1, quantity: "2", unit_price: "10", tax_rate: "0", discount_percent: "0" }]);
  });

  it("refuses payments that do not equal the total, saving nothing", async () => {
    await expect(enqueueSale({ cashier: 7, cart: [newLine(v(1, "A", "10"))], payments: [{ method: "cash", amount: "9.9999" }] })).rejects.toThrow(/equal the total/);
    expect(await allSales()).toEqual([]);
  });

  it("each sale gets its own id", async () => {
    const a = await enqueueSale({ cashier: 7, cart: [newLine(v(1, "A", "10"))], payments: [{ method: "cash", amount: "10" }] });
    const b = await enqueueSale({ cashier: 7, cart: [newLine(v(1, "A", "10"))], payments: [{ method: "cash", amount: "10" }] });
    expect(a.id).not.toBe(b.id);
  });
});

function fakeServer(handler: (path: string, body: unknown) => { status: number; body: unknown } | "offline") {
  const calls: { path: string; auth: string | null; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(init.body as string) : undefined;
    const auth = new Headers(init?.headers).get("Authorization");
    calls.push({ path: url, auth, body });
    const r = handler(url.replace("/api/v1/devices/sync", ""), body);
    if (r === "offline") throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify(r.body), { status: r.status });
  }));
  return calls;
}
const sell = (price = "10") => enqueueSale({ cashier: 7, cart: [newLine(v(1, "A", price))], payments: [{ method: "cash", amount: price }] });

describe("uploading the queue", () => {
  beforeEach(async () => { await setToken("aso_dev_token"); });

  it("marks sales synced with their receipt numbers, using the device token", async () => {
    const a = await sell(), b = await sell();
    const calls = fakeServer((_p, body) => ({ status: 200, body: { results: (body as { sales: { client_txn_id: string }[] }).sales.map((s, i) => ({ client_txn_id: s.client_txn_id, status: "created", sale_id: i + 1, receipt_no: `T01/00000${i + 1}` })) } }));
    expect(await uploadSales()).toEqual({ synced: 2, rejected: 0, left: 0 });
    expect(calls[0].auth).toBe("Device aso_dev_token");
    const sales = await allSales();
    expect(sales.every((x) => x.status === "synced" && /^T01\/00000[12]$/.test(x.receipt_no ?? ""))).toBe(true);
    expect(new Set(sales.map((x) => x.id))).toEqual(new Set([a.id, b.id]));
  });

  it("keeps a rejected sale with the server's reason instead of dropping or retrying it forever", async () => {
    const a = await sell();
    fakeServer((_p, body) => ({ status: 200, body: { results: (body as { sales: { client_txn_id: string }[] }).sales.map((s) => ({ client_txn_id: s.client_txn_id, status: "rejected", code: "insufficient_stock", detail: "Not enough stock." })) } }));
    expect(await uploadSales()).toEqual({ synced: 0, rejected: 1, left: 0 });
    expect((await allSales())[0]).toMatchObject({ id: a.id, status: "rejected", code: "insufficient_stock", detail: "Not enough stock." });
    expect(await pendingSales()).toEqual([]);
  });

  it("a dropped connection leaves every sale pending", async () => {
    await sell(); await sell();
    fakeServer(() => "offline");
    await expect(uploadSales()).rejects.toBeInstanceOf(OfflineError);
    expect((await pendingSales()).length).toBe(2);
  });

  it("a revoked token leaves sales pending and says so", async () => {
    await sell();
    fakeServer(() => ({ status: 401, body: { detail: "revoked" } }));
    await expect(uploadSales()).rejects.toBeInstanceOf(DeviceAuthError);
    expect((await pendingSales()).length).toBe(1);
  });

  it("a server error leaves sales pending", async () => {
    await sell();
    fakeServer(() => ({ status: 500, body: {} }));
    await expect(uploadSales()).rejects.toThrow(/Upload failed/);
    expect((await pendingSales()).length).toBe(1);
  });

  it("one unreadable sale does not hold up the others", async () => {
    const good = await sell(), bad = await sell("11");
    fakeServer((_p, body) => {
      const sales = (body as { sales: { client_txn_id: string; payments: { amount: string }[] }[] }).sales;
      if (sales.some((s) => s.payments[0].amount === "11")) return { status: 400, body: {} };
      return { status: 200, body: { results: sales.map((s) => ({ client_txn_id: s.client_txn_id, status: "created", sale_id: 1, receipt_no: "T01/000001" })) } };
    });
    expect(await uploadSales()).toEqual({ synced: 1, rejected: 1, left: 0 });
    const byId = Object.fromEntries((await allSales()).map((s) => [s.id, s.status]));
    expect(byId[good.id]).toBe("synced");
    expect(byId[bad.id]).toBe("rejected");
  });

  it("uploads in batches of 100, oldest first", async () => {
    for (let i = 0; i < 101; i++) await enqueueSale({ cashier: 7, cart: [newLine(v(1, "A", "10"))], payments: [{ method: "cash", amount: "10" }], now: new Date(Date.UTC(2026, 10, 15, 10, 0, i)) });
    const calls = fakeServer((_p, body) => ({ status: 200, body: { results: (body as { sales: { client_txn_id: string }[] }).sales.map((s) => ({ client_txn_id: s.client_txn_id, status: "duplicate", sale_id: 1, receipt_no: "R" })) } }));
    expect(await uploadSales()).toEqual({ synced: 101, rejected: 0, left: 0 });
    expect(calls.map((c) => (c.body as { sales: unknown[] }).sales.length)).toEqual([100, 1]);
  });

  it("an unpaired till refuses to sync", async () => {
    await resetDb();
    await expect(uploadSales()).resolves.toEqual({ synced: 0, rejected: 0, left: 0 }); // nothing to send needs no token
    await sell();
    await expect(uploadSales()).rejects.toBeInstanceOf(DeviceAuthError);
  });
});

describe("downloading", () => {
  beforeEach(async () => { await setToken("aso_dev_token"); });

  it("pages through the whole catalogue and replaces the local copy only when every page arrived", async () => {
    await saveVariants([v(99, "OLD", "1")]);
    fakeServer((p) => p.includes("after=0") ? { status: 200, body: { results: [v(1, "A", "10")], next_after: 1 } } : { status: 200, body: { results: [v(2, "B", null)], next_after: null } });
    expect(await syncCatalogue()).toBe(2);
    expect((await findVariants("b")).map((x) => x.id)).toEqual([2]);
    expect(await findVariants("OLD")).toEqual([]);
  });

  it("a catalogue download that fails midway keeps the old catalogue", async () => {
    await saveVariants([v(99, "OLD", "1")]);
    fakeServer((p) => p.includes("after=0") ? { status: 200, body: { results: [v(1, "A", "10")], next_after: 1 } } : "offline");
    await expect(syncCatalogue()).rejects.toBeInstanceOf(OfflineError);
    expect((await findVariants("OLD")).map((x) => x.id)).toEqual([99]);
  });

  it("syncAll sends sales before it fetches people and products", async () => {
    await sell();
    const calls = fakeServer((p, body) => {
      if (p.startsWith("/sales/")) return { status: 200, body: { results: (body as { sales: { client_txn_id: string }[] }).sales.map((s) => ({ client_txn_id: s.client_txn_id, status: "created", sale_id: 1, receipt_no: "R" })) } };
      if (p.startsWith("/cashiers/")) return { status: 200, body: { cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: new Date(Date.now() + 86_400_000).toISOString() } };
      if (p.startsWith("/customers/")) return { status: 200, body: { rule: { earn_points: 0, per_amount: "0.0000" }, customers: [{ id: 4, name: "Chi", phone: "+2348031234567" }] } };
      return { status: 200, body: { results: [v(1, "A", "10")], next_after: null } };
    });
    const r = await syncAll();
    expect(r).toEqual({ upload: { synced: 1, rejected: 0, left: 0 }, cashiers: 1, customers: 1, products: 1 });
    expect(calls.map((c) => c.path.replace("/api/v1/devices/sync", "").split("?")[0])).toEqual(["/sales/", "/cashiers/", "/customers/", "/catalog/"]);
    expect(await signIn(7, "739152")).toMatchObject({ name: "Ada" });
    expect(await getToken()).toBe("aso_dev_token");
  });
});

import parity from "./parity.json";
describe("parity with the server's arithmetic", () => {
  // 300 random carts totalled by the backend's own rule (Decimal, ROUND_HALF_UP at 4 places, tax per line)
  it("totals match the backend to the last digit", () => {
    for (const c of parity as { lines: string[][]; subtotal: string; tax: string; total: string }[]) {
      const t = totals(c.lines.map(([q, p, r]) => newLine(v(1, "A", p), q, r)));
      expect([t.subtotal, t.tax, t.total]).toEqual([c.subtotal, c.tax, c.total].map((x) => format(parse(x))));
    }
  });
});

import parityDiscount from "./parity-discount.json";
describe("discount parity with the server", () => {
  it("300 carts with line discounts total to the last digit (single rounding)", () => {
    for (const c of parityDiscount as { lines: string[][]; subtotal: string; tax: string; total: string }[]) {
      const t = totals(c.lines.map(([q, p, r, d]) => newLine(v(1, "A", p), q, r, d)));
      expect([t.subtotal, t.tax, t.total]).toEqual([c.subtotal, c.tax, c.total].map((x) => format(parse(x))));
    }
  });
  it("rejects a discount outside 0-100", () => {
    expect(() => totals([newLine(v(1, "A", "10"), "1", "0", "101")])).toThrow(/between 0 and 100/);
    expect(() => totals([newLine(v(1, "A", "10"), "1", "0", "-1")])).toThrow();
  });
});
