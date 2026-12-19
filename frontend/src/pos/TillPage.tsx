import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { newLine, sameLine, totals, type CartLine } from "./cart";
import { format, parse, plain } from "./decimal";
import Receipt from "./Receipt";
import { enqueueSale, allSales, redeemedOn, REFUSAL_HELP, retrySale, type QueuedSale } from "./queue";
import { discardHeld, heldCarts, holdCart, recallCart, voidLine, type HeldCart, type PriceWarning } from "./events";
import { SignInError, signIn } from "./session";
import { allRoster, findCustomerByPhone, findPackByScan, findVariants, getCatalogueSyncedAt, getLoyaltyRule, getRosterMeta, getToken, setToken, type LoyaltyRule, type Pack, type RosterEntry, type TillCustomer, type Variant } from "./store";
import { maxRedeemable, pointsFor, pointsValue } from "./loyalty";
import { DeviceAuthError, OfflineError, syncAll, uploadSales, uploadShifts, uploadTillEvents, voidSale, VoidRefused } from "./sync";
import { addCashMove, allShifts, approveClose, closeShift, currentShift, expectedCash, openShift, type LocalShift } from "./shifts";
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
  const [moving, setMoving] = useState(false);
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
      else { await uploadSales(); await uploadShifts(); await uploadTillEvents(); }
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
      {cashier && shift && <button className="secondary" onClick={() => setMoving((m) => !m)}>Cash in/out</button>}
      {cashier && shift && <button className="secondary" onClick={() => setClosing(true)}>Close shift</button>}
      {cashier && <button className="secondary" onClick={() => setCashier(null)}>Sign out {cashier.name}</button>}
    </footer>
  );

  let body;
  if (!token) body = <Pairing onPaired={pair} notice={notice} busy={busy} />;
  else if (showSales) body = <><SalesList sales={sales} shift={shift} cashier={cashier} online={online} onVoided={refresh} onRetry={async (id) => { await retrySale(id); await refresh(); if (navigator.onLine) void sync(false); }} /><ShiftsList shifts={shifts} onChanged={async () => { await refresh(); if (navigator.onLine) void sync(false); }} /></>;
  else if (!cashier) body = <SignIn onSignedIn={setCashier} tick={rosterTick} />;
  else if (closing && shift) body = <CloseShift shift={shift} cashier={cashier} onDone={async () => { setClosing(false); await refresh(); if (navigator.onLine) void sync(false); }} onBack={() => setClosing(false)} />;
  else if (moving && shift) body = <CashMoves shift={shift} cashier={cashier} onDone={async () => { await refresh(); if (navigator.onLine) void sync(false); }} />;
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
  const [redeem, setRedeem] = useState("");
  const [redeemedToday, setRedeemedToday] = useState(0);
  const [held, setHeld] = useState<HeldCart[]>([]);
  const [showHeld, setShowHeld] = useState(false);
  const [warn, setWarn] = useState<PriceWarning[]>([]);
  const [removing, setRemoving] = useState<number | null>(null);
  const [removeWhy, setRemoveWhy] = useState("");
  const reloadHeld = useCallback(async () => { setHeld(await heldCarts()); setRedeemedToday(await redeemedOn(new Date())); }, []);
  useEffect(() => { void reloadHeld(); }, [reloadHeld]);
  useEffect(() => { void getRosterMeta().then((m) => { setMaxDisc(m?.max_discount_percent ?? "0"); setVat(m?.vat); }); void getLoyaltyRule().then(setRule); }, []);
  async function findCustomer(e: FormEvent) {
    e.preventDefault(); setCustMsg("");
    const c = await findCustomerByPhone(phone);
    if (c) { setCustomer(c); setPhone(""); }
    else setCustMsg(`No customer with the number ${phone.trim()} on this till. Check it, or ask the office to add the customer and press Sync now.`);
  }

  async function lookup(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const scanned = await findPackByScan(q);
    if (scanned) { add(scanned.variant, scanned.pack); setQ(""); setHits([]); return; }
    const found = await findVariants(q);
    if (found.length === 1) { add(found[0]); setQ(""); setHits([]); }
    else { setHits(found); if (!found.length && q.trim()) setMsg(`Nothing found for “${q.trim()}”.`); }
  }
  function add(v: Variant, pack?: Pack) {
    setHits([]); setQ("");
    setCart((c) => {
      const i = c.findIndex((l) => sameLine(l, v, pack));
      if (i >= 0) return c.map((l, j) => (j === i ? { ...l, quantity: plain(format(parse(l.quantity) + 10_000n)) } : l));
      // The office decides VAT: standard products carry the company rate, zero-rated and exempt carry none.
      return [...c, newLine(v, "1", vat?.enabled && (v.vat_class ?? "standard") === "standard" ? vat.rate : "0", "0", pack)];
    });
    search.current?.focus();
  }
  const set = (i: number, p: Partial<CartLine>) => setCart((c) => c.map((l, j) => (j === i ? { ...l, ...p } : l)));

  let t: ReturnType<typeof totals> | null = null, problem = "";
  try { t = cart.length ? totals(cart.map((l) => ({ ...l, quantity: l.quantity || "0" }))) : null; }
  catch (e) { problem = e instanceof Error ? e.message : "Check the cart."; }
  const badQty = cart.some((l) => { try { return parse(l.quantity || "0") <= 0n; } catch { return true; } });
  const overLimit = cart.some((l) => { try { return parse(l.discount || "0") > parse(maxDisc); } catch { return true; } });
  const pts = Math.max(Number.parseInt(redeem || "0", 10) || 0, 0);
  const limit = t && customer ? maxRedeemable(t.total, rule, redeemedToday) : 0;
  const redeemOver = pts > limit;
  const spent = t && pts > 0 && !redeemOver ? pointsValue(pts, rule) : "0.0000";
  const due = t ? format(parse(t.total) - parse(spent)) : "0.0000";
  const usePts = pts > 0 && !redeemOver;
  const totalNow = due;
  useEffect(() => { setTenders([]); }, [totalNow]); // a changed cart changes what is owed, so payments already keyed no longer apply
  const left = t ? remaining(due, tenders) : 0n;
  const canPay = !!t && !badQty && !overLimit && !redeemOver && parse(t.total) > 0n && (usePts && parse(due) === 0n ? true : tenders.length > 0 && left === 0n);
  let changeDue = "0.0000";
  try { if (t && canPay && tenders.length) changeDue = settle(due, tenders).change; } catch { /* stale payments for one render after the cart changed */ }

  function addPayment(e: FormEvent) {
    e.preventDefault();
    if (!t) return;
    try { setTenders(addTender(due, tenders, { method, amount, reference: ref })); setAmount(""); setRef(""); setMsg(""); }
    catch (x) { setMsg(x instanceof Error ? x.message : "Could not add that payment."); }
  }
  async function pay() {
    if (!t || !canPay) return;
    try {
      const { payments, change } = tenders.length ? settle(due, tenders) : { payments: [], change: "0.0000" };
      setLastSale(await enqueueSale({ cashier: cashier.id, cart, payments, change, ...(usePts ? { redeemPoints: pts, redeemValue: spent } : {}), cashierName: cashier.name, customer: customer ?? undefined, points: customer ? pointsFor(t.total, rule) : undefined }));
      setMsg(`Sale of ${money(t.total)} saved.${parse(change) > 0n ? ` Give change ${money(change)}.` : ""}`);
      setCart([]); setTenders([]); setAmount(""); setRef(""); setCustomer(null); setCustMsg(""); setRedeem("");
      await reloadHeld();
      await onSold();
    } catch (e) { setMsg(e instanceof Error ? e.message : "Could not save the sale."); }
  }

  if (showReceipt && lastSale) return <Receipt sale={lastSale} cashier={cashier.id} onClose={() => setShowReceipt(false)} />;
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
            {customer && t && limit > 0 && (
              <p><label htmlFor="till-redeem">Points to spend (up to {limit})</label>
                <input id="till-redeem" inputMode="numeric" value={redeem} onChange={(e) => setRedeem(e.target.value.replace(/\D/g, ""))} style={{ width: 90 }} />
                {usePts && <span className="muted"> worth {money(spent)}</span>}
                {redeemOver && <span className="error" role="alert"> This till can redeem at most {limit} points on this sale today.</span>}</p>)}
          </div>)}
        {held.length > 0 && (
          <div aria-label="Held sales">
            <p><button type="button" className="secondary" onClick={() => setShowHeld((x) => !x)}>{held.length} held sale(s)</button></p>
            {showHeld && <ul>{held.map((h) => (
              <li key={h.id}>{new Date(h.at).toLocaleTimeString()} · {h.lines.length} line(s){h.customer ? ` · ${h.customer.name}` : ""}{h.note ? ` · ${h.note}` : ""}{" "}
                <button type="button" className="secondary" aria-label={`Recall ${h.id}`} disabled={cart.length > 0} onClick={() => void (async () => { const r = await recallCart(h.id, false, cashier.id); setCart(r.cart); setWarn(r.warnings); setCustomer(r.held.customer ? { ...r.held.customer, phone: "" } : null); setShowHeld(false); await reloadHeld(); })()}>Recall</button>{" "}
                <button type="button" className="secondary" aria-label={`Discard ${h.id}`} onClick={() => void (async () => { await discardHeld(h.id, cashier.id); await reloadHeld(); })()}>Discard</button></li>))}</ul>}
          </div>)}
        {warn.length > 0 && (
          <div role="alert" className="card">
            <p>Prices have changed since this sale was held. The held prices are still on the cart.</p>
            <ul>{warn.map((w) => <li key={w.line}>Line {w.line}: held {w.held ? money(w.held) : "none"}, now {w.current ? money(w.current) : "no price"}</li>)}</ul>
            <p style={{ display: "flex", gap: 8 }}><button type="button" onClick={() => { setCart((c) => c.map((l, i) => { const w = warn.find((x) => x.line === i + 1); return w && w.current ? { ...l, unitPrice: w.current, ...(l.pack ? { pack: l.pack } : {}) } : l; })); setWarn([]); }}>Use today's prices</button>
              <button type="button" className="secondary" onClick={() => setWarn([])}>Keep held prices</button></p>
          </div>)}
        {lastSale && cart.length === 0 && <p><button className="secondary" onClick={() => setShowReceipt(true)}>Print receipt</button></p>}
      </section>
      <section className="card" aria-label="Cart">
        <h2>Cart</h2>
        {cart.length === 0 ? <p className="muted">Empty. Scan or search to add items.</p> : (
          <div className="table-wrap"><table><thead><tr><th>Item</th><th>Qty</th><th style={{ textAlign: "right" }}>Price</th>{parse(maxDisc) > 0n && <th>Discount %</th>}<th style={{ textAlign: "right" }}>Amount</th><th /></tr></thead>
            <tbody>{cart.map((l, i) => (
              <tr key={i}>
                <td>{l.variant.product_name}<div className="muted">{l.variant.sku}{l.pack ? ` · ${l.pack.name} of ${plain(l.pack.factor)}` : ""}</div>
                  {!!l.variant.packs?.length && (
                    <select aria-label={`Sold as ${l.variant.sku}`} value={l.pack?.id ?? ""} onChange={(e) => {
                      const pack = l.variant.packs?.find((p) => String(p.id) === e.target.value);
                      set(i, { pack, unitPrice: pack ? pack.price : l.variant.price });
                    }}>
                      <option value="">{l.variant.unit}</option>
                      {l.variant.packs.map((p) => <option key={p.id} value={p.id}>{`${p.name} (${plain(p.factor)})`}</option>)}
                    </select>)}
                </td>
                <td><input aria-label={`Quantity ${l.variant.sku}`} inputMode="decimal" value={l.quantity} style={{ width: 70 }} onChange={(e) => set(i, { quantity: e.target.value })} /></td>
                <td style={{ textAlign: "right" }}>{l.variant.price ? money(l.unitPrice ?? "0") : <input aria-label={`Price ${l.variant.sku}`} inputMode="decimal" value={l.unitPrice ?? ""} placeholder="Enter price" style={{ width: 90 }} onChange={(e) => set(i, { unitPrice: e.target.value || null })} />}</td>
                {parse(maxDisc) > 0n && <td><input aria-label={`Discount % ${l.variant.sku}`} inputMode="decimal" value={l.discount === "0" ? "" : l.discount} placeholder="0" style={{ width: 60 }} onChange={(e) => set(i, { discount: e.target.value.trim() || "0" })} /></td>}
                <td style={{ textAlign: "right" }}>{t ? money(t.lines[i].net) : "—"}</td>
                <td><button type="button" className="secondary" aria-label={`Remove ${l.variant.sku}`} onClick={() => { setRemoving(i); setRemoveWhy(""); }}>Remove</button></td>
              </tr>))}</tbody></table></div>)}
        {removing !== null && cart[removing] && (
          <form aria-label="Remove line" onSubmit={(e: FormEvent) => { e.preventDefault(); void (async () => { try { await voidLine(cashier.id, cart[removing], removeWhy); setCart((c) => c.filter((_, j) => j !== removing)); setRemoving(null); setRemoveWhy(""); await onSold(); } catch (x) { setMsg(x instanceof Error ? x.message : "Could not remove the line."); } })(); }}>
            <label htmlFor="remove-why">Why is {cart[removing].variant.product_name} being removed?</label>
            <input id="remove-why" maxLength={255} autoFocus value={removeWhy} onChange={(e) => setRemoveWhy(e.target.value)} />
            <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={!removeWhy.trim()}>Remove line</button><button type="button" className="secondary" onClick={() => setRemoving(null)}>Keep line</button></p>
          </form>)}
        {problem && <p className="muted">{problem}</p>}
        {overLimit && <p className="error" role="alert">A discount here can be at most {plain(maxDisc)}%. Ask a manager to change the limit.</p>}
        {t && parse(t.tax) > 0n && <p className="muted">Subtotal {money(t.subtotal)} · VAT {money(t.tax)}</p>}
        {t && <p style={{ fontSize: "1.4rem" }}><strong>Total {money(t.total)}</strong></p>}
        {t && usePts && <p>Points {money(spent)} · To pay {money(due)}</p>}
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
            <button type="button" className="secondary" onClick={() => void (async () => { try { await holdCart(cashier.id, cart, { customer: customer ?? undefined }); setCart([]); setTenders([]); setCustomer(null); setRedeem(""); setMsg("Sale put on hold. It reserves no stock."); await reloadHeld(); await onSold(); } catch (x) { setMsg(x instanceof Error ? x.message : "Could not hold the sale."); } })()}>Hold sale</button>
            <button type="button" className="secondary" onClick={() => { setCart([]); setTenders([]); setAmount(""); setRef(""); setCustomer(null); setRedeem(""); setMsg("Cart cleared."); }}>Clear cart</button></p>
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
  if (shown) return <Receipt sale={shown} cashier={cashier?.id} onClose={() => setShown(null)} />;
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

