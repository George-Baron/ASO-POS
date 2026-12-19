import { totals, type CartLine } from "./cart";
import { format, parse, plain } from "./decimal";
import type { QueuedSale } from "./queue";
import { getRosterMeta, getVariantById, type ReceiptText, type Variant } from "./store";
import { METHOD_LABEL, type Method } from "./tender";

export interface ReceiptData {
  company: string; branch: string; header: string; footer: string; currency: string;
  reference: string; provisional: boolean; soldAt: string; cashier: string; customer: string; points: number;
  lines: { name: string; sku: string; qty: string; unitPrice: string; discount: string | null; net: string }[];
  subtotal: string; tax: string; total: string; payments: { label: string; amount: string; reference: string }[]; change: string;
}

const PLAIN: ReceiptText = { company_name: "", branch_name: "", currency: "", header: "", footer: "" };

/** A receipt for a sale the till holds. Totals are recomputed with the till's own exact arithmetic, the same rule the server uses.
 *  Until the server has numbered the sale the reference is provisional and the receipt says so. */
export async function buildReceipt(sale: QueuedSale, text: ReceiptText | undefined): Promise<ReceiptData> {
  const cfg = text ?? PLAIN;
  const variants = new Map<number, Variant | undefined>();
  for (const l of sale.body.lines) if (!variants.has(l.variant)) variants.set(l.variant, await getVariantById(l.variant));
  const cart: CartLine[] = sale.body.lines.map((l) => ({
    variant: variants.get(l.variant) ?? ({ id: l.variant, sku: `#${l.variant}`, product_name: `Item #${l.variant}` } as Variant),
    quantity: l.quantity, unitPrice: l.unit_price, taxRate: l.tax_rate, discount: l.discount_percent,
  }));
  const t = totals(cart);
  return {
    company: cfg.company_name, branch: cfg.branch_name, header: cfg.header, footer: cfg.footer, currency: cfg.currency,
    reference: sale.receipt_no ?? `PROVISIONAL ${sale.id.slice(0, 8).toUpperCase()}`, provisional: !sale.receipt_no,
    soldAt: sale.body.sold_at, cashier: sale.cashier_name ?? "", customer: sale.customer_name ?? "", points: sale.points ?? 0,
    lines: cart.map((l, i) => ({ name: l.variant.product_name, sku: l.variant.sku, qty: plain(l.quantity), unitPrice: format(parse(l.unitPrice ?? "0")),
      discount: parse(l.discount || "0") > 0n ? plain(l.discount) : null, net: t.lines[i].net })),
    subtotal: t.subtotal, tax: t.tax, total: t.total,
    payments: [...sale.body.payments.map((p) => ({ label: METHOD_LABEL[p.method as Method] ?? p.method, amount: p.amount, reference: p.reference ?? "" })),
      ...(sale.redeemed && sale.redeemed_value ? [{ label: "Loyalty points", amount: sale.redeemed_value, reference: `${sale.redeemed} points` }] : [])],
    change: sale.change ?? "0.0000",
  };
}
export const loadReceipt = async (sale: QueuedSale) => buildReceipt(sale, (await getRosterMeta())?.receipt);
