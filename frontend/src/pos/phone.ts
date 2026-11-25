/** The same phone rules as the server (apps/customers/models/phone.py): one canonical +<country><number> form.
 *  Numbers with no country code are Nigerian. Returns null for anything unusable, so the till can say "check the number". */
const DEFAULT_CC = "234";
const NG_DIGITS = 13;

export function normalisePhone(raw: string): string | null {
  const text = raw.trim();
  if (!text || !/^\+?[\d\s\-.()]+$/.test(text)) return null;
  let digits = text.replace(/\D/g, "");
  if (text.startsWith("+")) { /* as written */ }
  else if (digits.startsWith("00")) digits = digits.slice(2);
  else if (digits.startsWith("0")) digits = DEFAULT_CC + digits.slice(1);
  else if (digits.startsWith(DEFAULT_CC) && digits.length >= NG_DIGITS - 1) { /* already has the country code */ }
  else digits = DEFAULT_CC + digits;
  if (digits.length < 8 || digits.length > 15 || digits.startsWith("0")) return null;
  if (digits.startsWith(DEFAULT_CC) && digits.length !== NG_DIGITS) return null;
  return "+" + digits;
}
