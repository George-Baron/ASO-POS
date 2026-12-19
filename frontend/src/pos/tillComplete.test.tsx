import "fake-indexeddb/auto";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TillPage from "./TillPage";
import { resetDb } from "./db";
import { newLine } from "./cart";
import { allSales, enqueueSale, redeemedOn } from "./queue";
import { allEvents, discardHeld, heldCarts, holdCart, pendingEvents, queueEvent, recallCart, voidLine } from "./events";
import { addCashMove, allShifts, approveClose, closeShift, expectedCash, openShift, pendingShiftEvents, applyShiftResults, saveShift } from "./shifts";
import { maxRedeemable, pointsValue } from "./loyalty";
import { saveCustomers, saveRoster, saveVariants, setToken as pair, setToken, type Variant } from "./store";
import { uploadTillEvents } from "./sync";

const HASH = "pbkdf2_sha256$1000$saltysaltsalty16$LYlWobxAXvymtv8/uTNM7CzekoT4MChLqnRQ9I/x02U="; // PIN 739152
const v = (id: number, sku: string, price: string, extra: Partial<Variant> = {}): Variant => ({
  id, sku, name: "", product_name: `Product ${sku}`, unit: "PCS", kind: "goods", track_batches: false, track_expiry: false,
  is_active: true, barcodes: [], price, price_list_id: 1, ...extra });
const future = () => new Date(Date.now() + 86_400_000).toISOString();
const rule = { earn_points: 1, per_amount: "100", value_per_point: "2", offline_daily_cap: 50 };

beforeEach(async () => { await resetDb(); vi.unstubAllGlobals(); vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); })); });

describe("hold and recall", () => {
  it("a held cart is saved, queued once and reserves nothing", async () => {
    await saveVariants([v(1, "A", "10")]);
    const held = await holdCart(7, [newLine(v(1, "A", "10"), "2", "0", "0")]);
    expect((await heldCarts()).map((h) => h.id)).toEqual([held.id]);
    expect((await pendingEvents()).map((e) => e.event)).toEqual(["hold"]);
    await queueEvent("hold", 7, held.id, {}); // same id again
    expect(await pendingEvents()).toHaveLength(1);
    expect(await allSales()).toHaveLength(0);
  });
  it("an empty cart cannot be held", async () => { await expect(holdCart(7, [])).rejects.toThrow(/nothing to hold/); });
  it("recall keeps held prices and warns, or re-prices when accepted", async () => {
    await saveVariants([v(1, "A", "10")]);
    const a = await holdCart(7, [newLine(v(1, "A", "10"), "2", "0", "0")]);
    const b = await holdCart(7, [newLine(v(1, "A", "10"), "1", "0", "0")]);
    await saveVariants([v(1, "A", "12")]); // price changed after the hold
    const keep = await recallCart(a.id, false, 7);
    expect(keep.cart[0].unitPrice).toBe("10");
    expect(keep.warnings).toEqual([{ line: 1, held: "10", current: "12" }]);
    const take = await recallCart(b.id, true, 7);
    expect(take.cart[0].unitPrice).toBe("12");
    expect(take.warnings).toEqual([]);
    await expect(recallCart(a.id, false, 7)).rejects.toThrow(/no longer waiting/);
  });
  it("a discarded hold cannot come back", async () => {
    const h = await holdCart(7, [newLine(v(1, "A", "10"), "1", "0", "0")]);
    await discardHeld(h.id, 7);
    expect(await heldCarts()).toHaveLength(0);
    await expect(recallCart(h.id, false, 7)).rejects.toThrow();
  });
  it("removing a line needs a reason and is recorded", async () => {
    const line = newLine(v(1, "A", "10"), "1", "0", "0");
    await expect(voidLine(7, line, "  ")).rejects.toThrow(/why/);
    await voidLine(7, line, "customer changed mind");
    const e = (await allEvents()).find((x) => x.event === "line_void")!;
    expect(e.body.reason).toBe("customer changed mind");
  });
});

