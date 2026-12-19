import { all, get, put } from "./db";
import type { CartLine } from "./cart";
import { totals } from "./cart";
import { parse } from "./decimal";

export interface Payment { method: string; amount: string; reference?: string }
export interface SaleBody {
  client_txn_id: string; sold_at: string; cashier: number;
  customer?: number; // loyalty: the customer this sale is for; the server awards the points
  lines: { variant: number; quantity: string; unit_price: string | null; tax_rate: string; discount_percent: string; packaging?: number; factor?: string }[];
  payments: Payment[];
  redeem_points?: number; // loyalty points spent on this sale; the server turns them into a payment line
}
export interface QueuedSale {
  id: string; status: "pending" | "synced" | "rejected" | "dismissed" | "voided"; body: SaleBody; created: string; total: string;
  receipt_no?: string; sale_id?: number; void_ref?: string; void_reason?: string; code?: string; detail?: string;
  change?: string; cashier_name?: string; customer_name?: string; points?: number; prints?: number; redeemed?: number; redeemed_value?: string; // for the receipt: change handed back (payments are stored net of it) and who served
}

const uuid = () => crypto.randomUUID();

/** Save a finished sale on the till. This is the only step a sale needs to be safe: it never waits for the network. */
export async function enqueueSale(args: { cashier: number; cart: CartLine[]; payments: Payment[]; change?: string; cashierName?: string; customer?: { id: number; name: string }; points?: number; redeemPoints?: number; redeemValue?: string; now?: Date }): Promise<QueuedSale> {
  const t = totals(args.cart);
  const redeem = args.redeemPoints ?? 0;
  if (redeem > 0 && !args.customer) throw new Error("Points can only be spent by a customer. Find the customer first.");
  const paid = args.payments.reduce((n, p) => n + parse(p.amount), 0n) + (redeem > 0 ? parse(args.redeemValue ?? "0") : 0n);
  if (paid !== parse(t.total)) throw new Error(`Payments must equal the total (${t.total}).`);
  const id = uuid();
  const sale: QueuedSale = {
    id, status: "pending", created: (args.now ?? new Date()).toISOString(), total: t.total, change: args.change ?? "0.0000", cashier_name: args.cashierName, customer_name: args.customer?.name, points: args.points, ...(redeem > 0 ? { redeemed: redeem, redeemed_value: args.redeemValue } : {}),
    body: { client_txn_id: id, sold_at: (args.now ?? new Date()).toISOString(), cashier: args.cashier, ...(args.customer ? { customer: args.customer.id } : {}),
      lines: args.cart.map((l) => ({ variant: l.variant.id, quantity: l.quantity, unit_price: l.unitPrice, tax_rate: l.taxRate, discount_percent: l.discount || "0", ...(l.pack ? { packaging: l.pack.id, factor: l.pack.factor } : {}) })),
      payments: args.payments, ...(redeem > 0 ? { redeem_points: redeem } : {}) },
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
  packaging_factor_changed: "The office changed the size of a pack after this till loaded it. Check the line, sync the catalogue and ring it again.",
  packaging_inactive: "A pack on this sale has been switched off at the office. Sync the catalogue and ring it again.",
  packaging_not_for_sale: "A pack on this sale can no longer be sold. Sync the catalogue and ring it again.",
  redemption_cap_exceeded: "This till has reached the most points it may redeem today. Ask a manager, or take payment another way and ring the sale again.",
  redemption_not_enabled: "The office has not turned on points redemption. Tell a manager; the sale is kept on this till.",
  insufficient_points: "The customer does not have enough points. Tell a manager; ring the sale again with another payment.",
  loyalty_account_missing: "The office has not finished setting up the loyalty account. Try again once they have.",
  customer_required: "Points were spent without a customer on the sale. Tell a manager.",
  invalid: "The server could not read this sale. Tell a manager; the sale is kept on this till.",
};

/** Points this till has already redeemed on the day of ``on`` (sales not refused), for the offline daily cap. */
export async function redeemedOn(on: Date): Promise<number> {
  const day = on.toISOString().slice(0, 10);
  return (await allSales()).filter((s) => s.status !== "rejected" && s.status !== "voided" && s.body.sold_at.slice(0, 10) === day).reduce((n, s) => n + (s.body.redeem_points ?? 0), 0);
}
