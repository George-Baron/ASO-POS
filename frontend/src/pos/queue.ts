import { all, get, put } from "./db";
import type { CartLine } from "./cart";
import { totals } from "./cart";
import { parse } from "./decimal";

export interface Payment { method: string; amount: string; reference?: string }
export interface SaleBody {
  client_txn_id: string; sold_at: string; cashier: number;
  customer?: number; // loyalty: the customer this sale is for; the server awards the points
  lines: { variant: number; quantity: string; unit_price: string | null; tax_rate: string; discount_percent: string }[];
  payments: Payment[];
}
export interface QueuedSale {
  id: string; status: "pending" | "synced" | "rejected" | "dismissed" | "voided"; body: SaleBody; created: string; total: string;
  receipt_no?: string; sale_id?: number; void_ref?: string; void_reason?: string; code?: string; detail?: string;
  change?: string; cashier_name?: string; customer_name?: string; points?: number; // for the receipt: change handed back (payments are stored net of it) and who served
}

const uuid = () => crypto.randomUUID();

/** Save a finished sale on the till. This is the only step a sale needs to be safe: it never waits for the network. */
export async function enqueueSale(args: { cashier: number; cart: CartLine[]; payments: Payment[]; change?: string; cashierName?: string; customer?: { id: number; name: string }; points?: number; now?: Date }): Promise<QueuedSale> {
  const t = totals(args.cart);
  const paid = args.payments.reduce((n, p) => n + parse(p.amount), 0n);
  if (paid !== parse(t.total)) throw new Error(`Payments must equal the total (${t.total}).`);
  const id = uuid();
  const sale: QueuedSale = {
    id, status: "pending", created: (args.now ?? new Date()).toISOString(), total: t.total, change: args.change ?? "0.0000", cashier_name: args.cashierName, customer_name: args.customer?.name, points: args.points,
    body: { client_txn_id: id, sold_at: (args.now ?? new Date()).toISOString(), cashier: args.cashier, ...(args.customer ? { customer: args.customer.id } : {}),
      lines: args.cart.map((l) => ({ variant: l.variant.id, quantity: l.quantity, unit_price: l.unitPrice, tax_rate: l.taxRate, discount_percent: l.discount || "0" })),
      payments: args.payments },
  };
  await put("queue", sale);
  return sale;
}

export const allSales = async () => (await all<QueuedSale>("queue")).sort((a, b) => a.created.localeCompare(b.created));
export const pendingSales = async () => (await allSales()).filter((s) => s.status === "pending");
export const getSale = (id: string) => get<QueuedSale>("queue", id);
export const saveSale = (s: QueuedSale) => put("queue", s);

/** Put a refused sale back in the queue to be sent again, for when the cause has been fixed (a limit raised, stock received, accounts set up).
 *  The transaction id is unchanged, so the server can never record it twice. */
export async function retrySale(id: string): Promise<void> {
  const s = await get<QueuedSale>("queue", id);
  if (!s || s.status !== "rejected") return;
  const { code: _code, detail: _detail, ...rest } = s;
  await put("queue", { ...rest, status: "pending" } as QueuedSale);
}

/** What a person at the till should do about each refusal. Anything not listed falls back to the server's own words. */
export const REFUSAL_HELP: Record<string, string> = {
  discount_too_high: "The discount was above the company limit. A manager can raise the limit, then try again.",
  payment_mismatch: "The payments did not add up to the total. Tell a manager; do not ring the sale again.",
  no_price: "No price list covers an item. A manager must set a price, then try again.",
  posting_accounts_missing: "The office has not finished setting up sales accounts. Try again once they have.",
  cashier_not_enrolled: "The cashier on this sale has no till PIN on the server. A manager must set one, then try again.",
  unknown_cashier: "The cashier on this sale is no longer an active user. Tell a manager.",
  terminal_inactive: "This till was switched off at the office. Tell a manager.",
  invalid: "The server could not read this sale. Tell a manager; the sale is kept on this till.",
};
