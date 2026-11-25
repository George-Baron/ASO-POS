/** The API sends decimals as strings ("10.0000"). Show them without trailing zeros and never through a float,
 *  so a quantity or price on screen is exactly what the server holds. */
export function trimDecimal(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const s = String(v);
  if (!/^-?\d+(\.\d+)?$/.test(s)) return s;
  const [int, frac = ""] = s.split(".");
  const f = frac.replace(/0+$/, "");
  return f ? `${int}.${f}` : int;
}

/** Money: grouped thousands, at least two decimals, up to four (the ledger precision). */
export function money(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const t = trimDecimal(v);
  if (!/^-?\d+(\.\d+)?$/.test(t)) return t;
  const neg = t.startsWith("-");
  const [int, frac = ""] = t.replace("-", "").split(".");
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${neg ? "-" : ""}${grouped}.${frac.padEnd(2, "0")}`;
}

export const label = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
