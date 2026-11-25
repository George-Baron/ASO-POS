import { all, get, put } from "./db";
import { allSales } from "./queue";
import { format, parse } from "./decimal";

/** A shift as the till keeps it. The server is told with two events (open, close); each is sent until it answers. */
export interface LocalShift {
  id: string; opened_at: string; opening_float: string; open_cashier: number;
  closed_at?: string; close_cashier?: number; counted?: string; note?: string;
  open_sent: boolean; close_sent: boolean;
  rejected?: { event: "open" | "close"; code?: string; detail?: string };
  server_expected?: string; server_variance?: string;
}
export interface ShiftEvent {
  event: "open" | "close"; client_shift_id: string; cashier: number; at: string; opening_float?: string; counted_cash?: string; note?: string;
}

const uuid = () => crypto.randomUUID();
export const allShifts = async () => (await all<LocalShift>("shifts")).sort((a, b) => a.opened_at.localeCompare(b.opened_at));
export const currentShift = async () => (await allShifts()).find((s) => !s.closed_at);
export const saveShift = (s: LocalShift) => put("shifts", s);

function amount(v: string, label: string): string {
  const t = v.trim();
  if (!/^\d+(\.\d{1,4})?$/.test(t)) throw new Error(`${label} must be a number of zero or more, with at most 4 decimals.`);
  return format(parse(t));
}

export async function openShift(cashier: number, openingFloat: string, now = new Date()): Promise<LocalShift> {
  if (await currentShift()) throw new Error("A shift is already open on this till.");
  const s: LocalShift = { id: uuid(), opened_at: now.toISOString(), opening_float: amount(openingFloat, "Opening float"), open_cashier: cashier, open_sent: false, close_sent: false };
  await saveShift(s);
  return s;
}

/** Cash this till should hold: the float plus cash tendered on sales since opening. Counts sales still waiting to send. */
export async function expectedCash(s: LocalShift, until = new Date()): Promise<string> {
  let total = parse(s.opening_float);
  const end = s.closed_at ?? until.toISOString();
  for (const sale of await allSales()) {
    if (sale.status === "rejected" || sale.status === "voided" || sale.body.sold_at < s.opened_at || sale.body.sold_at > end) continue;
    for (const p of sale.body.payments) if (p.method === "cash") total += parse(p.amount);
  }
  return format(total);
}

export async function closeShift(cashier: number, counted: string, note = "", now = new Date()): Promise<LocalShift> {
  const s = await currentShift();
  if (!s) throw new Error("There is no open shift.");
  const next: LocalShift = { ...s, closed_at: now.toISOString(), close_cashier: cashier, counted: amount(counted, "Counted cash"), note: note.trim().slice(0, 500) };
  await saveShift(next);
  return next;
}

export async function pendingShiftEvents(): Promise<ShiftEvent[]> {
  const out: ShiftEvent[] = [];
  for (const s of await allShifts()) {
    if (s.rejected?.event === "open") continue; // a refused open cannot be followed by its close
    if (!s.open_sent) out.push({ event: "open", client_shift_id: s.id, cashier: s.open_cashier, at: s.opened_at, opening_float: s.opening_float });
    if (s.closed_at && !s.close_sent && !s.rejected) out.push({ event: "close", client_shift_id: s.id, cashier: s.close_cashier!, at: s.closed_at, counted_cash: s.counted, note: s.note });
  }
  return out;
}

export interface ShiftResult { client_shift_id: string; event: "open" | "close"; status: "created" | "duplicate" | "rejected"; code?: string; detail?: string; expected_cash?: string; variance?: string }

export async function applyShiftResults(results: ShiftResult[]) {
  for (const r of results) {
    const s = await get<LocalShift>("shifts", r.client_shift_id);
    if (!s) continue;
    if (r.status === "rejected") { await saveShift({ ...s, rejected: { event: r.event, code: r.code, detail: r.detail } }); continue; }
    await saveShift(r.event === "open" ? { ...s, open_sent: true } : { ...s, close_sent: true, server_expected: r.expected_cash, server_variance: r.variance });
  }
}
