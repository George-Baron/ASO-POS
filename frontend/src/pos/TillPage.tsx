import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { newLine, totals, type CartLine } from "./cart";
import { format, parse, plain } from "./decimal";
import Receipt from "./Receipt";
import { enqueueSale, allSales, REFUSAL_HELP, retrySale, type QueuedSale } from "./queue";
import { SignInError, signIn } from "./session";
import { allRoster, findCustomerByPhone, findVariants, getCatalogueSyncedAt, getLoyaltyRule, getRosterMeta, getToken, setToken, type LoyaltyRule, type RosterEntry, type TillCustomer, type Variant } from "./store";
import { pointsFor } from "./loyalty";
import { DeviceAuthError, OfflineError, syncAll, uploadSales, uploadShifts, voidSale, VoidRefused } from "./sync";
import { allShifts, closeShift, currentShift, expectedCash, openShift, type LocalShift } from "./shifts";
import { addTender, METHOD_LABEL, remaining, settle, type Method, type Tender } from "./tender";
import { money } from "../lib/format";

type Cashier = { id: number; name: string };

/** The till. Works on its own device token, not a web login, and never waits for the network to take a sale. */
export default function TillPage() {
  const [token, setTok] = useState<string | null | undefined>(undefined);
  const [cashier, setCashier] = useState<Cashier | null>(null);
  const [notice, setNotice] = useState("");
  const [sales, setSales] = useState<QueuedSale[]>([]);
  const [online, setOnline] = useState(typeof navigator === "undefined" ? true : navigator.onLine);
  const [busy, setBusy] = useState(false);
  const [lastSync, setLastSync] = useState<string | undefined>();
  const [showSales, setShowSales] = useState(false);
  const [shift, setShift] = useState<LocalShift | undefined>();
  const [shifts, setShifts] = useState<LocalShift[]>([]);
  const [closing, setClosing] = useState(false);
  const [rosterTick, setRosterTick] = useState(0); // bumps when a sync may have changed the cashier list

  const refresh = useCallback(async () => { setSales(await allSales()); setShift(await currentShift()); setShifts(await allShifts()); setLastSync(await getCatalogueSyncedAt()); }, []);
  useEffect(() => { void getToken().then((t) => setTok(t ?? null)); void refresh(); }, [refresh]);
  useEffect(() => {
    const on = () => setOnline(true), off = () => setOnline(false);
    window.addEventListener("online", on); window.addEventListener("offline", off);
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); };
  }, []);

  const pending = sales.filter((s) => s.status === "pending").length;
  const rejected = sales.filter((s) => s.status === "rejected").length + shifts.filter((s) => s.rejected).length;

  const sync = useCallback(async (full = true) => {
    setBusy(true); setNotice("");
    try {
      if (full) { const r = await syncAll(); setRosterTick((n) => n + 1); setNotice(`Synced. ${r.upload.synced} sale(s) sent, ${r.products} products, ${r.cashiers} cashier(s).`); }
      else { await uploadSales(); await uploadShifts(); }
    } catch (e) {
      setNotice(e instanceof OfflineError ? "No connection. Sales are safe on this till and will send later."
        : e instanceof DeviceAuthError ? e.message : e instanceof Error ? e.message : "Sync failed.");
    } finally { setBusy(false); await refresh(); }
  }, [refresh]);

  useEffect(() => { if (online && token && pending > 0) void sync(false); }, [online]); // eslint-disable-line react-hooks/exhaustive-deps

  async function pair(t: string) {
    setBusy(true); setNotice("");
    await setToken(t);
    try { await syncAll(); setTok(t); setRosterTick((n) => n + 1); }
    catch (e) {
      if (e instanceof DeviceAuthError) { await setToken(""); setNotice(e.message); }  // a token the server refuses is not kept
      else { setTok(t); setNotice(e instanceof OfflineError ? "Paired, but there is no connection yet. Press Sync now when online." : e instanceof Error ? e.message : "Sync failed."); }
    } finally { setBusy(false); await refresh(); }
  }

  if (token === undefined) return <div className="center muted">Loading…</div>;

  const bar = (
    <footer className="till-bar" role="contentinfo">
      <span className={`badge ${online ? "approved" : "pending"}`}>{online ? "Online" : "Offline"}</span>
      <span>{pending} waiting to send</span>
      {rejected > 0 && <button className="secondary" onClick={() => setShowSales(true)}>{rejected} need attention</button>}
      <span className="muted">{lastSync ? `Products updated ${new Date(lastSync).toLocaleString()}` : "Products not downloaded yet"}</span>
      <span style={{ flex: 1 }} />
      <button className="secondary" onClick={() => setShowSales((s) => !s)}>{showSales ? "Back to till" : "Sales"}</button>
      {token && <button className="secondary" disabled={busy} onClick={() => void sync()}>{busy ? "Syncing…" : "Sync now"}</button>}
      {cashier && shift && <button className="secondary" onClick={() => setClosing(true)}>Close shift</button>}
      {cashier && <button className="secondary" onClick={() => setCashier(null)}>Sign out {cashier.name}</button>}
    </footer>
  );

  let body;
  if (!token) body = <Pairing onPaired={pair} notice={notice} busy={busy} />;
  else if (showSales) body = <><SalesList sales={sales} shift={shift} cashier={cashier} online={online} onVoided={refresh} onRetry={async (id) => { await retrySale(id); await refresh(); if (navigator.onLine) void sync(false); }} /><ShiftsList shifts={shifts} /></>;
  else if (!cashier) body = <SignIn onSignedIn={setCashier} tick={rosterTick} />;
  else if (closing && shift) body = <CloseShift shift={shift} cashier={cashier} onDone={async () => { setClosing(false); await refresh(); if (navigator.onLine) void sync(false); }} onBack={() => setClosing(false)} />;
  else if (!shift) body = <OpenShift cashier={cashier} onOpened={async () => { await refresh(); if (navigator.onLine) void sync(false); }} />;
  else body = <Sell cashier={cashier} onSold={async () => { await refresh(); if (navigator.onLine) void sync(false); }} />;

  return (
    <div className="till">
      <header className="till-head"><strong>Aso ERP · Till</strong>{cashier && <span className="muted"> · {cashier.name}</span>}</header>
      <main className="till-main">{body}{token && notice && <p role="status" className="muted">{notice}</p>}</main>
      {bar}
    </div>
  );
}

