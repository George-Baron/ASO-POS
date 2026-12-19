import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { errorText } from "../lib/errors";
import { money } from "../lib/format";

interface Product { variant: number; sku: string; name: string; description: string; unit: string; price: string; tax_rate: string; in_stock: boolean; max_quantity: string | null }
interface Zone { id: number; name: string; areas: string; fee: string }
interface Catalogue { company: string; currency: string; vat_included_in_price: boolean; products: Product[]; delivery_zones?: Zone[] }
const cents = (v: string) => Math.round(Number(v) * 10000);
const lineTax = (p: Product, qty: number) => Math.round(cents(p.price) * qty * Number(p.tax_rate) / 100);

const shell = (title: string, body: React.ReactNode) => (
  <div style={{ maxWidth: 960, margin: "0 auto", padding: 16 }}><h1>{title}</h1>{body}</div>);

/** The public online shop. Prices shown are what the server will charge again at checkout; this page never decides money. */
export function ShopPage({ company }: { company: string }) {
  const [cat, setCat] = useState<Catalogue | null>(null);
  const [err, setErr] = useState("");
  const [cart, setCart] = useState<Record<number, number>>({});
  const [checkout, setCheckout] = useState(false);
  const [f, setF] = useState({ name: "", phone: "", email: "", address: "" });
  const [zone, setZone] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(() => crypto.randomUUID()); // one key per visit: pressing Pay twice never makes two orders
  useEffect(() => { api<Catalogue>(`/store/${encodeURIComponent(company)}/products/`).then(setCat).catch((e) => setErr(errorText(e))); }, [company]);
  const byId = useMemo(() => new Map((cat?.products ?? []).map((p) => [p.variant, p])), [cat]);
  const chosen = Object.entries(cart).filter(([, q]) => q > 0).map(([id, q]) => ({ p: byId.get(Number(id))!, q })).filter((x) => x.p);
  const sub = chosen.reduce((a, x) => a + cents(x.p.price) * x.q, 0);
  const tax = chosen.reduce((a, x) => a + lineTax(x.p, x.q), 0);
  const add = (p: Product, d: number) => setCart((c) => {
    const max = p.max_quantity === null ? Infinity : Math.floor(Number(p.max_quantity));
    return { ...c, [p.variant]: Math.max(0, Math.min((c[p.variant] ?? 0) + d, max)) };
  });
  const zones = cat?.delivery_zones ?? [];
  const zoneRow = zones.find((z) => String(z.id) === zone);
  const fee = zoneRow ? cents(zoneRow.fee) : 0;
  const fmt = (n: number) => money((n / 10000).toFixed(4));
  async function pay(e: FormEvent) {
    e.preventDefault(); setMsg(""); setBusy(true);
    try {
      const r = await api<{ payment_url: string }>(`/store/${encodeURIComponent(company)}/checkout/`, { method: "POST", json: { client_key: key, ...f, zone: zone ? Number(zone) : null, lines: chosen.map((x) => ({ variant: x.p.variant, quantity: String(x.q) })) } });
      window.location.assign(r.payment_url);
    } catch (x) { setMsg(errorText(x)); setBusy(false); }
  }
  if (err) return shell("Online shop", <p role="alert" className="error">{err}</p>);
  if (!cat) return shell("Online shop", <p className="muted">Loading…</p>);
  return shell(cat.company, <>
    <p className="muted">Prices are in {cat.currency} and exclude VAT; any VAT is added at the end.</p>
    <div className="grid" aria-label="Products">
      {cat.products.map((p) => (
        <div key={p.variant} className="card">
          <h2 style={{ fontSize: 16 }}>{p.name}</h2>
          {p.description && <p className="muted">{p.description}</p>}
          <p><strong>{money(p.price)}</strong> per {p.unit || "unit"}</p>
          {p.in_stock
            ? <p><button className="secondary" aria-label={`Remove one ${p.name}`} onClick={() => add(p, -1)}>−</button> <span aria-label={`Quantity of ${p.name}`}>{cart[p.variant] ?? 0}</span> <button aria-label={`Add ${p.name}`} onClick={() => add(p, 1)}>Add</button></p>
            : <p className="muted">Out of stock</p>}
        </div>))}
      {cat.products.length === 0 && <p className="muted">Nothing is on sale online right now.</p>}
    </div>
    <div className="card" style={{ marginTop: 16 }} aria-label="Cart">
      <h2>Your cart</h2>
      {chosen.length === 0 ? <p className="muted">Your cart is empty.</p> : <>
        <table><tbody>{chosen.map((x) => <tr key={x.p.variant}><td>{x.p.name} × {x.q}</td><td>{fmt(cents(x.p.price) * x.q)}</td></tr>)}</tbody></table>
        <p>Subtotal {fmt(sub)}{tax > 0 && <> · VAT {fmt(tax)}</>} · {fee > 0 && <> · Delivery {fmt(fee)}</>} · <strong>Total {fmt(sub + tax + fee)}</strong></p>
        <p className="muted">{zones.length ? "Choose your delivery area at checkout; the fee for it is added to the total." : "Delivery is arranged by the shop after you pay."}</p>
        {!checkout && <button onClick={() => setCheckout(true)}>Checkout</button>}</>}
    </div>
    {checkout && chosen.length > 0 && (
      <form className="card" onSubmit={pay} aria-label="Checkout" style={{ marginTop: 16 }}>
        <h2>Your details</h2>
        <div className="grid">
          <div><label htmlFor="c-name">Name *</label><input id="c-name" required maxLength={200} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
          <div><label htmlFor="c-phone">Phone *</label><input id="c-phone" required maxLength={40} value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></div>
          <div><label htmlFor="c-email">E-mail *</label><input id="c-email" type="email" required maxLength={254} value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
          {zones.length > 0 && <div><label htmlFor="c-zone">Delivery area *</label>
            <select id="c-zone" required value={zone} onChange={(e) => setZone(e.target.value)}><option value="">Select…</option>{zones.map((z) => <option key={z.id} value={z.id}>{z.name} ({money(z.fee)}){z.areas ? ` – ${z.areas}` : ""}</option>)}</select></div>}
          <div><label htmlFor="c-address">Delivery address *</label><input id="c-address" required maxLength={500} value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} /></div>
        </div>
        {msg && <p role="alert" className="error">{msg}</p>}
        <p><button disabled={busy}>{busy ? "Please wait…" : "Pay with Paystack"}</button></p>
      </form>)}
  </>);
}