function CashMoves({ shift, cashier, onDone }: { shift: LocalShift; cashier: Cashier; onDone: () => Promise<void> }) {
  const [kind, setKind] = useState<"in" | "out">("out");
  const [amt, setAmt] = useState("");
  const [why, setWhy] = useState("");
  const [err, setErr] = useState("");
  async function go(e: FormEvent) {
    e.preventDefault(); setErr("");
    try { await addCashMove(kind, cashier.id, amt, why); setAmt(""); setWhy(""); await onDone(); } catch (x) { setErr(x instanceof Error ? x.message : "Could not record that."); }
  }
  return (
    <form className="card" onSubmit={go} aria-label="Cash in or out" style={{ maxWidth: 460, margin: "24px auto" }}>
      <h1>Cash in or out</h1>
      <label htmlFor="move-kind">Direction</label>
      <select id="move-kind" value={kind} onChange={(e) => setKind(e.target.value as "in" | "out")}><option value="out">Cash taken out</option><option value="in">Cash put in</option></select>
      <label htmlFor="move-amt">Amount</label>
      <input id="move-amt" inputMode="decimal" value={amt} required onChange={(e) => setAmt(e.target.value)} />
      <label htmlFor="move-why">Reason</label>
      <input id="move-why" maxLength={255} value={why} required onChange={(e) => setWhy(e.target.value)} />
      {err && <p className="error" role="alert">{err}</p>}
      <p><button type="submit">Record</button></p>
      {(shift.moves ?? []).length > 0 && <ul aria-label="Cash moves">{(shift.moves ?? []).map((m) => <li key={m.id}>{m.kind === "in" ? "In" : "Out"} {money(m.amount)} · {m.reason}{m.rejected ? ` · refused: ${m.rejected.detail ?? m.rejected.code}` : ""}</li>)}</ul>}
    </form>
  );
}

