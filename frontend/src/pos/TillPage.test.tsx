import "fake-indexeddb/auto";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TillPage from "./TillPage";
import { resetDb } from "./db";
import { allSales, saveSale } from "./queue";
import { saveShift, allShifts } from "./shifts";
import { saveCustomers, saveRoster, saveVariants, setToken, type Variant } from "./store";

const HASH = "pbkdf2_sha256$1000$saltysaltsalty16$LYlWobxAXvymtv8/uTNM7CzekoT4MChLqnRQ9I/x02U="; // PIN 739152
const v = (id: number, sku: string, price: string | null, extra: Partial<Variant> = {}): Variant => ({
  id, sku, name: "", product_name: `Product ${sku}`, unit: "PCS", kind: "goods", track_batches: false, track_expiry: false,
  is_active: true, barcodes: [], price, price_list_id: price ? 1 : null, ...extra });
const future = () => new Date(Date.now() + 86_400_000).toISOString();

async function seed(opts: { shift?: boolean; maxDiscount?: string; vat?: { enabled: boolean; rate: string } } = {}) {
  await setToken("aso_dev_token");
  if (opts.shift !== false) await saveShift({ id: "seed-shift", opened_at: "2026-01-01T00:00:00.000Z", opening_float: "0.0000", open_cashier: 7, open_sent: true, close_sent: false });
  await saveRoster({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future(), fetched_at: new Date().toISOString(), max_discount_percent: opts.maxDiscount ?? "0", vat: opts.vat });
  await saveVariants([v(1, "RICE-1", "10", { barcodes: ["6001"], product_name: "Rice" }), v(2, "OIL-1", null, { product_name: "Palm oil" })]);
}
const offline = () => vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
async function signedIn() {
  const u = userEvent.setup();
  render(<TillPage />);
  await screen.findByRole("option", { name: "Ada" });
  await u.selectOptions(screen.getByLabelText("Cashier"), "7");
  await u.type(screen.getByLabelText("PIN"), "739152");
  await u.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByLabelText("Scan or search");
  return u;
}

beforeEach(async () => { await resetDb(); vi.unstubAllGlobals(); offline(); });

describe("pairing", () => {
  it("an unpaired till asks for its token, stores it and syncs", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      calls.push(url);
      const body = url.includes("/cashiers/") ? { cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future() }
        : url.includes("/catalog/") ? { results: [v(1, "A", "10")], next_after: null } : { results: [] };
      return new Response(JSON.stringify(body), { status: 200 });
    }));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.type(await screen.findByLabelText("Device token"), "aso_dev_token");
    await u.click(screen.getByRole("button", { name: "Pair till" }));
    expect(await screen.findByRole("form", { name: "Cashier sign in" })).toBeInTheDocument();
    expect(await screen.findByRole("option", { name: "Ada" })).toBeInTheDocument();
    expect(calls.some((c) => c.includes("/catalog/"))).toBe(true);
  });

  it("a bad token is reported and the till stays unpaired", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 401 })));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.type(await screen.findByLabelText("Device token"), "nope");
    await u.click(screen.getByRole("button", { name: "Pair till" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid or revoked/);
  });
});

describe("cashier sign-in", () => {
  it("works with no internet, and a wrong PIN is refused", async () => {
    await seed();
    const u = userEvent.setup();
    render(<TillPage />);
    await screen.findByRole("option", { name: "Ada" });
    await u.selectOptions(screen.getByLabelText("Cashier"), "7");
    await u.type(screen.getByLabelText("PIN"), "000000");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong PIN.");
    await u.type(screen.getByLabelText("PIN"), "739152");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByLabelText("Scan or search")).toBeInTheDocument();
  });

  it("an expired roster says to connect and sync", async () => {
    await seed();
    await saveRoster({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: new Date(Date.now() - 1000).toISOString(), fetched_at: "" });
    const u = userEvent.setup();
    render(<TillPage />);
    await screen.findByRole("option", { name: "Ada" });
    await u.selectOptions(screen.getByLabelText("Cashier"), "7");
    await u.type(screen.getByLabelText("PIN"), "739152");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/expired/);
  });

  it("with no enrolled cashiers it says what to do", async () => {
    await setToken("t");
    await saveRoster({ cashiers: [], valid_until: future(), fetched_at: "" });
    render(<TillPage />);
    expect(await screen.findByText(/No cashier on this till has a PIN/)).toBeInTheDocument();
  });
});

