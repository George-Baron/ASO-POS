import { getToken, replaceVariants, saveCustomers, saveRoster, setCatalogueSyncedAt, type Variant, type Roster } from "./store";
import { applyEventResults, pendingEvents, type EventResult } from "./events";
import { applyShiftResults, pendingShiftEvents, type ShiftResult } from "./shifts";
import { getSale, pendingSales, saveSale, type QueuedSale } from "./queue";

export class DeviceAuthError extends Error {}
export class OfflineError extends Error {}

const BASE = "/api/v1/devices/sync";

async function call(path: string, init?: RequestInit): Promise<Response> {
  const token = await getToken();
  if (!token) throw new DeviceAuthError("This till is not paired. Enter its device token.");
  let r: Response;
  try {
    r = await fetch(`${BASE}${path}`, { ...init, headers: { "Content-Type": "application/json", Authorization: `Device ${token}`, ...init?.headers } });
  } catch { throw new OfflineError("No connection."); }
  if (r.status === 401) throw new DeviceAuthError("This till's token is invalid or revoked.");
  return r;
}

export async function syncCatalogue(): Promise<number> {
  const rows: Variant[] = [];
  let after = 0;
  for (;;) {
    const r = await call(`/catalog/?limit=200&after=${after}`);
    if (!r.ok) throw new Error(`Catalogue download failed (${r.status}).`);
    const page = (await r.json()) as { results: Variant[]; next_after: number | null };
    rows.push(...page.results);
    if (page.next_after == null) break;
    after = page.next_after;
  }
  await replaceVariants(rows); // only after every page arrived: a dropped connection never leaves half a catalogue
  await setCatalogueSyncedAt(new Date().toISOString());
  return rows.length;
}

export async function syncRoster(): Promise<number> {
  const r = await call("/cashiers/");
  if (!r.ok) throw new Error(`Cashier list download failed (${r.status}).`);
  const body = (await r.json()) as Omit<Roster, "fetched_at">;
  await saveRoster({ ...body, fetched_at: new Date().toISOString() });
  return body.cashiers.length;
}

export async function syncCustomers(): Promise<number> {
  const r = await call("/customers/");
  if (!r.ok) throw new Error(`Customer list download failed (${r.status}).`);
  const body = (await r.json()) as { rule: { earn_points: number; per_amount: string }; customers: { id: number; name: string; phone: string }[] };
  await saveCustomers(body.customers, body.rule);
  return body.customers.length;
}

interface Result { client_txn_id: string; status: "created" | "duplicate" | "rejected" | "dismissed"; sale_id?: number; receipt_no?: string; code?: string; detail?: string }

async function apply(results: Result[]) {
  for (const res of results) {
    const s = await getSale(res.client_txn_id);
    if (!s) continue;
    const next: QueuedSale = res.status === "dismissed"
      ? { ...s, status: "dismissed", detail: res.detail }
      : res.status === "rejected"
      ? { ...s, status: "rejected", code: res.code, detail: res.detail }
      : { ...s, status: "synced", sale_id: res.sale_id, receipt_no: res.receipt_no };
    await saveSale(next);
  }
}

export interface UploadSummary { synced: number; rejected: number; left: number }

/** Upload pending sales in batches of 100, oldest first. A sale leaves "pending" only when the server answers for it:
 *  a dropped connection or a revoked token leaves every unsent sale exactly where it was. */
