import { useRef, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money } from "../lib/format";
import { useList } from "../components/useList";

const BADGE: Record<string, string> = { pending_approval: "pending", approved: "approved", completed: "approved", rejected: "rejected", cancelled: "cancelled" };
const uuid = () => crypto.randomUUID();
interface SLine { id: number; line_no: number; sku: string; quantity: string; unit_price: string; returnable: string | null }
interface SaleRow { id: number; receipt_no: string; sold_at: string; total: string; lines: SLine[]; payments: { method: string; amount: string }[] }
interface RLine { id: number; line_no: number; sku: string; product_name: string; quantity: string }
interface Ret { id: number; reference: string; receipt_no: string; status: string; reason: string; refund_method: string; total_value: string; created_at: string; lines: RLine[] }

function NewReturn({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const [receipt, setReceipt] = useState("");
  const [sale, setSale] = useState<SaleRow | null>(null);
  const [qty, setQty] = useState<Record<number, string>>({});
  const [method, setMethod] = useState("cash");
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const key = useRef(uuid()); // one key per form: a retry after a dropped connection cannot raise two returns

  async function find(e: FormEvent) {
    e.preventDefault(); setMsg(""); setSale(null); setQty({});
    try {
      const r = await api<{ results: SaleRow[] }>(`/sales/sales/?receipt=${encodeURIComponent(receipt.trim())}`);
      if (!r.results.length) setMsg(`No sale with receipt number “${receipt.trim()}”.`);
      else setSale(r.results[0]);
    } catch (x) { setMsg(errorText(x)); }
  }
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const lines = Object.entries(qty).filter(([, q]) => Number(q) > 0).map(([id, q]) => ({ sale_line: Number(id), quantity: q }));
    if (!lines.length) { setMsg("Enter a quantity to return for at least one item."); return; }
    setBusy(true);
    try { await api("/sales/returns/", { method: "POST", json: { sale: sale!.id, client_key: key.current, reason, refund_method: method, lines } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <div className="card" style={{ margin: "16px 0" }}>
      <h2>New return</h2>
      <form onSubmit={find} aria-label="Find receipt" style={{ display: "flex", gap: 8, alignItems: "end" }}>
        <div><label htmlFor="rt-receipt">Receipt number</label><input id="rt-receipt" required value={receipt} onChange={(e) => setReceipt(e.target.value)} /></div>
        <button type="submit" className="secondary">Find sale</button>
      </form>
      {sale && (
        <form onSubmit={save} aria-label="Return details">
          <p className="muted">{sale.receipt_no} · {new Date(sale.sold_at).toLocaleString()} · {money(sale.total)}. Paid by {sale.payments.map((p) => `${label(p.method)} ${money(p.amount)}`).join(", ")}.</p>
          <table className="lines"><thead><tr><th>Item</th><th>Sold</th><th>Can still return</th><th>Return now</th></tr></thead>
            <tbody>{sale.lines.map((l) => (
              <tr key={l.id}><td>{l.sku}</td><td>{l.quantity}</td><td>{l.returnable}</td>
                <td><input aria-label={`Return ${l.sku}`} type="number" step="any" min="0" max={l.returnable ?? undefined} disabled={Number(l.returnable) <= 0}
                  value={qty[l.id] ?? ""} onChange={(e) => setQty((q) => ({ ...q, [l.id]: e.target.value }))} /></td></tr>))}</tbody></table>
          <div className="grid">
            <div><label htmlFor="rt-method">Refund by</label>
              <select id="rt-method" value={method} onChange={(e) => setMethod(e.target.value)}><option value="cash">Cash</option><option value="bank">Card or bank transfer</option></select></div>
            <div><label htmlFor="rt-reason">Reason *</label><input id="rt-reason" required maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></div>
          </div>
          <p className="muted">The refund is worked out when you save. It needs approval before any money or stock moves.</p>
          <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Save return</button></p>
        </form>)}
      {msg && <p className="error" role="alert">{msg}</p>}
      <p><button type="button" className="secondary" onClick={onCancel}>Close</button></p>
    </div>
  );
}

export default function ReturnsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Ret>("/sales/returns/");
  const [creating, setCreating] = useState(false);
  const [msg, setMsg] = useState("");
  const canCreate = can("sales.refund.create");
  const canComplete = can("sales.refund.complete");

  async function act(r: Ret, action: "submit" | "cancel" | "complete") {
    setMsg("");
    let json: unknown = {};
    if (action === "cancel") {
      const reason = window.prompt(`Why are you cancelling ${r.reference}?`);
      if (!reason?.trim()) return;
      json = { reason: reason.trim() };
    }
    if (action === "complete" && !window.confirm(`Pay out ${money(r.total_value)} (${r.refund_method === "cash" ? "cash" : "card or transfer"}) and put the goods back in stock?`)) return;
    try { await api(`/sales/returns/${r.id}/${action}/`, { method: "POST", json }); await reload(); } catch (e) { setMsg(errorText(e)); }
  }
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <h1 style={{ margin: 0 }}>Returns and refunds</h1><span style={{ flex: 1 }} />
        {canCreate && !creating && <button onClick={() => setCreating(true)}>New return</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      {creating && canCreate && <NewReturn onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      <div className="card table-wrap" style={{ marginTop: 16 }}>
        <table>
          <thead><tr><th>Reference</th><th>Receipt</th><th>Items</th><th>Reason</th><th>Refund</th><th style={{ textAlign: "right" }}>Amount</th><th>Status</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.reference}</td><td>{r.receipt_no}</td><td>{r.lines.map((l) => `${l.quantity} × ${l.sku}`).join(", ")}</td><td>{r.reason}</td>
                <td>{r.refund_method === "cash" ? "Cash" : "Card / transfer"}</td><td style={{ textAlign: "right" }}>{money(r.total_value)}</td>
                <td><span className={`badge ${BADGE[r.status] ?? ""}`}>{label(r.status)}</span></td>
                <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {r.status === "draft" && canCreate && <button onClick={() => void act(r, "submit")}>Submit for approval</button>}
                  {r.status === "pending_approval" && <span className="muted">Waiting for approval</span>}
                  {r.status === "approved" && canComplete && <button onClick={() => void act(r, "complete")}>Pay out refund</button>}
                  {["draft", "approved", "rejected"].includes(r.status) && canCreate && <button className="secondary" onClick={() => void act(r, "cancel")}>Cancel</button>}
                </td>
              </tr>))}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={8} className="muted">No returns yet.{canCreate ? " Use “New return” and enter the receipt number." : ""}</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
