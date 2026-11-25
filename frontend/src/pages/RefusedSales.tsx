import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money } from "../lib/format";
import { useList } from "../components/useList";

interface Row {
  id: number; terminal_code: string; client_txn_id: string; cashier_name: string | null; cashier_id_sent: number; sold_at: string; paid_total: string;
  payload: { lines: { variant: string; quantity: string; unit_price: string | null; discount_percent: string }[]; payments: { method: string; amount: string }[] };
  code: string; detail: string; attempts: number; last_rejected_at: string; status: string; resolution_note: string;
}
const BADGE: Record<string, string> = { open: "pending", resolved: "approved", dismissed: "cancelled" };
const FILTERS = [["open", "Needs a decision"], ["", "All"]] as const;

export default function RefusedSalesPage() {
  const { can } = useAuth();
  const [filter, setFilter] = useState<string>("open");
  const { rows, error, loading, reload } = useList<Row>(`/sales/rejected/${filter ? `?status=${filter}` : ""}`);
  const [msg, setMsg] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);
  const canResolve = can("sales.rejected.resolve");

  async function dismiss(r: Row) {
    setMsg("");
    const reason = window.prompt(`Dismiss this sale of ${money(r.paid_total)} from ${r.terminal_code}? Say why (for example: goods went back on the shelf).`);
    if (!reason?.trim()) return;
    try { await api(`/sales/rejected/${r.id}/dismiss/`, { method: "POST", json: { reason: reason.trim() } }); await reload(); } catch (e) { setMsg(errorText(e)); }
  }
  return (
    <>
      <h1>Refused till sales</h1>
      <p className="muted">These are sales a till sent that the server would not record, so no stock moved and nothing was posted. The till still has each one and can send it again once the cause is fixed.</p>
      <p style={{ display: "flex", gap: 8 }}>{FILTERS.map(([v, l]) => <button key={l} className={filter === v ? "" : "secondary"} onClick={() => setFilter(v)}>{l}</button>)}</p>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Till</th><th>Sold</th><th>Cashier</th><th style={{ textAlign: "right" }}>Customer paid</th><th>Why it was refused</th><th>Tries</th><th>Status</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <>
                <tr key={r.id}>
                  <td>{r.terminal_code}</td><td>{new Date(r.sold_at).toLocaleString()}</td><td>{r.cashier_name ?? `Unknown (#${r.cashier_id_sent})`}</td>
                  <td style={{ textAlign: "right" }}>{money(r.paid_total)}</td><td>{r.detail}</td><td>{r.attempts}</td>
                  <td><span className={`badge ${BADGE[r.status] ?? ""}`}>{label(r.status)}</span></td>
                  <td style={{ display: "flex", gap: 6 }}>
                    <button className="secondary" onClick={() => setOpenId(openId === r.id ? null : r.id)}>{openId === r.id ? "Hide" : "Details"}</button>
                    {r.status === "open" && canResolve && <button onClick={() => void dismiss(r)}>Dismiss</button>}
                  </td>
                </tr>
                {openId === r.id && (
                  <tr key={`${r.id}-d`}><td colSpan={8}>
                    <p className="muted">Transaction {r.client_txn_id} · last refused {new Date(r.last_rejected_at).toLocaleString()}</p>
                    <ul>{r.payload.lines.map((l, i) => <li key={i}>{l.quantity} × product #{l.variant}{l.unit_price ? ` at ${money(l.unit_price)}` : " (server price)"}{Number(l.discount_percent) > 0 ? `, ${l.discount_percent}% off` : ""}</li>)}</ul>
                    <p>Paid by {r.payload.payments.map((p) => `${label(p.method)} ${money(p.amount)}`).join(", ")}.{r.resolution_note ? ` Note: ${r.resolution_note}` : ""}</p>
                  </td></tr>)}
              </>))}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={8} className="muted">{filter ? "Nothing needs a decision." : "No refused sales."}</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