describe("till event sync", () => {
  it("sends once, marks sent, and does not resend after a restart", async () => {
    await setToken("t");
    await holdCart(7, [newLine(v(1, "A", "10"), "1", "0", "0")]);
    const fetchMock = vi.fn(async (_u: string, init?: RequestInit) => {
      const sent = JSON.parse(String(init?.body)).events as { event: string; client_event_id: string }[];
      return new Response(JSON.stringify({ results: sent.map((s) => ({ client_event_id: s.client_event_id, event: s.event, status: "created" })) }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    expect(await uploadTillEvents()).toBe(1);
    expect(await uploadTillEvents()).toBe(0); // nothing pending any more
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  it("an old server without the endpoint is tolerated and events stay queued", async () => {
    await setToken("t");
    await holdCart(7, [newLine(v(1, "A", "10"), "1", "0", "0")]);
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 404 })));
    expect(await uploadTillEvents()).toBe(0);
    expect(await pendingEvents()).toHaveLength(1);
  });
  it("a refused event is kept with its reason and not resent", async () => {
    await setToken("t");
    await holdCart(7, [newLine(v(1, "A", "10"), "1", "0", "0")]);
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init?: RequestInit) => {
      const sent = JSON.parse(String(init?.body)).events as { event: string; client_event_id: string }[];
      return new Response(JSON.stringify({ results: sent.map((s) => ({ client_event_id: s.client_event_id, event: s.event, status: "rejected", code: "x", detail: "no" })) }), { status: 200 });
    }));
    await uploadTillEvents();
    expect(await pendingEvents()).toHaveLength(0);
    expect((await allEvents())[0].rejected?.code).toBe("x");
  });
});

describe("cash in and out, and second-person close", () => {
  it("moves change what the drawer should hold and are sent once with a reason", async () => {
    const s = await openShift(7, "100");
    await addCashMove("out", 7, "30", "bank run");
    await addCashMove("in", 7, "5", "change from office");
    expect(await expectedCash((await allShifts())[0])).toBe("75.0000");
    await expect(addCashMove("out", 7, "5", " ")).rejects.toThrow(/why/);
    await expect(addCashMove("out", 7, "0", "x")).rejects.toThrow(/more than zero/);
    const ev = await pendingShiftEvents();
    expect(ev.map((e) => e.event)).toEqual(["open", "cash_out", "cash_in"]);
    await applyShiftResults(ev.map((e) => ({ client_shift_id: s.id, client_move_id: e.client_move_id, event: e.event, status: "created" as const })));
    expect((await pendingShiftEvents()).filter((e) => e.event !== "open")).toEqual([]);
  });
  it("a move needs an open shift", async () => { await expect(addCashMove("in", 7, "5", "x")).rejects.toThrow(/no open shift/); });
  it("the closer cannot approve; another cashier with the right PIN can, and it is resent with the approver", async () => {
    await saveRoster({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }, { id: 8, name: "Bola", pin_hash: HASH }], valid_until: future(), fetched_at: "" });
    const s = await openShift(7, "0");
    await closeShift(7, "10");
    const closed = (await allShifts())[0];
    await saveShift({ ...closed, open_sent: true, close_sent: false, rejected: { event: "close", code: "second_person_required", detail: "needs a second person" } });
    expect(await pendingShiftEvents()).toEqual([]);
    await expect(approveClose(s.id, 7, "739152")).rejects.toThrow(/cannot approve/);
    await expect(approveClose(s.id, 8, "000000")).rejects.toThrow(/not right/);
    await approveClose(s.id, 8, "739152");
    const ev = await pendingShiftEvents();
    expect(ev).toHaveLength(1);
    expect(ev[0]).toMatchObject({ event: "close", approver: 8 });
  });
});