function Pairing({ onPaired, notice, busy }: { onPaired: (t: string) => Promise<void>; notice: string; busy: boolean }) {
  const [t, setT] = useState("");
  return (
    <form className="card" aria-label="Pair this till" onSubmit={(e: FormEvent) => { e.preventDefault(); void onPaired(t.trim()); }}>
      <h1>Pair this till</h1>
      <p className="muted">A manager registers this till under Devices and gives you its token. It is shown once. Paste it here.</p>
      <label htmlFor="till-token">Device token</label>
      <input id="till-token" value={t} onChange={(e) => setT(e.target.value)} autoComplete="off" required />
      {notice && <p className="error" role="alert">{notice}</p>}
      <p><button type="submit" disabled={busy}>{busy ? "Pairing…" : "Pair till"}</button></p>
    </form>
  );
}

function SignIn({ onSignedIn, tick }: { onSignedIn: (c: Cashier) => void; tick: number }) {
  const [roster, setRoster] = useState<RosterEntry[] | null>(null);
  const [expiry, setExpiry] = useState<string | undefined>();
  const [id, setId] = useState("");
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { void allRoster().then(setRoster); void getRosterMeta().then((m) => setExpiry(m?.valid_until)); }, [tick]);
  async function go(e: FormEvent) {
    e.preventDefault(); setErr("");
    try { onSignedIn(await signIn(Number(id), pin)); }
    catch (x) { setErr(x instanceof SignInError ? x.message : "Could not sign in."); setPin(""); }
  }
  if (roster && roster.length === 0) return <div className="card"><h1>No cashiers</h1><p className="muted">No cashier on this till has a PIN yet. A manager enrols cashiers, then press Sync now while online.</p></div>;
  return (
    <form className="card" aria-label="Cashier sign in" onSubmit={go}>
      <h1>Sign in</h1>
      <label htmlFor="till-cashier">Cashier</label>
      <select id="till-cashier" value={id} required onChange={(e) => setId(e.target.value)}>
        <option value="">Select…</option>{(roster ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      <label htmlFor="till-pin">PIN</label>
      <input id="till-pin" type="password" inputMode="numeric" autoComplete="off" value={pin} required onChange={(e) => setPin(e.target.value)} />
      {err && <p className="error" role="alert">{err}</p>}
      {expiry && <p className="muted">Sign-in works offline until {new Date(expiry).toLocaleString()}.</p>}
      <p><button type="submit">Sign in</button></p>
    </form>
  );
}

function Sell({ cashier, onSold }: { cashier: Cashier; onSold: () => Promise<void> }) {
  const [lastSale, setLastSale] = useState<QueuedSale | null>(null);
  const [showReceipt, setShowReceipt] = useState(false);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Variant[]>([]);
  const [cart, setCart] = useState<CartLine[]>([]);
  const [tenders, setTenders] = useState<Tender[]>([]);
  const [method, setMethod] = useState<Method>("cash");
  const [amount, setAmount] = useState("");
  const [ref, setRef] = useState("");
  const [msg, setMsg] = useState("");
  const [maxDisc, setMaxDisc] = useState("0");
  const [customer, setCustomer] = useState<TillCustomer | null>(null);
  const [phone, setPhone] = useState("");
  const [custMsg, setCustMsg] = useState("");
  const [rule, setRule] = useState<LoyaltyRule | undefined>();
  const [vat, setVat] = useState<{ enabled: boolean; rate: string } | undefined>();
  const search = useRef<HTMLInputElement>(null);
  useEffect(() => { void getRosterMeta().then((m) => { setMaxDisc(m?.max_discount_percent ?? "0"); setVat(m?.vat); }); void getLoyaltyRule().then(setRule); }, []);
  async function findCustomer(e: FormEvent) {
    e.preventDefault(); setCustMsg("");
    const c = await findCustomerByPhone(phone);
    if (c) { setCustomer(c); setPhone(""); }
    else setCustMsg(`No customer with the number ${phone.trim()} on this till. Check it, or ask the office to add the customer and press Sync now.`);
  }

  async function lookup(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const found = await findVariants(q);
    if (found.length === 1) { add(found[0]); setQ(""); setHits([]); }
    else { setHits(found); if (!found.length && q.trim()) setMsg(`Nothing found for “${q.trim()}”.`); }
  }
  function add(v: Variant) {
    setHits([]); setQ("");
    setCart((c) => {
      const i = c.findIndex((l) => l.variant.id === v.id && l.unitPrice === v.price);
      if (i >= 0) return c.map((l, j) => (j === i ? { ...l, quantity: plain(format(parse(l.quantity) + 10_000n)) } : l));
      // The office decides VAT: standard products carry the company rate, zero-rated and exempt carry none.
      return [...c, newLine(v, "1", vat?.enabled && (v.vat_class ?? "standard") === "standard" ? vat.rate : "0")];
    });
    search.current?.focus();
  }
  const set = (i: number, p: Partial<CartLine>) => setCart((c) => c.map((l, j) => (j === i ? { ...l, ...p } : l)));

  let t: ReturnType<typeof totals> | null = null, problem = "";
  try { t = cart.length ? totals(cart.map((l) => ({ ...l, quantity: l.quantity || "0" }))) : null; }
  catch (e) { problem = e instanceof Error ? e.message : "Check the cart."; }
  const badQty = cart.some((l) => { try { return parse(l.quantity || "0") <= 0n; } catch { return true; } });
  const overLimit = cart.some((l) => { try { return parse(l.discount || "0") > parse(maxDisc); } catch { return true; } });
  const totalNow = t?.total;
  useEffect(() => { setTenders([]); }, [totalNow]); // a changed cart changes what is owed, so payments already keyed no longer apply
  const left = t ? remaining(t.total, tenders) : 0n;
  const canPay = !!t && !badQty && !overLimit && parse(t.total) > 0n && tenders.length > 0 && left === 0n;
  let changeDue = "0.0000";
  try { if (t && canPay) changeDue = settle(t.total, tenders).change; } catch { /* stale payments for one render after the cart changed */ }

  function addPayment(e: FormEvent) {
    e.preventDefault();
    if (!t) return;
    try { setTenders(addTender(t.total, tenders, { method, amount, reference: ref })); setAmount(""); setRef(""); setMsg(""); }
    catch (x) { setMsg(x instanceof Error ? x.message : "Could not add that payment."); }
  }
  async function pay() {
    if (!t || !canPay) return;
    try {
      const { payments, change } = settle(t.total, tenders);
      setLastSale(await enqueueSale({ cashier: cashier.id, cart, payments, change, cashierName: cashier.name, customer: customer ?? undefined, points: customer ? pointsFor(t.total, rule) : undefined }));
      setMsg(`Sale of ${money(t.total)} saved.${parse(change) > 0n ? ` Give change ${money(change)}.` : ""}`);
      setCart([]); setTenders([]); setAmount(""); setRef(""); setCustomer(null); setCustMsg("");
      await onSold();
    } catch (e) { setMsg(e instanceof Error ? e.message : "Could not save the sale."); }
  }

  if (showReceipt && lastSale) return <Receipt sale={lastSale} onClose={() => setShowReceipt(false)} />;
  return (
    <div className="grid" style={{ alignItems: "start" }}>
      <section className="card" aria-label="Find products">
        <form onSubmit={lookup}>
          <label htmlFor="till-search">Scan or search</label>
          <input id="till-search" ref={search} autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Barcode, SKU or name" autoComplete="off" />
        </form>
        {hits.length > 0 && <ul className="picker" aria-label="Matches">{hits.map((h) => (
          <li key={h.id}><button type="button" onClick={() => add(h)}>{h.sku} · {h.product_name}{h.price ? ` · ${money(h.price)}` : " · no price"}</button></li>))}</ul>}
        {msg && <p role="status">{msg}</p>}
        {rule && rule.earn_points > 0 && (
          <div aria-label="Customer">
            {customer ? (
              <p>Customer: <strong>{customer.name}</strong> <span className="muted">{customer.phone}</span>{" "}
                <button type="button" className="secondary" onClick={() => setCustomer(null)}>Remove customer</button></p>
            ) : (
              <form onSubmit={findCustomer}>
                <label htmlFor="till-phone">Customer phone (for loyalty points)</label>
                <input id="till-phone" inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} autoComplete="off" />
                <p><button type="submit" className="secondary" disabled={!phone.trim()}>Find customer</button></p>
              </form>)}
            {custMsg && <p role="status">{custMsg}</p>}
            {customer && t && pointsFor(t.total, rule) > 0 && <p className="muted">This sale earns {pointsFor(t.total, rule)} points.</p>}
          </div>)}
        {lastSale && cart.length === 0 && <p><button className="secondary" onClick={() => setShowReceipt(true)}>Print receipt</button></p>}
      </section>
      <section className="card" aria-label="Cart">
        <h2>Cart</h2>
        {cart.length === 0 ? <p className="muted">Empty. Scan or search to add items.</p> : (
          <table><thead><tr><th>Item</th><th>Qty</th><th style={{ textAlign: "right" }}>Price</th>{parse(maxDisc) > 0n && <th>Discount %</th>}<th style={{ textAlign: "right" }}>Amount</th><th /></tr></thead>
            <tbody>{cart.map((l, i) => (
              <tr key={i}>
                <td>{l.variant.product_name}<div className="muted">{l.variant.sku}</div></td>
                <td><input aria-label={`Quantity ${l.variant.sku}`} inputMode="decimal" value={l.quantity} style={{ width: 70 }} onChange={(e) => set(i, { quantity: e.target.value })} /></td>
                <td style={{ textAlign: "right" }}>{l.variant.price ? money(l.unitPrice ?? "0") : <input aria-label={`Price ${l.variant.sku}`} inputMode="decimal" value={l.unitPrice ?? ""} placeholder="Enter price" style={{ width: 90 }} onChange={(e) => set(i, { unitPrice: e.target.value || null })} />}</td>
                {parse(maxDisc) > 0n && <td><input aria-label={`Discount % ${l.variant.sku}`} inputMode="decimal" value={l.discount === "0" ? "" : l.discount} placeholder="0" style={{ width: 60 }} onChange={(e) => set(i, { discount: e.target.value.trim() || "0" })} /></td>}
                <td style={{ textAlign: "right" }}>{t ? money(t.lines[i].net) : "—"}</td>
                <td><button type="button" className="secondary" aria-label={`Remove ${l.variant.sku}`} onClick={() => setCart((c) => c.filter((_, j) => j !== i))}>Remove</button></td>
              </tr>))}</tbody></table>)}
        {problem && <p className="muted">{problem}</p>}
        {overLimit && <p className="error" role="alert">A discount here can be at most {plain(maxDisc)}%. Ask a manager to change the limit.</p>}
        {t && parse(t.tax) > 0n && <p className="muted">Subtotal {money(t.subtotal)} · VAT {money(t.tax)}</p>}
        {t && <p style={{ fontSize: "1.4rem" }}><strong>Total {money(t.total)}</strong></p>}
        {cart.length > 0 && t && (<>
          {tenders.length > 0 && <ul aria-label="Payments taken">{tenders.map((p, i) => (
            <li key={i}>{METHOD_LABEL[p.method]} {money(p.amount)}{p.reference ? ` · ${p.reference}` : ""}{" "}
              <button type="button" className="secondary" aria-label={`Remove ${METHOD_LABEL[p.method]} payment`} onClick={() => setTenders((x) => x.filter((_, j) => j !== i))}>Remove</button></li>))}</ul>}
          {left > 0n && (
            <form onSubmit={addPayment} aria-label="Take payment">
              <label htmlFor="till-method">Payment method</label>
              <select id="till-method" value={method} onChange={(e) => setMethod(e.target.value as Method)}>
                {(Object.keys(METHOD_LABEL) as Method[]).map((m) => <option key={m} value={m}>{METHOD_LABEL[m]}</option>)}</select>
              <label htmlFor="till-amount">Amount received</label>
              <input id="till-amount" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
              {method !== "cash" && (<><label htmlFor="till-ref">{method === "card" ? "Card approval code" : "Transfer reference"}</label>
                <input id="till-ref" maxLength={100} value={ref} onChange={(e) => setRef(e.target.value)} /></>)}
              <p style={{ display: "flex", gap: 8, alignItems: "center" }}><button type="submit" className="secondary">Add payment</button>
                <button type="button" className="secondary" onClick={() => setAmount(plain(format(left)))}>Fill balance</button></p>
            </form>)}
          <p>{left > 0n ? <>Still to pay <strong>{money(format(left))}</strong></> : parse(changeDue) > 0n ? <>Change <strong>{money(changeDue)}</strong></> : "Paid in full."}</p>
          <p style={{ display: "flex", gap: 8 }}><button disabled={!canPay} onClick={() => void pay()}>Complete sale</button>
            <button type="button" className="secondary" onClick={() => { setCart([]); setTenders([]); setAmount(""); setRef(""); setCustomer(null); setMsg("Cart cleared."); }}>Clear cart</button></p>
        </>)}
      </section>
    </div>
  );
}

