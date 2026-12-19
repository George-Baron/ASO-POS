import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { StartPicking } from "./picking";
import { useList } from "../components/useList";

interface WLine { line_no: number; sku: string; name: string; quantity: string; unit_price: string; line_subtotal: string; line_tax: string }
interface WOrder { id: number; reference: string; status: string; customer_name: string; customer_phone: string; customer_email: string; delivery_address: string; total: string; paid_at: string | null; receipt_no: string; posting_error: string; payment_issue: string; closing_note: string; lines: WLine[] }
const BADGE: Record<string, string> = { pending_payment: "pending", paid: "approved", dispatched: "approved", delivered: "approved", cancelled: "cancelled" };

export function WebOrdersPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<WOrder>("/sales/web-orders/");
  const [open, setOpen] = useState<number | null>(null); const [msg, setMsg] = useState("");
  async function act(o: WOrder, verb: string, json?: object) {
    setMsg("");
    try { await api(`/sales/web-orders/${o.id}/${verb}/`, { method: "POST", json: json ?? {} }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  function cancel(o: WOrder) { const r = window.prompt(`Why is ${o.reference} being cancelled?`); if (r?.trim()) void act(o, "cancel", { reason: r.trim() }); }
  const manage = can("sales.web.manage");
  return (
    <>
      <h1>Online orders</h1>
      <p className="muted">Orders from the online shop. An order counts as paid only after Paystack confirms it.</p>
      {error && <p className="error">{error}</p>}
      {msg && <p role="alert" className="error">{msg}</p>}
      <table>
        <thead><tr><th>Order</th><th>Customer</th><th>Total</th><th>Status</th><th>Receipt</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((o) => (
            <FragmentRow key={o.id}>
              <tr><td><button className="link" aria-label={`Open ${o.reference}`} onClick={() => setOpen(open === o.id ? null : o.id)}>{o.reference}</button></td>
                <td>{o.customer_name}</td><td>{money(o.total)}</td><td><span className={`badge ${BADGE[o.status] ?? ""}`}>{label(o.status)}</span></td><td>{o.receipt_no || "—"}</td>
                <td>{manage && <>
                  {o.status === "paid" && !o.receipt_no && <button aria-label={`Retry posting ${o.reference}`} onClick={() => void act(o, "retry-posting")}>Retry posting</button>}{" "}
                  {o.status === "paid" && o.receipt_no && <StartPicking kind="web_order" id={o.id} reference={o.reference} />}{" "}
                  {o.status === "paid" && o.receipt_no && <button aria-label={`Dispatch ${o.reference}`} onClick={() => void act(o, "dispatch")}>Dispatch</button>}{" "}
                  {o.status === "dispatched" && <button aria-label={`Delivered ${o.reference}`} onClick={() => void act(o, "deliver")}>Delivered</button>}{" "}
                  {o.status === "pending_payment" && <button className="secondary" aria-label={`Cancel ${o.reference}`} onClick={() => cancel(o)}>Cancel</button>}</>}</td></tr>
              {(o.posting_error || o.payment_issue) && <tr><td colSpan={6}>
                {o.posting_error && <p role="alert" className="error">Not posted to the books yet: {o.posting_error}</p>}
                {o.payment_issue && <p role="alert" className="error">Payment issue: {o.payment_issue}</p>}</td></tr>}
              {open === o.id && <tr><td colSpan={6}>
                <p className="muted">{o.customer_phone} · {o.customer_email} · {o.delivery_address}</p>
                <table><thead><tr><th>Item</th><th>Qty</th><th>Price</th><th>Amount</th></tr></thead>
                  <tbody>{o.lines.map((l) => <tr key={l.line_no}><td>{l.name}</td><td>{trimDecimal(l.quantity)}</td><td>{money(l.unit_price)}</td><td>{money(String(Number(l.line_subtotal) + Number(l.line_tax)))}</td></tr>)}</tbody></table>
                {o.closing_note && <p className="muted">Note: {o.closing_note}</p>}</td></tr>}
            </FragmentRow>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No online orders yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
function FragmentRow({ children }: { children: React.ReactNode }) { return <>{children}</>; }

interface Settings { enabled: boolean; terminal: number | null; service_user: number | null; delivery_income?: number | null; paystack_configured: boolean; shop_path: string; terminals: { id: number; code: string; name: string }[]; users: { id: number; name: string; email: string }[] }

export function OnlineShopPage() {
  const { companyId } = useAuth();
  const [s, setS] = useState<Settings | null>(null); const [err, setErr] = useState(""); const [ok, setOk] = useState("");
  const [enabled, setEnabled] = useState(false); const [terminal, setTerminal] = useState(""); const [user, setUser] = useState(""); const [income, setIncome] = useState("");
  const accts = useList<{ id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }>(`/accounting/accounts/?company=${companyId ?? 0}`);
  const load = (d: Settings) => { setS(d); setEnabled(d.enabled); setTerminal(d.terminal ? String(d.terminal) : ""); setUser(d.service_user ? String(d.service_user) : ""); setIncome(d.delivery_income ? String(d.delivery_income) : ""); };
  useEffect(() => { if (companyId) api<Settings>(`/sales/store-settings/?company=${companyId}`).then(load).catch((e) => setErr(errorText(e))); }, [companyId]);
  async function save(e: FormEvent) {
    e.preventDefault(); setErr(""); setOk("");
    try { load(await api<Settings>("/sales/store-settings/", { method: "PUT", json: { company: companyId, enabled, terminal: terminal ? Number(terminal) : null, service_user: user ? Number(user) : null, delivery_income: income ? Number(income) : null } })); setOk("Saved."); }
    catch (x) { setErr(errorText(x)); }
  }
  if (!s) return <>{err ? <p role="alert" className="error">{err}</p> : <p className="muted">Loading…</p>}</>;
  return (
    <form className="card" onSubmit={save} aria-label="Online shop settings">
      <h1>Online shop</h1>
      <p className="muted">Paid web orders are posted like till sales, from the terminal and under the user chosen here. That user needs the sale and journal-posting permissions.</p>
      <p>{s.paystack_configured ? "Paystack keys are set on the server." : <span className="error">Paystack keys are not set on the server yet, so customers cannot pay.</span>}</p>
      <p>Shop address: <code>{window.location.origin}{s.shop_path}</code></p>
      <label><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Shop is open to customers</label>
      <div className="grid">
        <div><label htmlFor="s-term">Sell from terminal</label>
          <select id="s-term" value={terminal} onChange={(e) => setTerminal(e.target.value)}><option value="">Select…</option>{s.terminals.map((t) => <option key={t.id} value={t.id}>{t.code} {t.name}</option>)}</select></div>
        <div><label htmlFor="s-user">Post sales as</label>
          <select id="s-user" value={user} onChange={(e) => setUser(e.target.value)}><option value="">Select…</option>{s.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></div>
        <div><label htmlFor="s-inc">Delivery fee income account</label>
          <select id="s-inc" value={income} onChange={(e) => setIncome(e.target.value)}><option value="">Select…</option>{(accts.rows ?? []).filter((a) => a.type === "income" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
      </div>
      <p className="muted">Delivery fees come from the delivery areas you set in Delivery zones. A fee needs an income account here; without one, checkout with a fee is refused.</p>
      {err && <p role="alert" className="error">{err}</p>}{ok && <p role="status">{ok}</p>}
      <p><button>Save</button></p>
    </form>
  );
}
