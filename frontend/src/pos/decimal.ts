/** Exact 4-decimal arithmetic on money and quantities, matching the server (Decimal, ROUND_HALF_UP at 4 places).
 *  Values are BigInt counts of 1/10000. Never use floating point for a till total: the server refuses a sale whose
 *  payments differ from its total by even 0.0001. */
export const SCALE = 10_000n;

export function parse(s: string): bigint {
  const m = /^(-?)(\d+)(?:\.(\d{1,}))?$/.exec(s.trim());
  if (!m) throw new Error(`Not a number: ${s}`);
  const frac = (m[3] ?? "").padEnd(4, "0");
  const whole = BigInt(m[2]) * SCALE + BigInt(frac.slice(0, 4));
  const round = frac.length > 4 && frac.charCodeAt(4) >= 53 ? 1n : 0n; // a 5th digit of 5-9 rounds half up
  const v = whole + round;
  return m[1] ? -v : v;
}

export function format(v: bigint): string {
  const neg = v < 0n;
  const a = neg ? -v : v;
  const frac = (a % SCALE).toString().padStart(4, "0");
  return `${neg ? "-" : ""}${a / SCALE}.${frac}`;
}

/** a × b / divisor, rounded half up (away from zero for negatives, as Decimal's ROUND_HALF_UP does). */
function mulDiv(a: bigint, b: bigint, divisor: bigint): bigint {
  const neg = a < 0n !== b < 0n;
  const n = (a < 0n ? -a : a) * (b < 0n ? -b : b);
  const q = (n + divisor / 2n) / divisor;
  return neg ? -q : q;
}

export const mul = (a: bigint, b: bigint) => mulDiv(a, b, SCALE);
/** quantity × price × (100 − discount)/100 with ONE rounding, as the server does (rounding the product first would drift). */
export const mulDiscounted = (qty: bigint, price: bigint, discount: bigint) => mulDiv(qty * price, 100n * SCALE - discount, SCALE * SCALE * 100n);
/** net × rate% */
export const percent = (net: bigint, rate: bigint) => mulDiv(net, rate, SCALE * 100n);

/** "10.5000" -> "10.5", "10.0000" -> "10", "10" -> "10", "0.0000" -> "0". Only fractional zeros go; whole-number digits never do. */
export const plain = (v: string): string => (v.includes(".") ? v.replace(/0+$/, "").replace(/\.$/, "") : v) || "0";
