import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { Link } from "react-router-dom";
import { useList } from "../components/useList";

const uuid = () => crypto.randomUUID();
interface Order { id: number; company: number; reference: string; status: string; customer_name: string; total: string }
interface Invoice { id: number; company: number; reference: string; order_reference: string; customer_name: string; invoice_date: string; due_date: string; total: string; paid: string; outstanding: string; status: string; reversed: boolean }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
interface Aging { total: string; buckets: Record<string, string> }
interface RecvAcct { till_accounts_set: boolean; account: { id: number; code: string; name: string } | null; options: { id: number; code: string; name: string }[] }
const STATUS: Record<string, [string, string]> = { unpaid: ["Unpaid", "pending"], part_paid: ["Part paid", "pending"], paid: ["Paid", "approved"], reversed: ["Reversed", "cancelled"] };
const BUCKETS: [string, string][] = [["current", "Not yet due"], ["1_30", "1–30 days late"], ["31_60", "31–60"], ["61_90", "61–90"], ["over_90", "Over 90"]];
const today = () => new Date().toISOString().slice(0, 10);

function InvoiceForm({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const orders = useList<Order>("/sales/orders/");
  const [orderId, setOrderId] = useState(""); const [date, setDate] = useState(today()); const [terms, setTerms] = useState("0"); const [memo, setMemo] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(uuid);
  const open = orders.rows.filter((o) => o.status !== "cancelled");
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try { await api("/sales/invoices/", { method: "POST", json: { order: Number(orderId), invoice_date: date, terms_days: Number(terms), memo, client_key: key } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={submit} aria-label="New invoice" style={{ marginBottom: 16 }}>
      <h2>Invoice a customer order</h2>
      <p className="muted">The invoice copies the order&apos;s lines, prices and VAT. It records the sale and what the customer owes, but it does not take stock. Do not invoice goods that were already rung up at the till. An order can have one live invoice.</p>
      <div className="grid">
        <div><label htmlFor="i-order">Order *</label>
          <select id="i-order" required value={orderId} onChange={(e) => setOrderId(e.target.value)}><option value="">Select…</option>{open.map((o) => <option key={o.id} value={o.id}>{o.reference} {o.customer_name} {money(o.total)}</option>)}</select></div>
        <div><label htmlFor="i-date">Invoice date *</label><input id="i-date" type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></div>
        <div><label htmlFor="i-terms">Days to pay (0 = due now) *</label><input id="i-terms" required inputMode="numeric" value={terms} onChange={(e) => setTerms(e.target.value)} /></div>
        <div><label htmlFor="i-memo">Memo</label><input id="i-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || !orderId}>Raise invoice</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function ReceiveForm({ inv, onDone, onCancel }: { inv: Invoice; onDone: () => Promise<void>; onCancel: () => void }) {
  const accts = useList<Acct>(`/accounting/accounts/?company=${inv.company}`);
  const [to, setTo] = useState(""); const [amount, setAmount] = useState(trimDecimal(inv.outstanding));
  const [date, setDate] = useState(today()); const [ref, setRef] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(uuid);
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try { await api("/sales/customer-receipts/", { method: "POST", json: { invoice: inv.id, deposited_to: Number(to), amount, received_at: date, payment_ref: ref, client_key: key } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={submit} aria-label="Receive payment" style={{ marginBottom: 16 }}>
      <h2>Receive payment for {inv.reference}</h2>
      <p className="muted">{inv.customer_name}. Still owing {money(inv.outstanding)}. The customer can pay part now.</p>
      <div className="grid">
        <div><label htmlFor="r-to">Paid into (cash or bank account) *</label><select id="r-to" required value={to} onChange={(e) => setTo(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.type === "asset" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="r-amt">Amount *</label><input id="r-amt" required inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div><label htmlFor="r-date">Date *</label><input id="r-date" type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></div>
        <div><label htmlFor="r-ref">Transfer or cheque number</label><input id="r-ref" value={ref} onChange={(e) => setRef(e.target.value)} /></div>
      </div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || !to || !(Number(amount) > 0)}>Record receipt</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function ReceivableAccount({ company }: { company: number }) {
  const [d, setD] = useState<RecvAcct | null>(null); const [sel, setSel] = useState(""); const [msg, setMsg] = useState("");
  useEffect(() => { api<RecvAcct>(`/sales/receivable-account/?company=${company}`).then((r) => { setD(r); setSel(String(r.account?.id ?? "")); }).catch(() => setD(null)); }, [company]);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { const r = await api<RecvAcct>("/sales/receivable-account/", { method: "PUT", json: { company, account: Number(sel) } }); setD(r); setMsg("Saved."); } catch (x) { setMsg(errorText(x)); }
  }
  if (!d) return null;
  return (
    <form className="card" onSubmit={save} aria-label="Receivable account setup" style={{ marginBottom: 16 }}>
      <h2>Accounts receivable account</h2>
      <p className="muted">{d.account ? `Customer invoices post what customers owe to ${d.account.code} ${d.account.name}.` : "Choose the asset account that holds what customers owe. Invoicing is refused until it is set."}{!d.till_accounts_set && " Set the till sales accounts first."}</p>
      <p style={{ display: "flex", gap: 8 }}>
        <select aria-label="Receivable account" value={sel} onChange={(e) => setSel(e.target.value)}><option value="">Select…</option>{d.options.map((o) => <option key={o.id} value={o.id}>{o.code} {o.name}</option>)}</select>
        <button type="submit" disabled={!sel}>Save</button></p>
      {msg && <p role="status">{msg}</p>}
    </form>
  );
}

export function CustomerInvoicesPage() {
  const { can, companyId } = useAuth();
  const { rows, error, loading, reload } = useList<Invoice>("/sales/invoices/");
  const [view, setView] = useState<"" | "new" | number>(""); const [msg, setMsg] = useState(""); const [ag, setAg] = useState<Aging | null>(null);
  const refresh = async () => { setView(""); await reload(); setAg(await api<Aging>("/sales/invoices/aging/").catch(() => null)); };
  const receiving = typeof view === "number" ? rows.find((i) => i.id === view) : undefined;
  async function reverse(i: Invoice) {
    setMsg("");
    const reason = window.prompt(`Why are you reversing ${i.reference}? What the customer owes for it is cancelled and the order can be invoiced again.`);
    if (!reason?.trim()) return;
    try { await api(`/sales/invoices/${i.id}/reverse/`, { method: "POST", json: { reason: reason.trim() } }); await refresh(); } catch (x) { setMsg(errorText(x)); }
  }
  useEffect(() => { api<Aging>("/sales/invoices/aging/").then(setAg).catch(() => setAg(null)); }, [rows.length]);
  return (
    <>
      <h1>Customer invoices</h1>
      {error && <p className="error">{error}</p>}
      {msg && <p role="alert" className="error">{msg}</p>}
      {can("sales.setup.manage") && companyId != null && <ReceivableAccount company={companyId} />}
      {ag && Number(ag.total) > 0 && (
        <div className="card" aria-label="What customers owe" style={{ marginBottom: 16 }}>
          <h2>What customers owe: {money(ag.total)}</h2>
          <p>{BUCKETS.map(([k, t]) => <span key={k} style={{ marginRight: 16 }}>{t}: <strong>{money(ag.buckets[k] ?? "0")}</strong></span>)}</p>
        </div>)}
      {view === "new" && <InvoiceForm onDone={refresh} onCancel={() => setView("")} />}
      {receiving && <ReceiveForm inv={receiving} onDone={refresh} onCancel={() => setView("")} />}
      {can("sales.invoice.create") && view === "" && <p><button onClick={() => setView("new")}>New invoice</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Customer</th><th>Order</th><th>Due</th><th>Total</th><th>Owing</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((i) => { const [t, cls] = STATUS[i.status] ?? [label(i.status), ""]; return (
            <tr key={i.id}><td>{i.reference}</td><td>{i.customer_name}</td><td>{i.order_reference}</td><td>{i.due_date}</td><td>{money(i.total)}</td><td>{money(i.outstanding)}</td>
              <td><span className={`badge ${cls}`}>{t}</span></td>
              <td><Link to={`/customer-invoices/${i.id}/print`} aria-label={`Print ${i.reference}`}>Print</Link>{" "}{can("sales.receipt.create") && Number(i.outstanding) > 0 && <button className="secondary" aria-label={`Receive ${i.reference}`} onClick={() => setView(i.id)}>Receive</button>}{" "}
                {can("sales.invoice.reverse") && !i.reversed && <button className="secondary" aria-label={`Reverse ${i.reference}`} onClick={() => void reverse(i)}>Reverse</button>}</td></tr>); })}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={8} className="muted">No customer invoices yet. Take a customer order first, then invoice it.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