describe("selling", () => {
  it("scan a barcode, take cash, and the sale is saved on the till even with no internet", async () => {
    await seed();
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    expect(await screen.findByText("Total 10.00")).toBeInTheDocument();
    await u.type(screen.getByLabelText("Quantity RICE-1"), "{Backspace}3"); // 3 × 10
    expect(await screen.findByText("Total 30.00")).toBeInTheDocument();
    const pay = screen.getByRole("button", { name: "Complete sale" });
    expect(pay).toBeDisabled();
    await u.type(screen.getByLabelText("Amount received"), "20");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(pay).toBeDisabled(); // short of the total
    expect(screen.getByText("10.00", { selector: "strong" })).toBeInTheDocument(); // still to pay
    await u.type(screen.getByLabelText("Amount received"), "30");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(screen.getByText("Change", { exact: false })).toHaveTextContent("Change 20.00");
    await u.click(pay);
    expect(await screen.findByText(/Sale of 30.00 saved. Give change 20.00/)).toBeInTheDocument();
    expect(screen.getByText("Empty. Scan or search to add items.")).toBeInTheDocument();
    const sales = await allSales();
    expect(sales).toHaveLength(1);
    expect(sales[0]).toMatchObject({ status: "pending", total: "30.0000" });
    expect(sales[0].body).toMatchObject({ cashier: 7, payments: [{ method: "cash", amount: "30.0000" }], lines: [{ variant: 1, quantity: "3", unit_price: "10", tax_rate: "0" }] });
    expect(await screen.findByText("1 waiting to send")).toBeInTheDocument();
  });

  it("a split sale: card with approval code, then cash with change; recorded net of change", async () => {
    await seed();
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    await u.type(screen.getByLabelText("Quantity RICE-1"), "{Backspace}3"); // 30
    await u.selectOptions(screen.getByLabelText("Payment method"), "card");
    await u.type(screen.getByLabelText("Amount received"), "12.50");
    await u.type(screen.getByLabelText("Card approval code"), "AUTH9");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(screen.getByRole("list", { name: "Payments taken" })).toHaveTextContent("Card 12.50 · AUTH9");
    await u.selectOptions(screen.getByLabelText("Payment method"), "cash");
    await u.type(screen.getByLabelText("Amount received"), "20");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    await u.click(screen.getByRole("button", { name: "Complete sale" }));
    expect(await screen.findByText(/Give change 2.50/)).toBeInTheDocument();
    const [sale] = await allSales();
    expect(sale.body.payments).toEqual([{ method: "cash", amount: "17.5000" }, { method: "card", amount: "12.5000", reference: "AUTH9" }]);
  });

  it("card cannot be more than the balance, and a payment can be removed", async () => {
    await seed();
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}"); // 10
    await u.selectOptions(screen.getByLabelText("Payment method"), "transfer");
    await u.type(screen.getByLabelText("Amount received"), "11");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(await screen.findByText(/Only cash gives change/)).toBeInTheDocument();
    await u.clear(screen.getByLabelText("Amount received"));
    await u.click(screen.getByRole("button", { name: "Fill balance" }));
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(screen.getByText("Paid in full.")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Remove Bank transfer payment" }));
    expect(screen.getByRole("button", { name: "Complete sale" })).toBeDisabled();
  });

  it("scanning the same item twice raises the quantity", async () => {
    await seed();
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    expect(await screen.findByText("Total 20.00")).toBeInTheDocument();
    expect(screen.getByLabelText("Quantity RICE-1")).toHaveValue("2");
  });

  it("an item no price list covers needs a price keyed in before it can be paid", async () => {
    await seed();
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "OIL-1{Enter}");
    expect(await screen.findByText(/Enter a price/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Complete sale" })).toBeNull(); // no total until every line has a price
    await u.type(screen.getByLabelText("Price OIL-1"), "12.50");
    expect(await screen.findByText("Total 12.50")).toBeInTheDocument();
  });

  it("several matches are listed to pick from; nothing found says so", async () => {
    await seed();
    await saveVariants([v(1, "RICE-1", "10", { product_name: "Rice" }), v(3, "RICE-2", "12", { product_name: "Rice brown" })]);
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "rice{Enter}");
    const list = await screen.findByRole("list", { name: "Matches" });
    await u.click(within(list).getByRole("button", { name: /RICE-2/ }));
    expect(await screen.findByText("Total 12.00")).toBeInTheDocument();
    await u.type(screen.getByLabelText("Scan or search"), "zzz{Enter}");
    expect(await screen.findByText(/Nothing found for “zzz”/)).toBeInTheDocument();
  });

  it("a zero or blank quantity cannot be paid", async () => {
    await seed();
    const u = await signedIn();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    await u.clear(screen.getByLabelText("Quantity RICE-1"));
    expect(screen.queryByLabelText("Amount received")).toBeNull(); // nothing owed, nothing to take
    const done = screen.queryByRole("button", { name: "Complete sale" });
    if (done) expect(done).toBeDisabled();
  });

  it("sign out returns to the PIN screen", async () => {
    await seed();
    const u = await signedIn();
    await u.click(screen.getByRole("button", { name: /Sign out Ada/ }));
    expect(await screen.findByRole("form", { name: "Cashier sign in" })).toBeInTheDocument();
  });
});