function SalesList({ sales, shift, cashier, online, onVoided, onRetry }: { sales: QueuedSale[]; shift?: LocalShift; cashier: Cashier | null; online: boolean; onVoided: () => Promise<void>; onRetry: (id: string) => Promise<void> }) {
  const rows = [...sales].reverse();
  const [shown, setShown] = useState<QueuedSale | null>(null);
  const [voiding, setVoiding] = useState<QueuedSale | null>(null);
  // Only a sale the office already holds, rung in the shift that is still open, by a signed-in cashier, while online.
  const canVoid = (s: QueuedSale) => !!cashier && !!shift && online && s.status === "synced" && s.body.sold_at >= shift.opened_at;
  if (shown) return <Receipt sale={shown} onClose={() => setShown(null)} />;
  if (voiding && cashier) return <VoidForm sale={voiding} cashier={cashier} onDone={async () => { setVoiding(null); await onVoided(); }} onBack={() => setVoiding(null)} />;
  return (
    <div className="card table-wrap"><h1>Sales on this till</h1>
      <table><thead><tr><th>Time</th><th>Total</th><th>Status</th><th>Receipt / reason</th><th /></tr></thead>
        <tbody>{rows.map((s) => (
          <tr key={s.id}><td>{new Date(s.created).toLocaleString()}</td><td>{money(s.total)}</td>
            <td><span className={`badge ${s.status === "rejected" ? "rejected" : s.status === "synced" ? "approved" : s.status === "dismissed" || s.status === "voided" ? "cancelled" : "pending"}`}>{s.status === "voided" ? "Voided" : s.status === "pending" ? "Waiting to send" : s.status === "synced" ? "Sent" : s.status === "dismissed" ? "Dismissed by the office" : "Needs attention"}</span></td>
            <td>{s.status === "voided" ? <><div>{s.void_ref}</div><div className="muted">{s.void_reason}</div></> : s.status === "dismissed" ? <div className="muted">{s.detail}</div> : s.status === "rejected" ? (<><div>{s.detail ?? s.code}</div><div className="muted">{REFUSAL_HELP[s.code ?? ""] ?? "Tell a manager. The sale is safe on this till and has not been lost."}</div></>) : s.receipt_no ?? "—"}</td>
            <td style={{ display: "flex", gap: 6 }}>{(s.status === "pending" || s.status === "synced") && <button className="secondary" aria-label={`Receipt ${new Date(s.created).toLocaleTimeString()}`} onClick={() => setShown(s)}>Receipt</button>}{canVoid(s) && <button className="secondary" aria-label={`Void ${new Date(s.created).toLocaleTimeString()}`} onClick={() => setVoiding(s)}>Void</button>}{s.status === "rejected" && <button className="secondary" aria-label={`Try again ${new Date(s.created).toLocaleTimeString()}`} onClick={() => void onRetry(s.id)}>Try again</button>}</td></tr>))}
          {rows.length === 0 && <tr><td colSpan={5} className="muted">No sales yet.</td></tr>}</tbody></table></div>
  );
}

