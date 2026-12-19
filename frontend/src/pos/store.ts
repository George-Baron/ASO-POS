import { all, clear, get, put, putMany } from "./db";
import { normalisePhone } from "./phone";

export interface Pack { id: number; name: string; code: string; factor: string; barcode: string | null; default: boolean; price: string | null }
export interface Variant {
  id: number; sku: string; name: string; product_name: string; unit: string; kind: string;
  track_batches: boolean; track_expiry: boolean; is_active: boolean; barcodes: string[];
  price: string | null; price_list_id: number | null; vat_class?: "standard" | "zero" | "exempt";
  allows_fraction?: boolean; packs?: Pack[]; // packs sold at the till (carton, dozen) with their own prices
}
export interface ReceiptText { company_name: string; branch_name: string; currency: string; header: string; footer: string }
export interface RosterEntry { id: number; name: string; pin_hash: string }
export interface Roster { cashiers: RosterEntry[]; valid_until: string; fetched_at: string; max_discount_percent?: string; vat?: { enabled: boolean; rate: string }; receipt?: ReceiptText }
export interface Lock { id: number; failures: number; locked_until: string | null }

// --- device pairing (the token is entered once when the till is set up) ---
export const getToken = () => get<string>("meta", "device_token");
export const setToken = (t: string) => put("meta", t, "device_token");
export const forgetDevice = async () => { await Promise.all([put("meta", null, "device_token"), clear("variants"), clear("roster"), clear("customers")]); };

// --- catalogue ---
export const saveVariants = (rows: Variant[]) => putMany("variants", rows);
export const allVariants = () => all<Variant>("variants");
export const setCatalogueSyncedAt = (iso: string) => put("meta", iso, "catalogue_synced_at");
export const getCatalogueSyncedAt = () => get<string>("meta", "catalogue_synced_at");
export const replaceVariants = async (rows: Variant[]) => { await clear("variants"); await saveVariants(rows); };

/** Barcode or SKU exact match first; otherwise a name/SKU search. Inactive items are never returned. */
export async function findVariants(term: string, limit = 20): Promise<Variant[]> {
  const t = term.trim().toLowerCase();
  if (!t) return [];
  const rows = (await allVariants()).filter((v) => v.is_active);
  const exact = rows.filter((v) => v.sku.toLowerCase() === t || v.barcodes.includes(term.trim()));
  if (exact.length) return exact;
  return rows.filter((v) => `${v.sku} ${v.product_name} ${v.name}`.toLowerCase().includes(t)).slice(0, limit);
}

/** A scan of a pack's own barcode: the item and the pack it sells as. Checked before ordinary lookups so a carton code adds one carton. */
export async function findPackByScan(term: string): Promise<{ variant: Variant; pack: Pack } | null> {
  const code = term.trim();
  if (!code) return null;
  for (const v of (await allVariants()).filter((x) => x.is_active)) {
    const pack = v.packs?.find((p) => p.barcode === code);
    if (pack) return { variant: v, pack };
  }
  return null;
}

// --- roster + local PIN lockout ---
export const saveRoster = async (r: Roster) => { await clear("roster"); await putMany("roster", r.cashiers); await put("meta", { valid_until: r.valid_until, fetched_at: r.fetched_at, max_discount_percent: r.max_discount_percent ?? "0", vat: r.vat, receipt: r.receipt }, "roster_meta"); };
export const getRosterMeta = () => get<{ valid_until: string; fetched_at: string; max_discount_percent?: string; vat?: { enabled: boolean; rate: string }; receipt?: ReceiptText }>("meta", "roster_meta");
export const getRosterEntry = (id: number) => get<RosterEntry>("roster", id);
export const allRoster = () => all<RosterEntry>("roster");
export const getLock = async (id: number): Promise<Lock> => (await get<Lock>("meta", `lock:${id}`)) ?? { id, failures: 0, locked_until: null };
export const setLock = (l: Lock) => put("meta", l, `lock:${l.id}`);

// --- customers and the loyalty rule, downloaded so a customer can be found by phone with no connection ---
export interface TillCustomer { id: number; name: string; phone: string }
export interface LoyaltyRule { earn_points: number; per_amount: string; value_per_point?: string; offline_daily_cap?: number }
export const saveCustomers = async (rows: TillCustomer[], rule: LoyaltyRule) => { await clear("customers"); await putMany("customers", rows); await put("meta", rule, "loyalty_rule"); };
export const getLoyaltyRule = () => get<LoyaltyRule>("meta", "loyalty_rule");
export const findCustomerByPhone = async (raw: string): Promise<TillCustomer | undefined> => {
  const n = normalisePhone(raw);
  return n ? (await all<TillCustomer>("customers")).find((c) => c.phone === n) : undefined;
};

export const getVariantById = (id: number) => get<Variant>("variants", id);
