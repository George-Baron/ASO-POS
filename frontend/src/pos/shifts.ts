import { all, get, put } from "./db";
import { pinMatches } from "./pin";
import { getRosterEntry } from "./store";
import { allSales } from "./queue";
import { format, parse } from "./decimal";

/** A shift as the till keeps it. The server is told with two events (open, close); each is sent until it answers. */
export interface LocalShift {
  id: string; opened_at: string; opening_float: string; open_cashier: number;
  closed_at?: string; close_cashier?: number; counted?: string; note?: string;
  open_sent: boolean; close_sent: boolean;
  rejected?: { event: "open" | "close"; code?: string; detail?: string };
  server_expected?: string; server_variance?: string;
  moves?: CashMove[];
  approver?: number; // the second person, when the office needs one for a close
}
export interface CashMove { id: string; kind: "in" | "out"; amount: string; reason: string; at: string; cashier: number; sent: boolean; rejected?: { code?: string; detail?: string } }
export interface ShiftEvent {
  event: "open" | "close" | "cash_in" | "cash_out"; client_shift_id: string; cashier: number; at: string; opening_float?: string; counted_cash?: string; note?: string;
  client_move_id?: string; amount?: string; reason?: string; approver?: number;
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

/** Cash put in or taken out of the drawer, with the reason. It counts toward the cash the drawer should hold. */
export async function addCashMove(kind: "in" | "out", cashier: number, amt: string, reason: string, now = new Date()): Promise<LocalShift> {
  const s = await currentShift();
  if (!s) throw new Error("There is no open shift.");
  const why = reason.trim();
  if (!why) throw new Error("Say why the cash moved.");
  const a = amount(amt, "Amount");
  if (parse(a) <= 0n) throw new Error("Amount must be more than zero.");
  const next = { ...s, moves: [...(s.moves ?? []), { id: uuid(), kind, amount: a, reason: why.slice(0, 255), at: now.toISOString(), cashier, sent: false }] };
  await saveShift(next);
  return next;
}

/** A second person approves a close the office refused for a difference above its limit. Their PIN is checked against the roster on this till. */
export async function approveClose(shiftId: string, managerId: number, pin: string): Promise<LocalShift> {
  const s = await get<LocalShift>("shifts", shiftId);
  if (!s || !s.closed_at) throw new Error("That shift is not waiting to close.");
  if (managerId === s.close_cashier) throw new Error("The person who closed the shift cannot approve it. Ask someone else.");
  const entry = await getRosterEntry(managerId);
  if (!entry || !(await pinMatches(pin, entry.pin_hash))) throw new Error("That PIN is not right.");
  const { rejected: _gone, ...rest } = s; // eslint-disable-line @typescript-eslint/no-unused-vars
  const next: LocalShift = { ...rest, approver: managerId, close_sent: false };
  await saveShift(next);
  return next;
}

/** Cash this till should hold: the float, plus cash tendered on sales since opening, plus cash in, less cash out. Counts sales still waiting to send. */
export async function expectedCash(s: LocalShift, until = new Date()): Promise<string> {
  let total = parse(s.opening_float);
  for (const m of s.moves ?? []) total += m.kind === "in" ? parse(m.amount) : -parse(m.amount);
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
    for (const m of s.moves ?? []) if (!m.sent && !m.rejected) out.push({ event: m.kind === "in" ? "cash_in" : "cash_out", client_shift_id: s.id, cashier: m.cashier, at: m.at, client_move_id: m.id, amount: m.amount, reason: m.reason });
    if (s.closed_at && !s.close_sent && !s.rejected) out.push({ event: "close", client_shift_id: s.id, cashier: s.close_cashier!, at: s.closed_at, counted_cash: s.counted, note: s.note, ...(s.approver ? { approver: s.approver } : {}) });
  }
  return out;
}

export interface ShiftResult { client_shift_id: string; client_move_id?: string; event: "open" | "close" | "cash_in" | "cash_out"; status: "created" | "duplicate" | "rejected"; code?: string; detail?: string; expected_cash?: string; variance?: string }

export async function applyShiftResults(results: ShiftResult[]) {
  for (const r of results) {
    const s = await get<LocalShift>("shifts", r.client_shift_id);
    if (!s) continue;
    if (r.client_move_id) {
      await saveShift({ ...s, moves: (s.moves ?? []).map((m) => (m.id === r.client_move_id ? (r.status === "rejected" ? { ...m, rejected: { code: r.code, detail: r.detail } } : { ...m, sent: true }) : m)) });
      continue;
    }
    if (r.event === "open" || r.event === "close") {
      if (r.status === "rejected") { await saveShift({ ...s, rejected: { event: r.event, code: r.code, detail: r.detail } }); continue; }
      await saveShift(r.event === "open" ? { ...s, open_sent: true } : { ...s, close_sent: true, server_expected: r.expected_cash, server_variance: r.variance });
    }
  }
}