function OpenShift({ cashier, onOpened }: { cashier: Cashier; onOpened: () => Promise<void> }) {
  const [amount, setAmount] = useState("");
  const [err, setErr] = useState("");
  async function go(e: FormEvent) {
    e.preventDefault(); setErr("");
    try { await openShift(cashier.id, amount); await onOpened(); } catch (x) { setErr(x instanceof Error ? x.message : "Could not open the shift."); }
  }
  return (
    <form className="card" onSubmit={go} aria-label="Open shift" style={{ maxWidth: 420, margin: "24px auto" }}>
      <h1>Open shift</h1>
      <p className="muted">Count the cash already in the drawer and enter it. Enter 0 if the drawer is empty.</p>
      <label htmlFor="float">Opening float</label>
      <input id="float" inputMode="decimal" autoFocus required value={amount} onChange={(e) => setAmount(e.target.value)} />
      {err && <p className="error" role="alert">{err}</p>}
      <p><button type="submit">Open shift</button></p>
    </form>
  );
}

function CloseShift({ shift, cashier, onDone, onBack }: { shift: LocalShift; cashier: Cashier; onDone: () => Promise<void>; onBack: () => void }) {
  const [expected, setExpected] = useState("");
  const [counted, setCounted] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { void expectedCash(shift).then(setExpected); }, [shift]);
  let diff = "";
  try { if (counted.trim() && expected) diff = format(parse(counted.trim()) - parse(expected)); } catch { diff = ""; }
  async function go(e: FormEvent) {
    e.preventDefault(); setErr("");
    try { await closeShift(cashier.id, counted, note); await onDone(); } catch (x) { setErr(x instanceof Error ? x.message : "Could not close the shift."); }
  }
  return (
    <form className="card" onSubmit={go} aria-label="Close shift" style={{ maxWidth: 460, margin: "24px auto" }}>
      <h1>Close shift</h1>
      <p>Opened {new Date(shift.opened_at).toLocaleString()} with a float of {money(shift.opening_float)}.</p>
      <p>Cash the drawer should hold: <strong>{expected ? money(expected) : "…"}</strong></p>
      <label htmlFor="counted">Cash counted</label>
      <input id="counted" inputMode="decimal" autoFocus required value={counted} onChange={(e) => setCounted(e.target.value)} />
      {diff && <p role="status">{parse(diff) === 0n ? "The drawer balances." : parse(diff) > 0n ? `Over by ${money(diff)}` : `Short by ${money(diff.replace("-", ""))}`}</p>}
      <label htmlFor="note">Note (optional)</label>
      <input id="note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      {err && <p className="error" role="alert">{err}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit">Close shift</button><button type="button" className="secondary" onClick={onBack}>Back</button></p>
    </form>
  );
}