describe("sync status", () => {
  it("shows offline, pending and sent/rejected sales with the server's reason", async () => {
    await seed();
    const base = { body: {} as never, created: new Date().toISOString(), total: "10.0000" };
    await saveSale({ ...base, id: "a", status: "pending" });
    await saveSale({ ...base, id: "b", status: "synced", receipt_no: "T01/000001", created: new Date(Date.now() + 1000).toISOString() });
    await saveSale({ ...base, id: "c", status: "rejected", code: "insufficient_stock", detail: "Not enough stock.", created: new Date(Date.now() + 2000).toISOString() });
    const u = userEvent.setup();
    render(<TillPage />);
    expect(await screen.findByText("1 waiting to send")).toBeInTheDocument();
    await u.click(await screen.findByRole("button", { name: "1 need attention" }));
    expect(await screen.findByText("Not enough stock.")).toBeInTheDocument();
    expect(screen.getByText("T01/000001")).toBeInTheDocument();
    expect(screen.getByText("Needs attention")).toBeInTheDocument();
  });

  it("Sync now uploads waiting sales and reports it", async () => {
    await seed();
    const base = { body: { client_txn_id: "a" } as never, created: new Date().toISOString(), total: "10.0000" };
    await saveSale({ ...base, id: "a", status: "pending" });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = url.includes("/sales/") ? { results: [{ client_txn_id: "a", status: "created", sale_id: 1, receipt_no: "T01/000001" }] }
        : url.includes("/cashiers/") ? { cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future() } : { results: [v(1, "RICE-1", "10")], next_after: null };
      return new Response(JSON.stringify(body), { status: 200 });
    }));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.click(await screen.findByRole("button", { name: "Sync now" }));
    expect(await screen.findByText(/Synced. 1 sale\(s\) sent/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("0 waiting to send")).toBeInTheDocument());
  });

  it("Sync now with no connection says the sales are safe", async () => {
    await seed();
    const u = userEvent.setup();
    render(<TillPage />);
    await u.click(await screen.findByRole("button", { name: "Sync now" }));
    expect(await screen.findByText(/Sales are safe on this till/)).toBeInTheDocument();
  });
});