describe("loyalty redemption on the till", () => {
  it("is off until the office sets a point value, and capped by what is left today and by the sale", () => {
    expect(maxRedeemable("100", { earn_points: 1, per_amount: "100" }, 0)).toBe(0);
    expect(maxRedeemable("100", rule, 0)).toBe(50); // 100 / 2 = 50 = the cap
    expect(maxRedeemable("100", rule, 30)).toBe(20);
    expect(maxRedeemable("100", rule, 60)).toBe(0);
    expect(maxRedeemable("20", rule, 0)).toBe(10); // the sale is only worth 10 points
    expect(pointsValue(20, rule)).toBe("40.0000");
  });
  it("a sale with points saves net payments plus the points body, and counts toward today's cap", async () => {
    const cart = [newLine(v(1, "A", "50"), "2", "0", "0")]; // total 100
    const sale = await enqueueSale({ cashier: 7, cart, payments: [{ method: "cash", amount: "60.0000" }], customer: { id: 3, name: "Chi" }, redeemPoints: 20, redeemValue: "40.0000" });
    expect(sale.body.redeem_points).toBe(20);
    expect(sale.body.payments).toEqual([{ method: "cash", amount: "60.0000" }]);
    expect(await redeemedOn(new Date())).toBe(20);
  });
  it("refuses points without a customer and payments that do not add up", async () => {
    const cart = [newLine(v(1, "A", "50"), "2", "0", "0")];
    await expect(enqueueSale({ cashier: 7, cart, payments: [{ method: "cash", amount: "60.0000" }], redeemPoints: 20, redeemValue: "40.0000" })).rejects.toThrow(/customer/);
    await expect(enqueueSale({ cashier: 7, cart, payments: [{ method: "cash", amount: "50.0000" }], customer: { id: 3, name: "Chi" }, redeemPoints: 20, redeemValue: "40.0000" })).rejects.toThrow(/Payments must equal/);
  });
  it("a refused sale does not use up the day's cap", async () => {
    const cart = [newLine(v(1, "A", "50"), "2", "0", "0")];
    const sale = await enqueueSale({ cashier: 7, cart, payments: [{ method: "cash", amount: "60.0000" }], customer: { id: 3, name: "Chi" }, redeemPoints: 20, redeemValue: "40.0000" });
    const { saveSale } = await import("./queue");
    await saveSale({ ...sale, status: "rejected", code: "redemption_cap_exceeded" });
    expect(await redeemedOn(new Date())).toBe(0);
  });
});

describe("the till screen", () => {
  async function ready() {
    await pair("t");
    await saveShift({ id: "s1", opened_at: "2026-01-01T00:00:00.000Z", opening_float: "0.0000", open_cashier: 7, open_sent: true, close_sent: false });
    await saveRoster({ cashiers: [{ id: 7, name: "Ada", pin_hash: HASH }], valid_until: future(), fetched_at: "", max_discount_percent: "0" });
    await saveVariants([v(1, "RICE-1", "10", { barcodes: ["6001"], product_name: "Rice" })]);
    await saveCustomers([{ id: 3, name: "Chi", phone: "+2348012345678" }], rule);
    const u = userEvent.setup();
    render(<TillPage />);
    await screen.findByRole("option", { name: "Ada" });
    await u.selectOptions(screen.getByLabelText("Cashier"), "7");
    await u.type(screen.getByLabelText("PIN"), "739152");
    await u.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByLabelText("Scan or search");
    return u;
  }
  it("removing a line asks why and will not remove without an answer", async () => {
    const u = await ready();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    await u.click(await screen.findByRole("button", { name: "Remove RICE-1" }));
    expect(screen.getByRole("button", { name: "Remove line" })).toBeDisabled();
    await u.type(screen.getByLabelText(/Why is/), "wrong item");
    await u.click(screen.getByRole("button", { name: "Remove line" }));
    await waitFor(() => expect(screen.getByText(/Empty\. Scan/)).toBeInTheDocument());
    expect((await allEvents()).some((e) => e.event === "line_void")).toBe(true);
  });
  it("hold then recall brings the cart back", async () => {
    const u = await ready();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    await u.click(await screen.findByRole("button", { name: "Hold sale" }));
    await screen.findByText(/Empty\. Scan/);
    await u.click(await screen.findByRole("button", { name: /1 held sale/ }));
    await u.click(screen.getByRole("button", { name: /^Recall/ }));
    expect(await screen.findByText("Total 10.00")).toBeInTheDocument();
  });
  it("spending points lowers what is to pay and over the cap is refused on screen", async () => {
    const u = await ready();
    await u.type(screen.getByLabelText("Scan or search"), "6001{Enter}");
    await u.type(screen.getByLabelText(/Customer phone/), "08012345678");
    await u.click(screen.getByRole("button", { name: "Find customer" }));
    await u.type(await screen.findByLabelText(/Points to spend/), "3"); // 3 x 2 = 6 off a 10 total
    expect(await screen.findByText(/To pay 4\.00/)).toBeInTheDocument();
    await u.clear(screen.getByLabelText(/Points to spend/));
    await u.type(screen.getByLabelText(/Points to spend/), "99");
    expect(await screen.findByRole("alert")).toHaveTextContent(/at most 5 points/);
    expect(screen.getByRole("button", { name: "Complete sale" })).toBeDisabled();
  });
});