function ShiftsList({ shifts }: { shifts: LocalShift[] }) {
  const rows = [...shifts].reverse();
  if (!rows.length) return null;
  return (
    <div className="card table-wrap" style={{ marginTop: 16 }}><h2>Shifts on this till</h2>
      <table><thead><tr><th>Opened</th><th>Float</th><th>Closed</th><th>Counted</th><th>Variance</th><th>Status</th></tr></thead>
        <tbody>{rows.map((s) => (
          <tr key={s.id}><td>{new Date(s.opened_at).toLocaleString()}</td><td>{money(s.opening_float)}</td>
            <td>{s.closed_at ? new Date(s.closed_at).toLocaleString() : "Open"}</td><td>{s.counted ? money(s.counted) : "—"}</td>
            <td>{s.server_variance ? money(s.server_variance) : "—"}</td>
            <td>{s.rejected ? `Needs attention: ${s.rejected.detail ?? s.rejected.code}` : s.closed_at ? (s.close_sent ? "Sent" : "Waiting to send") : s.open_sent ? "Open" : "Open (not sent yet)"}</td></tr>))}</tbody></table></div>
  );
}

function VoidForm({ sale, cashier, onDone, onBack }: { sale: QueuedSale; cashier: Cashier; onDone: () => Promise<void>; onBack: () => void }) {
  const [roster, setRoster] = useState<RosterEntry[]>([]);
  const [manager, setManager] = useState("");
  const [pin, setPin] = useState("");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { void allRoster().then(setRoster); }, []);
  async function go(e: FormEvent) {
    e.preventDefault(); setErr(""); setBusy(true);
    try { await voidSale({ sale, cashier: cashier.id, manager: Number(manager), pin, reason: reason.trim() }); await onDone(); }
    catch (x) {
      setPin("");
      setErr(x instanceof OfflineError ? "No connection. A sale can only be voided while online." : x instanceof VoidRefused || x instanceof Error ? x.message : "Could not void the sale.");
    } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={go} aria-label="Void sale" style={{ maxWidth: 460, margin: "24px auto" }}>
      <h1>Void sale</h1>
      <p>Sale of <strong>{money(sale.total)}</strong>{sale.receipt_no ? ` (${sale.receipt_no})` : ""} at {new Date(sale.created).toLocaleTimeString()}. The goods go back into stock and the money is reversed. This cannot be undone.</p>
      <label htmlFor="void-manager">Authorised by (manager)</label>
      <select id="void-manager" value={manager} required onChange={(e) => setManager(e.target.value)}>
        <option value="">Select…</option>{roster.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      <label htmlFor="void-pin">Manager PIN</label>
      <input id="void-pin" type="password" inputMode="numeric" autoComplete="off" value={pin} required onChange={(e) => setPin(e.target.value)} />
      <label htmlFor="void-reason">Reason</label>
      <input id="void-reason" maxLength={500} value={reason} required onChange={(e) => setReason(e.target.value)} />
      {err && <p className="error" role="alert">{err}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || !reason.trim()}>{busy ? "Voiding…" : "Void sale"}</button><button type="button" className="secondary" onClick={onBack}>Back</button></p>
    </form>
  );
}
