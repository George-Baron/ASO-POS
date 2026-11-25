import { pinMatches } from "./pin";
import { getLock, getRosterEntry, getRosterMeta, setLock } from "./store";

export const MAX_FAILURES = 5;
export const LOCK_MS = 15 * 60 * 1000;

export class SignInError extends Error {
  code: "roster_missing" | "roster_expired" | "locked" | "invalid_pin";
  constructor(code: "roster_missing" | "roster_expired" | "locked" | "invalid_pin", message: string) { super(message); this.code = code; }
}

/** Offline sign-in against the downloaded roster. A wrong PIN, an unknown cashier and a cashier no longer on the
 *  roster are all reported as `invalid_pin`. After five wrong tries the cashier is locked on this till for 15 minutes. */
export async function signIn(cashierId: number, pin: string, now = new Date()): Promise<{ id: number; name: string }> {
  const meta = await getRosterMeta();
  if (!meta) throw new SignInError("roster_missing", "This till has not downloaded its cashier list yet. Connect to the internet and sync.");
  if (now > new Date(meta.valid_until)) throw new SignInError("roster_expired", "Cashier sign-in has expired. Connect to the internet and sync to continue.");
  const lock = await getLock(cashierId);
  if (lock.locked_until && new Date(lock.locked_until) > now) throw new SignInError("locked", "Too many wrong PINs. Try again later or ask a manager.");
  const entry = await getRosterEntry(cashierId);
  const ok = entry ? await pinMatches(pin, entry.pin_hash) : false;
  if (ok && entry) { await setLock({ id: cashierId, failures: 0, locked_until: null }); return { id: entry.id, name: entry.name }; }
  const expired = lock.locked_until && new Date(lock.locked_until) <= now;
  const failures = (expired ? 0 : lock.failures) + 1;
  await setLock({ id: cashierId, failures: failures >= MAX_FAILURES ? 0 : failures, locked_until: failures >= MAX_FAILURES ? new Date(now.getTime() + LOCK_MS).toISOString() : null });
  throw new SignInError("invalid_pin", "Wrong PIN.");
}