function ApproveClose({ shift, onDone }: { shift: LocalShift; onDone: () => Promise<void> }) {
  const [roster, setRoster] = useState<RosterEntry[]>([]);
  const [who, setWho] = useState("");
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { void allRoster().then(setRoster); }, []);
  async function go(e: FormEvent) {
    e.preventDefault(); setErr("");
    try { await approveClose(shift.id, Number(who), pin); await onDone(); } catch (x) { setPin(""); setErr(x instanceof Error ? x.message : "Could not approve."); }
  }
  return (
    <form className="card" onSubmit={go} aria-label="Approve close" style={{ maxWidth: 460, margin: "12px auto" }}>
      <h2>A second person must approve this close</h2>
      <p className="muted">{shift.rejected?.detail}</p>
      <label htmlFor="appr-who">Approved by</label>
      <select id="appr-who" value={who} required onChange={(e) => setWho(e.target.value)}><option value="">Select…</option>{roster.filter((c) => c.id !== shift.close_cashier).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
      <label htmlFor="appr-pin">Their PIN</label>
      <input id="appr-pin" type="password" inputMode="numeric" autoComplete="off" value={pin} required onChange={(e) => setPin(e.target.value)} />
      {err && <p className="error" role="alert">{err}</p>}
      <p><button type="submit">Approve and send</button></p>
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

function ShiftsList({ shifts, onChanged }: { shifts: LocalShift[]; onChanged: () => Promise<void> }) {
  const rows = [...shifts].reverse();
  if (!rows.length) return null;
  return (
    <div className="card table-wrap" style={{ marginTop: 16 }}><h2>Shifts on this till</h2>
      <table><thead><tr><th>Opened</th><th>Float</th><th>Closed</th><th>Counted</th><th>Variance</th><th>Status</th></tr></thead>
        <tbody>{rows.map((s) => (
          <tr key={s.id}><td>{new Date(s.opened_at).toLocaleString()}</td><td>{money(s.opening_float)}</td>
            <td>{s.closed_at ? new Date(s.closed_at).toLocaleString() : "Open"}</td><td>{s.counted ? money(s.counted) : "—"}</td>
            <td>{s.server_variance ? money(s.server_variance) : "—"}</td>
            <td>{s.rejected ? `Needs attention: ${s.rejected.detail ?? s.rejected.code}` : s.closed_at ? (s.close_sent ? "Sent" : "Waiting to send") : s.open_sent ? "Open" : "Open (not sent yet)"}</td></tr>))}</tbody></table>
      {rows.filter((s) => s.rejected?.code === "second_person_required").map((s) => <ApproveClose key={s.id} shift={s} onDone={onChanged} />)}</div>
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
