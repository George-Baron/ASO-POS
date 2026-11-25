import { format, parse } from "./decimal";

export type Method = "cash" | "card" | "transfer";
export const METHOD_LABEL: Record<Method, string> = { cash: "Cash", card: "Card", transfer: "Bank transfer" };
/** What the customer handed over (cash may exceed what is owed; card and transfer never may). */
export interface Tender { method: Method; amount: string; reference: string }

export function received(tenders: Tender[]): bigint { return tenders.reduce((n, t) => n + parse(t.amount), 0n); }
/** Still to pay; zero once covered. */
export function remaining(total: string, tenders: Tender[]): bigint { const r = parse(total) - received(tenders); return r > 0n ? r : 0n; }

/** Add a tender, or say why not. Card and transfer cannot exceed what is still owed; cash can, and the difference is change. */
export function addTender(total: string, tenders: Tender[], next: { method: Method; amount: string; reference?: string }): Tender[] {
  const a = next.amount.trim();
  if (!/^\d+(\.\d{1,4})?$/.test(a) || parse(a) <= 0n) throw new Error("Enter an amount above zero (at most 4 decimals).");
  const left = remaining(total, tenders);
  if (left === 0n) throw new Error("The sale is already fully paid.");
  if (next.method !== "cash" && parse(a) > left) throw new Error(`${METHOD_LABEL[next.method]} cannot be more than what is still owed (${format(left)}). Only cash gives change.`);
  return [...tenders, { method: next.method, amount: format(parse(a)), reference: (next.reference ?? "").trim().slice(0, 100) }];
}

/** The payments to record, and the change to hand back. Cash is recorded net of change so payments equal the total. */
export function settle(total: string, tenders: Tender[]): { payments: { method: string; amount: string; reference?: string }[]; change: string } {
  if (!tenders.length || remaining(total, tenders) > 0n) throw new Error("The sale is not fully paid yet.");
  const nonCash = tenders.filter((t) => t.method !== "cash").reduce((n, t) => n + parse(t.amount), 0n);
  const cashIn = tenders.filter((t) => t.method === "cash").reduce((n, t) => n + parse(t.amount), 0n);
  const cashDue = parse(total) - nonCash;
  if (cashDue < 0n || cashIn < cashDue) throw new Error("Payments do not cover the total.");
  const payments = tenders.filter((t) => t.method !== "cash").map((t) => ({ method: t.method, amount: t.amount, ...(t.reference ? { reference: t.reference } : {}) }));
  if (cashDue > 0n) payments.unshift({ method: "cash", amount: format(cashDue) });
  return { payments, change: format(cashIn - cashDue) };
}
