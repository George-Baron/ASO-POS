import { format, parse } from "./decimal";
import type { LoyaltyRule } from "./store";

/** Points a sale of this total earns under the company's rule: whole steps only, exactly as the server counts them.
 *  The till shows this as what the customer will earn; the office confirms it when the sale is sent. */
export function pointsFor(total: string, rule: LoyaltyRule | undefined): number {
  if (!rule || rule.earn_points <= 0) return 0;
  const per = parse(rule.per_amount);
  if (per <= 0n) return 0;
  return Number(parse(total) / per) * rule.earn_points;
}

/** The most points the till will let a customer spend now: the cap left for today, and no more than the sale itself is worth.
 *  Returns 0 when the office has not set a point value. The server checks again when the sale is sent. */
export function maxRedeemable(total: string, rule: LoyaltyRule | undefined, redeemedToday: number): number {
  const value = rule?.value_per_point ? parse(rule.value_per_point) : 0n;
  if (value <= 0n) return 0;
  const byTotal = Number(parse(total) / value);
  const cap = rule?.offline_daily_cap ?? 0;
  const left = cap > 0 ? Math.max(cap - redeemedToday, 0) : Infinity;
  return Math.max(Math.min(byTotal, left), 0);
}
export const pointsValue = (points: number, rule: LoyaltyRule | undefined): string => format(parse(rule?.value_per_point ?? "0") * BigInt(points));