interface OrderView { reference: string; status: string; status_label: string; total: string; delivery_fee?: string; currency: string; paid: boolean; lines: { name: string; quantity: string; unit_price: string; amount: string }[] }

/** Where Paystack sends the customer back. It asks the server, which re-checks payment with Paystack. */
export function ShopOrderPage({ company, reference }: { company: string; reference: string }) {
  const [o, setO] = useState<OrderView | null>(null); const [err, setErr] = useState("");
  useEffect(() => {
    const token = new URLSearchParams(window.location.search).get("token") ?? "";
    api<OrderView>(`/store/${encodeURIComponent(company)}/orders/${encodeURIComponent(reference)}/?token=${encodeURIComponent(token)}`).then(setO).catch((e) => setErr(errorText(e)));
  }, [company, reference]);
  if (err) return shell("Your order", <p role="alert" className="error">{err}</p>);
  if (!o) return shell("Your order", <p className="muted">Checking your order…</p>);
  return shell(`Order ${o.reference}`, <>
    <p role="status"><strong>{o.paid ? "Payment received. Thank you!" : o.status === "cancelled" ? "This order was cancelled." : "We have not received your payment yet."}</strong> <span className="badge">{o.status_label}</span></p>
    {!o.paid && o.status === "pending_payment" && <p className="muted">If you have just paid, wait a moment and refresh this page.</p>}
    <table><thead><tr><th>Item</th><th>Qty</th><th>Amount</th></tr></thead>
      <tbody>{o.lines.map((l, i) => <tr key={i}><td>{l.name}</td><td>{l.quantity.replace(/\.?0+$/, "")}</td><td>{money(l.amount)}</td></tr>)}</tbody></table>
    {o.delivery_fee && Number(o.delivery_fee) > 0 && <p>Delivery {money(o.delivery_fee)}</p>}
    <p>Total <strong>{money(o.total)}</strong> {o.currency}</p>
  </>);
}
