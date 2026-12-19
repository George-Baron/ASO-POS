import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money } from "../lib/format";
import { useList } from "../components/useList";

interface Receipt { id: number; company: number; reference: string; supplier_name: string; reversed: boolean }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
interface Landed { id: number; reference: string; receipt_reference: string; charge_type: string; description: string; method: string; amount: string; inventory_value: string; expensed_value: string; entry_date: string; reversed: boolean; reversal_reason: string }
const CHARGES = [["freight", "Freight"], ["duty", "Import duty"], ["clearing", "Clearing and port charges"], ["insurance", "Insurance"], ["other", "Other (describe it)"]];

function NewLanded({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const { companyId } = useAuth();
  const receipts = useList<Receipt>("/purchasing/receipts/");
  const accts = useList<Acct>(`/accounting/accounts/?company=${companyId}`);
  const [receipt, setReceipt] = useState(""); const [charge, setCharge] = useState("freight"); const [desc, setDesc] = useState(""); const [method, setMethod] = useState("value");
  const [amount, setAmount] = useState(""); const [credit, setCredit] = useState(""); const [expense, setExpense] = useState(""); const [date, setDate] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(() => crypto.randomUUID()); // one key per form: a second click never adds the charge twice
  const ok = (a: Acct) => a.is_postable && a.is_active;
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg(""); setBusy(true);
    try {
      await api("/purchasing/landed-costs/", { method: "POST", json: { company: companyId, receipt: Number(receipt), client_key: key, charge_type: charge, description: desc, method, amount,
        credit_account: Number(credit), expense_account: expense ? Number(expense) : null, entry_date: date || null } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New landed cost" style={{ margin: "16px 0" }}>
      <h2>Add landed cost to a receipt</h2>
      <p className="muted">Spreads a freight, duty or clearing charge over the goods already received. The cost of the stock still on hand goes up; any part belonging to units already sold goes to the cost of sales account below.</p>
      <div className="grid">
        <div><label htmlFor="l-receipt">Goods receipt *</label><select id="l-receipt" required value={receipt} onChange={(e) => setReceipt(e.target.value)}><option value="">Select…</option>
          {receipts.rows.filter((r) => !r.reversed).map((r) => <option key={r.id} value={r.id}>{r.reference} · {r.supplier_name}</option>)}</select></div>
        <div><label htmlFor="l-charge">Charge *</label><select id="l-charge" value={charge} onChange={(e) => setCharge(e.target.value)}>{CHARGES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
        <div><label htmlFor="l-desc">Description{charge === "other" ? " *" : ""}</label><input id="l-desc" value={desc} maxLength={300} onChange={(e) => setDesc(e.target.value)} /></div>
        <div><label htmlFor="l-amount">Amount *</label><input id="l-amount" required inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div><label htmlFor="l-method">Spread *</label><select id="l-method" value={method} onChange={(e) => setMethod(e.target.value)}><option value="value">By value of each line</option><option value="quantity">By quantity of each line</option></select></div>
        <div><label htmlFor="l-credit">Credited to (what we owe, or cash/bank) *</label><select id="l-credit" required value={credit} onChange={(e) => setCredit(e.target.value)}><option value="">Select…</option>
          {accts.rows.filter((a) => ok(a) && (a.type === "liability" || a.type === "asset")).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="l-expense">Cost of sales account (only if some stock is already sold)</label><select id="l-expense" value={expense} onChange={(e) => setExpense(e.target.value)}><option value="">Not needed</option>
          {accts.rows.filter((a) => ok(a) && a.type === "expense").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="l-date">Date (default: receipt date)</label><input id="l-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} /></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Add landed cost</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function LandedCostsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Landed>("/purchasing/landed-costs/");
  const [creating, setCreating] = useState(false); const [msg, setMsg] = useState("");
  async function reverse(l: Landed) {
    const reason = window.prompt(`Why is ${l.reference} being reversed?`);
    if (!reason?.trim()) return;
    setMsg("");
    try { await api(`/purchasing/landed-costs/${l.id}/reverse/`, { method: "POST", json: { reason: reason.trim() } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Landed costs</h1>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {creating && can("purchasing.landed.create") && <NewLanded onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {can("purchasing.landed.create") && !creating && <p><button onClick={() => setCreating(true)}>Add landed cost</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Receipt</th><th>Charge</th><th>Amount</th><th>Into stock</th><th>Expensed</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((l) => (
            <tr key={l.id}><td>{l.reference}</td><td>{l.receipt_reference}</td><td>{label(l.charge_type)}{l.description ? ` · ${l.description}` : ""}</td><td>{money(l.amount)}</td>
              <td>{money(l.inventory_value)}</td><td>{money(l.expensed_value)}</td>
              <td>{l.reversed ? <span className="badge cancelled" title={l.reversal_reason}>Reversed</span>
                : can("purchasing.landed.reverse") && <button className="secondary" aria-label={`Reverse ${l.reference}`} onClick={() => void reverse(l)}>Reverse</button>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={7} className="muted">No landed costs yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
