import { parse } from "./decimal";
import type { LoyaltyRule } from "./store";

/** Points a sale of this total earns under the company's rule: whole steps only, exactly as the server counts them.
 *  The till shows this as what the customer will earn; the office confirms it when the sale is sent. */
export function pointsFor(total: string, rule: LoyaltyRule | undefined): number {
  if (!rule || rule.earn_points <= 0) return 0;
  const per = parse(rule.per_amount);
  if (per <= 0n) return 0;
  return Number(parse(total) / per) * rule.earn_points;
}