describe("shifts", () => {
  async function signIn() {
    const u = userEvent.setup();
    render(<TillPage />);
    await screen.findByRole("option", { name: "Ada" });
    await u.selectOptions(screen.getByLabelText("Cashier"), "7");
    await u.type(screen.getByLabelText("PIN"), "739152");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    return u;
  }

  it("selling is blocked until a shift is opened with a counted float, even offline", async () => {
    await seed({ shift: false });
    const u = await signIn();
    expect(await screen.findByRole("form", { name: "Open shift" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Scan or search")).toBeNull();
    await u.type(screen.getByLabelText("Opening float"), "-5");
    await u.click(screen.getByRole("button", { name: "Open shift" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/zero or more/);
    await u.clear(screen.getByLabelText("Opening float"));
    await u.type(screen.getByLabelText("Opening float"), "50");
    await u.click(screen.getByRole("button", { name: "Open shift" }));
    expect(await screen.findByLabelText("Scan or search")).toBeInTheDocument();
    const [sh] = await allShifts();
    expect(sh).toMatchObject({ opening_float: "50.0000", open_cashier: 7, open_sent: false });
  });

  it("closing shows the expected cash from cash sales only, and the variance", async () => {
    await seed({ shift: false });
    await saveShift({ id: "s1", opened_at: "2026-01-01T00:00:00.000Z", opening_float: "50.0000", open_cashier: 7, open_sent: true, close_sent: false });
    const body = (id: string, method: string, amount: string) => ({ client_txn_id: id, sold_at: new Date().toISOString(), cashier: 7, lines: [], payments: [{ method, amount }] });
    await saveSale({ id: "a", status: "pending", created: "x", total: "20.0000", body: body("a", "cash", "20.0000") });
    await saveSale({ id: "b", status: "pending", created: "y", total: "99.0000", body: body("b", "card", "99.0000") });
    const u = await signIn();
    await u.click(await screen.findByRole("button", { name: "Close shift" }));
    expect(await screen.findByText(/₦70|70\.00|70/)).toBeInTheDocument(); // 50 float + 20 cash, card ignored
    await u.type(screen.getByLabelText("Cash counted"), "65");
    expect(await screen.findByText(/Short by/)).toBeInTheDocument();
    await u.click(within(screen.getByRole("form", { name: "Close shift" })).getByRole("button", { name: "Close shift" }));
    await waitFor(async () => expect((await allShifts())[0]).toMatchObject({ counted: "65.0000", close_sent: false }));
    expect(await screen.findByRole("form", { name: "Open shift" })).toBeInTheDocument(); // a new shift must be opened to sell again
  });

  it("shift events upload after sales, once, and the server's variance is shown", async () => {
    await seed({ shift: false });
    await saveShift({ id: "s1", opened_at: "2026-01-01T00:00:00.000Z", opening_float: "10.0000", open_cashier: 7, open_sent: false, close_sent: false,
      closed_at: "2026-01-01T09:00:00.000Z", close_cashier: 7, counted: "10.0000" });
    const sent: { url: string; body?: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      sent.push({ url, body: init?.body as string });
      if (url.endsWith("/shifts/")) return new Response(JSON.stringify({ results: [
        { client_shift_id: "s1", event: "open", status: "created" }, { client_shift_id: "s1", event: "close", status: "created", expected_cash: "10.0000", variance: "0.0000" }] }), { status: 200 });
      if (url.includes("/cashiers/")) return new Response(JSON.stringify({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future() }), { status: 200 });
      return new Response(JSON.stringify({ results: [], next_after: null }), { status: 200 });
    }));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.click(await screen.findByRole("button", { name: "Sync now" }));
    await waitFor(async () => expect((await allShifts())[0]).toMatchObject({ open_sent: true, close_sent: true, server_variance: "0.0000" }));
    const call = sent.find((c) => c.url.endsWith("/shifts/"))!;
    expect(JSON.parse(call.body!).events.map((e: { event: string }) => e.event)).toEqual(["open", "close"]);
    expect(sent.findIndex((c) => c.url.endsWith("/sales/"))).toBeLessThan(sent.findIndex((c) => c.url.endsWith("/shifts/")));
  });

  it("a refused shift event is shown as needing attention", async () => {
    await seed({ shift: false });
    await saveShift({ id: "s1", opened_at: "2026-01-01T00:00:00.000Z", opening_float: "10.0000", open_cashier: 7, open_sent: false, close_sent: false });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("/shifts/")
      ? new Response(JSON.stringify({ results: [{ client_shift_id: "s1", event: "open", status: "rejected", code: "shift_already_open", detail: "This till already has an open shift. Close it first." }] }), { status: 200 })
      : url.includes("/cashiers/") ? new Response(JSON.stringify({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future() }), { status: 200 })
      : new Response(JSON.stringify({ results: [], next_after: null }), { status: 200 })));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.click(await screen.findByRole("button", { name: "Sync now" }));
    expect(await screen.findByRole("button", { name: /1 need attention/ })).toBeInTheDocument();
  });
});

describe("discounts", () => {
  async function ready(maxDiscount: string) {
    await seed({ maxDiscount });
    const u = userEvent.setup();
    render(<TillPage />);
    await screen.findByRole("option", { name: "Ada" });
    await u.selectOptions(screen.getByLabelText("Cashier"), "7");
    await u.type(screen.getByLabelText("PIN"), "739152");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    await u.type(await screen.findByLabelText("Scan or search"), "6001{Enter}"); // one RICE-1 at 10
    return u;
  }

  it("no discount column when the company allows none", async () => {
    await ready("0");
    expect(screen.queryByLabelText("Discount % RICE-1")).toBeNull();
  });

  it("a discount lowers the line, is sent to the server, and clears payments already keyed", async () => {
    const u = await ready("20");
    await u.type(screen.getByLabelText("Amount received"), "10");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(screen.getByText("Paid in full.")).toBeInTheDocument();
    await u.type(screen.getByLabelText("Discount % RICE-1"), "10");
    expect(screen.getByText("Total 9.00")).toBeInTheDocument();
    expect(screen.queryByText("Paid in full.")).toBeNull(); // payments were cleared because the total moved
    await u.type(screen.getByLabelText("Amount received"), "9");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    await u.click(screen.getByRole("button", { name: "Complete sale" }));
    const [sale] = await allSales();
    expect(sale.body.lines[0]).toMatchObject({ discount_percent: "10", unit_price: "10" });
    expect(sale.total).toBe("9.0000");
  });

  it("a discount above the limit blocks the sale and says why", async () => {
    const u = await ready("5");
    await u.type(screen.getByLabelText("Discount % RICE-1"), "6");
    expect(await screen.findByRole("alert")).toHaveTextContent(/at most 5%/);
    expect(screen.queryByLabelText("Amount received")).toBeInTheDocument();
    await u.type(screen.getByLabelText("Amount received"), "10");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    expect(screen.getByRole("button", { name: "Complete sale" })).toBeDisabled();
  });
});

describe("refused sales on the till", () => {
  const refused = (id: string) => ({ id, status: "rejected" as const, created: "2026-11-15T10:00:00.000Z", total: "10.0000", code: "discount_too_high", detail: "Line 1: a 10% discount is more than this company allows (0%).",
    body: { client_txn_id: id, sold_at: "2026-11-15T10:00:00.000Z", cashier: 7, lines: [], payments: [] } });

  it("a refused sale says why and what to do, and Try again puts it back to be sent, keeping its id", async () => {
    await seed();
    await saveSale(refused("keep-me"));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.click(await screen.findByRole("button", { name: /1 need attention/ }));
    expect(await screen.findByText(/more than this company allows/)).toBeInTheDocument();
    expect(screen.getByText(/A manager can raise the limit/)).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(async () => expect((await allSales())[0]).toMatchObject({ id: "keep-me", status: "pending", body: { client_txn_id: "keep-me" } }));
    expect((await allSales())[0].code).toBeUndefined();
  });

  it("a sale the office dismissed stops needing attention and shows the reason", async () => {
    await seed();
    await saveSale({ ...refused("gone"), status: "pending", code: undefined, detail: undefined });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("/sales/")
      ? new Response(JSON.stringify({ results: [{ client_txn_id: "gone", status: "dismissed", detail: "Goods back on shelf" }] }), { status: 200 })
      : url.includes("/cashiers/") ? new Response(JSON.stringify({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future() }), { status: 200 })
      : new Response(JSON.stringify({ results: [], next_after: null }), { status: 200 })));
    const u = userEvent.setup();
    render(<TillPage />);
    await u.click(await screen.findByRole("button", { name: "Sync now" }));
    await waitFor(async () => expect((await allSales())[0]).toMatchObject({ status: "dismissed", detail: "Goods back on shelf" }));
    expect(screen.queryByRole("button", { name: /need attention/ })).toBeNull();
  });

  it("after a sale, Print receipt shows it with the change and a provisional number", async () => {
    await seed();
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    const u = userEvent.setup();
    render(<TillPage />);
    await screen.findByRole("option", { name: "Ada" });
    await u.selectOptions(screen.getByLabelText("Cashier"), "7");
    await u.type(screen.getByLabelText("PIN"), "739152");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    await u.type(await screen.findByLabelText("Scan or search"), "6001{Enter}"); // 10
    await u.type(screen.getByLabelText("Amount received"), "20");
    await u.click(screen.getByRole("button", { name: "Add payment" }));
    await u.click(screen.getByRole("button", { name: "Complete sale" }));
    await u.click(await screen.findByRole("button", { name: "Print receipt" }));
    expect(await screen.findByText(/PROVISIONAL RECEIPT/)).toBeInTheDocument();
    expect(screen.getByText(/Change given/)).toBeInTheDocument();
    expect(screen.getByText(/Served by Ada/)).toBeInTheDocument();
    await u.click(screen.getAllByRole("button", { name: "Print receipt" })[0]);
    await vi.waitFor(() => expect(print).toHaveBeenCalled());
  });

  describe("voiding and clearing", () => {
    const sent = (extra = {}) => saveSale({ id: "v1", status: "synced", receipt_no: "T01/000001", created: new Date().toISOString(), total: "10.0000",
      body: { client_txn_id: "v1", sold_at: new Date().toISOString(), cashier: 7, lines: [], payments: [{ method: "cash", amount: "10.0000" }] }, ...extra });

    it("Clear cart empties the cart", async () => {
      await seed();
      const u = await signedIn();
      await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
      await u.click(await screen.findByRole("button", { name: "Clear cart" }));
      expect(await screen.findByText(/Empty\. Scan or search/)).toBeInTheDocument();
    });

    it("a manager PIN and a reason void a sent sale; it shows as voided and its cash leaves the drawer", async () => {
      await seed(); await sent();
      const calls: { url: string; body: Record<string, unknown> }[] = [];
      vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, body: JSON.parse(String(init?.body)) });
        return new Response(JSON.stringify({ reference: "VOID/000001", total: "10.0000" }), { status: 200 });
      }));
      const u = await signedIn();
      await u.click(screen.getByRole("button", { name: "Sales" }));
      await u.click(await screen.findByRole("button", { name: /^Void / }));
      await u.selectOptions(screen.getByLabelText("Authorised by (manager)"), "7");
      await u.type(screen.getByLabelText("Manager PIN"), "739152");
      await u.type(screen.getByLabelText("Reason"), "Wrong item");
      await u.click(screen.getByRole("button", { name: "Void sale" }));
      expect(await screen.findByText("VOID/000001")).toBeInTheDocument();
      expect(screen.getByText("Voided")).toBeInTheDocument();
      expect(calls[0].url).toContain("/void/");
      expect(calls[0].body).toMatchObject({ client_txn_id: "v1", manager: 7, pin: "739152", reason: "Wrong item", client_key: "void-v1" });
      expect((await allSales())[0].status).toBe("voided");
      expect(screen.queryByRole("button", { name: /^Void / })).toBeNull();
    });

    it("a refused PIN shows the server's words and the sale stays sent", async () => {
      await seed(); await sent();
      vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ code: "invalid_pin", detail: "Manager PIN not accepted." }), { status: 400 })));
      const u = await signedIn();
      await u.click(screen.getByRole("button", { name: "Sales" }));
      await u.click(await screen.findByRole("button", { name: /^Void / }));
      await u.selectOptions(screen.getByLabelText("Authorised by (manager)"), "7");
      await u.type(screen.getByLabelText("Manager PIN"), "000000");
      await u.type(screen.getByLabelText("Reason"), "x");
      await u.click(screen.getByRole("button", { name: "Void sale" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Manager PIN not accepted.");
      expect((await allSales())[0].status).toBe("synced");
    });

    it("unsent sales and sales from an earlier shift offer no Void button", async () => {
      await seed();
      await saveSale({ id: "p", status: "pending", created: new Date().toISOString(), total: "5.0000", body: { client_txn_id: "p", sold_at: new Date().toISOString(), cashier: 7, lines: [], payments: [] } });
      await sent({ id: "old", body: { client_txn_id: "old", sold_at: "2025-12-31T00:00:00.000Z", cashier: 7, lines: [], payments: [] } });
      const u = await signedIn();
      await u.click(screen.getByRole("button", { name: "Sales" }));
      await screen.findByText("Sales on this till");
      expect(screen.queryByRole("button", { name: /^Void / })).toBeNull();
    });
  });

  describe("customers and loyalty", () => {
    async function ring(u: ReturnType<typeof userEvent.setup>) {
      await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}"); // 10
      await u.type(screen.getByLabelText("Amount received"), "10");
      await u.click(screen.getByRole("button", { name: "Add payment" }));
    }

    it("offers no customer box while the company has no earning rule", async () => {
      await seed();
      await signedIn();
      expect(screen.queryByLabelText("Customer phone (for loyalty points)")).toBeNull();
    });

    it("finds a customer by phone offline, shows the points, sends the customer with the sale and prints them", async () => {
      await seed();
      await saveCustomers([{ id: 4, name: "Chi", phone: "+2348031234567" }], { earn_points: 1, per_amount: "2.0000" });
      const u = await signedIn();
      await u.type(await screen.findByLabelText("Customer phone (for loyalty points)"), "0803 123 4567");
      await u.click(screen.getByRole("button", { name: "Find customer" }));
      expect(await screen.findByText("Chi")).toBeInTheDocument();
      await ring(u);
      expect(await screen.findByText("This sale earns 5 points.")).toBeInTheDocument();
      await u.click(screen.getByRole("button", { name: "Complete sale" }));
      const [sale] = await allSales();
      expect(sale.body.customer).toBe(4);
      expect(sale.points).toBe(5);
      await u.click(await screen.findByRole("button", { name: "Print receipt" }));
      expect(await screen.findByText(/Chi: 5 loyalty points earned/)).toBeInTheDocument();
    });

    it("an unknown number says so and the sale can still go ahead with no customer", async () => {
      await seed();
      await saveCustomers([], { earn_points: 1, per_amount: "1.0000" });
      const u = await signedIn();
      await u.type(await screen.findByLabelText("Customer phone (for loyalty points)"), "0803 000 0000");
      await u.click(screen.getByRole("button", { name: "Find customer" }));
      expect(await screen.findByText(/No customer with the number/)).toBeInTheDocument();
      await ring(u);
      await u.click(screen.getByRole("button", { name: "Complete sale" }));
      expect((await allSales())[0].body.customer).toBeUndefined();
    });
  });

  describe("VAT", () => {
    it("standard products carry the company rate, zero-rated and exempt carry none, and the cart shows the split", async () => {
      await seed({ vat: { enabled: true, rate: "7.5" } });
      await saveVariants([v(1, "RICE-1", "100", { barcodes: ["6001"], vat_class: "standard" }), v(2, "BREAD-1", "40", { barcodes: ["6002"], vat_class: "zero" }), v(3, "LAND-1", "10", { barcodes: ["6003"], vat_class: "exempt" })]);
      const u = await signedIn();
      for (const code of ["6001", "6002", "6003"]) await u.type(screen.getByLabelText("Scan or search"), `${code}{Enter}`);
      expect(await screen.findByText(/Subtotal .*150.* · VAT .*7\.50/)).toBeInTheDocument();
      expect(screen.getByText(/Total .*157\.50/)).toBeInTheDocument();
    });

    it("charges no VAT when the company has not switched it on, whatever the product class", async () => {
      await seed({ vat: { enabled: false, rate: "7.5" } });
      await saveVariants([v(1, "RICE-1", "100", { barcodes: ["6001"], vat_class: "standard" })]);
      const u = await signedIn();
      await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
      expect(await screen.findByText(/Total .*100\.00/)).toBeInTheDocument();
      expect(screen.queryByText(/VAT/)).toBeNull();
    });
  });
});
