import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";

const uuid = () => crypto.randomUUID();
interface Supplier { id: number; company: number; code: string; name: string; is_active: boolean }
interface RLine { id: number; line_no: number; sku: string; quantity: string; unit_cost: string; billed: string }
interface Receipt { id: number; company: number; branch: number; reference: string; supplier: number; reversed: boolean; lines: RLine[] }
interface Bill { id: number; company: number; reference: string; supplier_name: string; supplier_invoice_no: string; invoice_date: string; due_date: string; total: string; variance_total: string; paid: string; outstanding: string; status: string; reversed: boolean }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
interface Aging { total: string; buckets: Record<string, string> }
const STATUS: Record<string, [string, string]> = { unpaid: ["Unpaid", "pending"], part_paid: ["Part paid", "pending"], paid: ["Paid", "approved"], reversed: ["Reversed", "cancelled"] };
const BUCKETS: [string, string][] = [["current", "Not yet due"], ["1_30", "1–30 days late"], ["31_60", "31–60"], ["61_90", "61–90"], ["over_90", "Over 90"]];
const today = () => new Date().toISOString().slice(0, 10);
const owe = (x: string) => Number(x) > 0;

// --- enter a bill against goods received -------------------------------------------------------------------
function BillForm({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const suppliers = useList<Supplier>("/purchasing/suppliers/");
  const [supplierId, setSupplierId] = useState("");
  const receipts = useList<Receipt>(supplierId ? `/purchasing/receipts/?supplier=${supplierId}` : "/purchasing/receipts/?supplier=0");
  const [invNo, setInvNo] = useState(""); const [invDate, setInvDate] = useState(today());
  const [draft, setDraft] = useState<Record<number, { qty: string; cost: string }>>({});
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(uuid); // one key per form: a retry can never enter the bill twice
  const open = receipts.rows.filter((r) => !r.reversed && r.lines.some((l) => Number(l.quantity) - Number(l.billed) > 0));
  const sup = suppliers.rows.find((s) => String(s.id) === supplierId);
  const picked = open.flatMap((r) => r.lines.map((l) => ({ r, l }))).filter(({ l }) => draft[l.id] && Number(draft[l.id].qty) > 0);
  function toggle(l: RLine, on: boolean) {
    setDraft((d) => { const n = { ...d }; if (on) n[l.id] = { qty: trimDecimal(String(Number(l.quantity) - Number(l.billed))), cost: trimDecimal(l.unit_cost) }; else delete n[l.id]; return n; });
  }
  const total = picked.reduce((t, { l }) => t + Number(draft[l.id].qty) * Number(draft[l.id].cost), 0);
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const first = picked[0].r;
      await api("/purchasing/bills/", { method: "POST", json: { company: first.company, branch: first.branch, supplier: Number(supplierId), supplier_invoice_no: invNo.trim(), invoice_date: invDate, client_key: key,
        lines: picked.map(({ l }) => ({ receipt_line: l.id, quantity: draft[l.id].qty, unit_cost: draft[l.id].cost })) } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  const branches = new Set(picked.map(({ r }) => r.branch));
  return (
    <form className="card" onSubmit={submit} aria-label="Enter supplier bill" style={{ marginBottom: 16 }}>
      <h2>Enter a supplier bill</h2>
      <p className="muted">A bill is matched to goods you have already received. You can bill only what was received and not yet billed. If the supplier&apos;s price differs from the receipt you need the right to accept a price difference.</p>
      <div className="grid">
        <div><label htmlFor="b-sup">Supplier *</label>
          <select id="b-sup" required value={supplierId} onChange={(e) => { setSupplierId(e.target.value); setDraft({}); }}><option value="">Select…</option>{suppliers.rows.filter((s) => s.is_active).map((s) => <option key={s.id} value={s.id}>{s.code} {s.name}</option>)}</select></div>
        <div><label htmlFor="b-no">Supplier&apos;s invoice number *</label><input id="b-no" required value={invNo} onChange={(e) => setInvNo(e.target.value)} /></div>
        <div><label htmlFor="b-date">Invoice date *</label><input id="b-date" type="date" required value={invDate} onChange={(e) => setInvDate(e.target.value)} /></div>
      </div>
      {supplierId && open.length === 0 && !receipts.loading && <p className="muted">Nothing received from {sup?.name ?? "this supplier"} is waiting to be billed.</p>}
      {open.map((r) => (
        <fieldset key={r.id} style={{ margin: "12px 0" }}><legend>{r.reference}</legend>
          <table><thead><tr><th><span className="sr-only">Actions</span></th><th>Item</th><th>Left to bill</th><th>Bill quantity</th><th>Price on invoice</th></tr></thead>
            <tbody>{r.lines.filter((l) => Number(l.quantity) - Number(l.billed) > 0).map((l) => {
              const d = draft[l.id];
              return (<tr key={l.id}>
                <td><input type="checkbox" aria-label={`Bill ${l.sku} on ${r.reference}`} checked={!!d} onChange={(e) => toggle(l, e.target.checked)} /></td>
                <td>{l.sku}</td><td>{trimDecimal(String(Number(l.quantity) - Number(l.billed)))}</td>
                <td>{d && <input aria-label={`Quantity ${l.sku}`} inputMode="decimal" value={d.qty} onChange={(e) => setDraft({ ...draft, [l.id]: { ...d, qty: e.target.value } })} />}</td>
                <td>{d && <><input aria-label={`Price ${l.sku}`} inputMode="decimal" value={d.cost} onChange={(e) => setDraft({ ...draft, [l.id]: { ...d, cost: e.target.value } })} />{Number(d.cost) !== Number(l.unit_cost) && <span className="muted"> received at {trimDecimal(l.unit_cost)}</span>}</>}</td>
              </tr>);
            })}</tbody></table>
        </fieldset>))}
      {branches.size > 1 && <p className="error" role="alert">These receipts are from different branches. Enter one bill per branch.</p>}
      {picked.length > 0 && <p style={{ fontSize: "1.2rem" }}>Bill total {money(total.toFixed(4))}</p>}
      {msg && <p role="alert" className="error">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || picked.length === 0 || branches.size > 1 || !invNo.trim()}>Enter bill</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

// --- pay a bill ----------------------------------------------------------------------------------------------
function PayForm({ bill, onDone, onCancel }: { bill: Bill; onDone: () => Promise<void>; onCancel: () => void }) {
  const accts = useList<Acct>(`/accounting/accounts/?company=${bill.company}`);
  const [from, setFrom] = useState(""); const [amount, setAmount] = useState(trimDecimal(bill.outstanding));
  const [date, setDate] = useState(today()); const [ref, setRef] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(uuid);
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try { await api("/purchasing/payments/", { method: "POST", json: { bill: bill.id, paid_from: Number(from), amount, paid_at: date, payment_ref: ref, client_key: key } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={submit} aria-label="Pay bill" style={{ marginBottom: 16 }}>
      <h2>Pay {bill.reference}</h2>
      <p className="muted">{bill.supplier_name}, invoice {bill.supplier_invoice_no}. Still owing {money(bill.outstanding)}. You can pay part now.</p>
      <div className="grid">
        <div><label htmlFor="p-from">Paid from (cash or bank account) *</label><select id="p-from" required value={from} onChange={(e) => setFrom(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.type === "asset" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="p-amt">Amount *</label><input id="p-amt" required inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div><label htmlFor="p-date">Date *</label><input id="p-date" type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></div>
        <div><label htmlFor="p-ref">Transfer or cheque number</label><input id="p-ref" value={ref} onChange={(e) => setRef(e.target.value)} /></div>
      </div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || !from || !(Number(amount) > 0)}>Pay</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function SupplierBillsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Bill>("/purchasing/bills/");
  const [view, setView] = useState<"" | "new" | number>("");
  const [msg, setMsg] = useState("");
  const [ag, setAg] = useState<Aging | null>(null);
  const refresh = async () => { setView(""); await reload(); setAg(await api<Aging>("/purchasing/bills/aging/").catch(() => null)); };
  const paying = typeof view === "number" ? rows.find((b) => b.id === view) : undefined;
  async function reverse(b: Bill) {
    setMsg("");
    const reason = window.prompt(`Why are you reversing ${b.reference}? What we owe the supplier for it is cancelled and the goods can be billed again.`);
    if (!reason?.trim()) return;
    try { await api(`/purchasing/bills/${b.id}/reverse/`, { method: "POST", json: { reason: reason.trim() } }); await refresh(); } catch (x) { setMsg(errorText(x)); }
  }
  useEffect(() => { api<Aging>("/purchasing/bills/aging/").then(setAg).catch(() => setAg(null)); }, [rows.length]);
  return (
    <>
      <h1>Supplier bills</h1>
      {error && <p className="error">{error}</p>}
      {msg && <p role="alert" className="error">{msg}</p>}
      {ag && Number(ag.total) > 0 && (
        <div className="card" aria-label="What we owe" style={{ marginBottom: 16 }}>
          <h2>What we owe: {money(ag.total)}</h2>
          <p>{BUCKETS.map(([k, t]) => <span key={k} style={{ marginRight: 16 }}>{t}: <strong>{money(ag.buckets[k] ?? "0")}</strong></span>)}</p>
        </div>)}
      {view === "new" && <BillForm onDone={refresh} onCancel={() => setView("")} />}
      {paying && <PayForm bill={paying} onDone={refresh} onCancel={() => setView("")} />}
      {can("purchasing.bill.create") && view === "" && <p><button onClick={() => setView("new")}>Enter a bill</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Supplier</th><th>Invoice</th><th>Due</th><th>Total</th><th>Owing</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((b) => { const [t, cls] = STATUS[b.status] ?? [label(b.status), ""]; return (
            <tr key={b.id}><td>{b.reference}</td><td>{b.supplier_name}</td><td>{b.supplier_invoice_no}</td><td>{b.due_date}</td><td>{money(b.total)}</td><td>{money(b.outstanding)}</td>
              <td><span className={`badge ${cls}`}>{t}</span></td>
              <td>{can("purchasing.payment.create") && owe(b.outstanding) && <button className="secondary" aria-label={`Pay ${b.reference}`} onClick={() => setView(b.id)}>Pay</button>}{" "}
                {can("purchasing.bill.reverse") && !b.reversed && <button className="secondary" aria-label={`Reverse ${b.reference}`} onClick={() => void reverse(b)}>Reverse</button>}</td></tr>); })}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={8} className="muted">No supplier bills yet. Receive goods first, then enter the supplier&apos;s bill against them.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
