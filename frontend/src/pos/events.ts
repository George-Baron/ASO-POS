import { all, get, put, putMany } from "./db";
import type { CartLine } from "./cart";
import { allVariants, type Variant } from "./store";

/** Things the till reports that are not sales or shifts: holds, recalls, discards, lines removed before payment, reprints.
 *  Each is saved first and sent when there is a connection; the server treats a repeat as the same event. */
export type TillEventKind = "hold" | "recall" | "discard" | "line_void" | "reprint";
export interface TillEvent {
  id: string; event: TillEventKind; client_event_id: string; cashier: number; at: string;
  body: Record<string, unknown>; sent: boolean; rejected?: { code?: string; detail?: string };
}
export interface HeldCart { id: string; cashier: number; at: string; note: string; customer?: { id: number; name: string }; lines: CartLine[]; status: "held" | "recalled" | "discarded" }

const uuid = () => crypto.randomUUID();
const keyOf = (event: TillEventKind, id: string) => `${event}:${id}`;

export async function queueEvent(event: TillEventKind, cashier: number, client_event_id: string, body: Record<string, unknown> = {}, now = new Date()): Promise<TillEvent> {
  const e: TillEvent = { id: keyOf(event, client_event_id), event, client_event_id, cashier, at: now.toISOString(), body, sent: false };
  const existing = await get<TillEvent>("tillevents", e.id);
  if (existing) return existing; // the same event is never queued twice
  await put("tillevents", e);
  return e;
}
export const pendingEvents = async () => (await all<TillEvent>("tillevents")).filter((e) => !e.sent && !e.rejected).sort((a, b) => a.at.localeCompare(b.at));
export const allEvents = async () => (await all<TillEvent>("tillevents")).sort((a, b) => a.at.localeCompare(b.at));

export interface EventResult { client_event_id: string; event: TillEventKind; status: string; code?: string; detail?: string }
export async function applyEventResults(results: EventResult[]) {
  for (const r of results) {
    const e = await get<TillEvent>("tillevents", keyOf(r.event, r.client_event_id));
    if (!e) continue;
    await put("tillevents", r.status === "rejected" ? { ...e, rejected: { code: r.code, detail: r.detail } } : { ...e, sent: true });
  }
}

// --- hold and recall ---------------------------------------------------------------------------------------
export async function holdCart(cashier: number, cart: CartLine[], opts: { customer?: { id: number; name: string }; note?: string; now?: Date } = {}): Promise<HeldCart> {
  if (!cart.length) throw new Error("There is nothing to hold.");
  const id = uuid();
  const at = (opts.now ?? new Date()).toISOString();
  const held: HeldCart = { id, cashier, at, note: (opts.note ?? "").trim().slice(0, 255), customer: opts.customer, lines: cart, status: "held" };
  await put("held", held);
  await queueEvent("hold", cashier, id, {
    customer: opts.customer?.id ?? null, note: held.note,
    lines: cart.map((l) => ({ variant: l.variant.id, quantity: l.quantity, unit_price: l.unitPrice, tax_rate: l.taxRate, discount_percent: l.discount || "0", ...(l.pack ? { packaging: l.pack.id, factor: l.pack.factor } : {}) })),
  }, opts.now);
  return held;
}
export const heldCarts = async () => (await all<HeldCart>("held")).filter((h) => h.status === "held").sort((a, b) => a.at.localeCompare(b.at));

export interface PriceWarning { line: number; held: string | null; current: string | null }
/** What each line would cost now, from the catalogue on this till. A held cart reserves no stock and keeps its prices until the cashier accepts new ones. */
export async function priceCheck(cart: CartLine[]): Promise<PriceWarning[]> {
  const byId = new Map((await allVariants()).map((v) => [v.id, v] as [number, Variant]));
  const out: PriceWarning[] = [];
  cart.forEach((l, i) => {
    const v = byId.get(l.variant.id);
    const current = !v ? null : l.pack ? (v.packs?.find((p) => p.id === l.pack!.id)?.price ?? null) : v.price;
    if (current !== l.unitPrice) out.push({ line: i + 1, held: l.unitPrice, current });
  });
  return out;
}
/** Take a held cart back. ``accept`` re-prices to today's catalogue; otherwise the held prices stand and the differences come back as warnings. */
export async function recallCart(id: string, accept: boolean, cashier: number, now = new Date()): Promise<{ cart: CartLine[]; warnings: PriceWarning[]; held: HeldCart }> {
  const held = await get<HeldCart>("held", id);
  if (!held || held.status !== "held") throw new Error("That held sale is no longer waiting.");
  const warnings = await priceCheck(held.lines);
  let cart = held.lines;
  if (accept) {
    const byId = new Map((await allVariants()).map((v) => [v.id, v] as [number, Variant]));
    cart = held.lines.map((l, i) => {
      const w = warnings.find((x) => x.line === i + 1);
      const fresh = byId.get(l.variant.id);
      return w && w.current !== null && fresh ? { ...l, variant: fresh, unitPrice: w.current } : l;
    });
  }
  await put("held", { ...held, status: "recalled" });
  await queueEvent("recall", cashier, id, { reprice: accept }, now);
  return { cart, warnings: accept ? [] : warnings, held };
}
export async function discardHeld(id: string, cashier: number, now = new Date()) {
  const held = await get<HeldCart>("held", id);
  if (!held || held.status !== "held") throw new Error("That held sale is no longer waiting.");
  await put("held", { ...held, status: "discarded" });
  await queueEvent("discard", cashier, id, {}, now);
}

// --- a line removed before payment, and reprints -------------------------------------------------------------
export async function voidLine(cashier: number, line: CartLine, reason: string, now = new Date()): Promise<TillEvent> {
  const why = reason.trim();
  if (!why) throw new Error("Say why the line is being removed.");
  return queueEvent("line_void", cashier, uuid(), { variant: line.variant.id, quantity: line.quantity, unit_price: line.unitPrice, reason: why.slice(0, 255) }, now);
}
export const logReprint = (cashier: number, receiptNo: string, now = new Date()) => queueEvent("reprint", cashier, uuid(), { receipt_no: receiptNo }, now);

export async function resetHeldForTests(rows: HeldCart[]) { await putMany("held", rows); }
