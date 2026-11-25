import { format, mulDiscounted, parse, percent } from "./decimal";
import type { Variant } from "./store";

export interface CartLine { variant: Variant; quantity: string; unitPrice: string | null; taxRate: string; discount: string }
export interface Totals { lines: { net: string; tax: string }[]; subtotal: string; tax: string; total: string }

/** Totals exactly as the server computes them: per line net = qty × price less the line discount, tax = net × rate%, each rounded to 4 places. */
export function totals(cart: CartLine[]): Totals {
  let sub = 0n, tax = 0n;
  const lines = cart.map((l) => {
    if (l.unitPrice == null) throw new Error("Enter a price for every line first.");
    const d = parse(l.discount || "0");
    if (d < 0n || d > 100n * 10_000n) throw new Error("A discount must be between 0 and 100 percent.");
    const net = mulDiscounted(parse(l.quantity), parse(l.unitPrice), d);
    const t = percent(net, parse(l.taxRate));
    sub += net; tax += t;
    return { net: format(net), tax: format(t) };
  });
  return { lines, subtotal: format(sub), tax: format(tax), total: format(sub + tax) };
}

/** New cart line at the cached list price; null when no list prices the item (the cashier must key one in). */
export const newLine = (variant: Variant, quantity = "1", taxRate = "0", discount = "0"): CartLine => ({ variant, quantity, unitPrice: variant.price, taxRate, discount });