export async function uploadSales(): Promise<UploadSummary> {
  let synced = 0, rejected = 0;
  const pending = await pendingSales();
  for (let i = 0; i < pending.length; i += 100) {
    const chunk = pending.slice(i, i + 100);
    const r = await call("/sales/", { method: "POST", body: JSON.stringify({ sales: chunk.map((s) => s.body) }) });
    if (r.status === 400 && chunk.length > 1) { // one malformed sale must not hold up the rest: send singly
      for (const s of chunk) {
        const one = await call("/sales/", { method: "POST", body: JSON.stringify({ sales: [s.body] }) });
        if (one.status === 400) { await saveSale({ ...s, status: "rejected", code: "invalid", detail: "The server could not read this sale." }); rejected++; continue; }
        if (!one.ok) throw new Error(`Upload failed (${one.status}).`);
        const body = (await one.json()) as { results: Result[] };
        await apply(body.results);
        for (const x of body.results) { if (x.status === "rejected") rejected++; else if (x.status !== "dismissed") synced++; }
      }
      continue;
    }
    if (r.status === 400) { const s = chunk[0]; await saveSale({ ...s, status: "rejected", code: "invalid", detail: "The server could not read this sale." }); rejected++; continue; }
    if (!r.ok) throw new Error(`Upload failed (${r.status}).`);
    const body = (await r.json()) as { results: Result[] };
    await apply(body.results);
    for (const x of body.results) { if (x.status === "rejected") rejected++; else if (x.status !== "dismissed") synced++; }
  }
  return { synced, rejected, left: (await pendingSales()).length };
}

export class VoidRefused extends Error { code: string; constructor(message: string, code: string) { super(message); this.code = code; } }

/** Void a sale the server already holds. Online only: a manager's PIN is checked by the server, never on the till.
 *  The key is fixed per sale, so pressing the button twice can never void twice. */
export async function voidSale(args: { sale: QueuedSale; cashier: number; manager: number; pin: string; reason: string }): Promise<QueuedSale> {
  const { sale } = args;
  if (sale.status !== "synced") throw new VoidRefused("Only a sale already sent to the office can be voided.", "not_sent");
  const r = await call("/void/", { method: "POST", body: JSON.stringify({ client_txn_id: sale.id, cashier: args.cashier, manager: args.manager, pin: args.pin, reason: args.reason, client_key: `void-${sale.id}` }) });
  const body = (await r.json().catch(() => ({}))) as { reference?: string; detail?: string; code?: string };
  if (!r.ok) throw new VoidRefused(body.detail ?? `The void was refused (${r.status}).`, body.code ?? "refused");
  const next: QueuedSale = { ...sale, status: "voided", void_ref: body.reference, void_reason: args.reason };
  await saveSale(next);
  return next;
}

/** Shift opens and closes go after sales: the server's expected-cash figure at close counts the sales it already holds. */
export async function uploadShifts(): Promise<number> {
  const events = await pendingShiftEvents();
  if (!events.length) return 0;
  const r = await call("/shifts/", { method: "POST", body: JSON.stringify({ events }) });
  if (r.status === 400) throw new Error("The server could not read this till's shift records. Ask an administrator.");
  if (!r.ok) throw new Error(`Shift upload failed (${r.status}).`);
  const body = (await r.json()) as { results: ShiftResult[] };
  await applyShiftResults(body.results);
  return body.results.filter((x) => x.status !== "rejected").length;
}

/** Holds, recalls, removed lines and reprints. An older server without this endpoint must not stop selling, so a 404 is not an error. */
export async function uploadTillEvents(): Promise<number> {
  const events = await pendingEvents();
  if (!events.length) return 0;
  const r = await call("/till-events/", { method: "POST", body: JSON.stringify({ events: events.map((e) => ({ event: e.event, client_event_id: e.client_event_id, cashier: e.cashier, at: e.at, ...e.body })) }) });
  if (r.status === 404) return 0;
  if (r.status === 400) throw new Error("The server could not read this till's hold and reprint records. Ask an administrator.");
  if (!r.ok) throw new Error(`Till event upload failed (${r.status}).`);
  const body = (await r.json()) as { results: EventResult[] };
  await applyEventResults(body.results);
  return body.results.filter((x) => x.status !== "rejected").length;
}

/** One sync pass, in the order that matters: sales first (never delay money), then people, then products. */
export async function syncAll(): Promise<{ upload: UploadSummary; cashiers: number; products: number; customers: number }> {
  const upload = await uploadSales();
  await uploadShifts();
  await uploadTillEvents().catch((e) => { if (e instanceof DeviceAuthError || e instanceof OfflineError) throw e; });
  const cashiers = await syncRoster();
  const customers = await syncCustomers().catch((e) => { if (e instanceof DeviceAuthError || e instanceof OfflineError) throw e; return 0; }); // an old server without the list must not stop selling
  const products = await syncCatalogue();
  return { upload, cashiers, products, customers };
}

