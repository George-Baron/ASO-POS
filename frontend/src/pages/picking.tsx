import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";

interface Bin { location: string; quantity: string }
interface PLine { line_no: number; variant: number; sku: string; name: string; quantity: string; picked: string | null; short_reason: string; bins: Bin[] }
interface Pick { id: number; reference: string; status: string; order_reference: string; order_kind: string; customer_name: string; delivery_address: string; packages: number | null; pack_note: string; carrier: string; waybill: string; closing_note: string; lines: PLine[] }
const BADGE: Record<string, string> = { open: "pending", picked: "pending", packed: "pending", dispatched: "approved", delivered: "approved", cancelled: "cancelled" };
function FragmentRow({ children }: { children: React.ReactNode }) { return <>{children}</>; }

function Detail({ p, can, onChange }: { p: Pick; can: boolean; onChange: () => Promise<void> }) {
  const [qty, setQty] = useState<Record<number, string>>({}); const [why, setWhy] = useState<Record<number, string>>({});
  const [packages, setPackages] = useState(""); const [note, setNote] = useState(""); const [carrier, setCarrier] = useState(""); const [waybill, setWaybill] = useState("");
  const [msg, setMsg] = useState("");
  async function call(verb: string, json: object = {}) { setMsg(""); try { await api(`/sales/pick-lists/${p.id}/${verb}/`, { method: "POST", json }); await onChange(); } catch (x) { setMsg(errorText(x)); } }
  function save() {
    const entries = p.lines.filter((l) => qty[l.line_no] !== undefined && qty[l.line_no] !== "").map((l) => ({ line_no: l.line_no, picked: qty[l.line_no], short_reason: why[l.line_no] ?? "" }));
    if (entries.length) void call("picks", { entries });
  }
  function cancel() { const r = window.prompt(`Why is ${p.reference} being cancelled?`); if (r?.trim()) void call("cancel", { reason: r.trim() }); }
  const open = p.status === "open" && can;
  return (
    <div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <p className="muted">{p.customer_name}{p.delivery_address ? ` · ${p.delivery_address}` : ""}</p>
      <table><thead><tr><th>Item</th><th>Take from</th><th>To pick</th><th>Picked</th>{open && <th>If short, why</th>}</tr></thead>
        <tbody>{p.lines.map((l) => (
          <tr key={l.line_no}><td>{l.sku} {l.name}</td>
            <td>{l.bins.length ? l.bins.map((b) => `${b.location} (${trimDecimal(b.quantity)})`).join(", ") : "—"}</td>
            <td>{trimDecimal(l.quantity)}</td>
            <td>{open ? <input aria-label={`Picked ${l.sku}`} inputMode="decimal" placeholder={l.picked === null ? "" : trimDecimal(l.picked)} value={qty[l.line_no] ?? ""} onChange={(e) => setQty({ ...qty, [l.line_no]: e.target.value })} />
              : l.picked === null ? "—" : <>{trimDecimal(l.picked)}{l.short_reason && <span className="muted"> ({l.short_reason})</span>}</>}</td>
            {open && <td><input aria-label={`Reason ${l.sku}`} value={why[l.line_no] ?? ""} maxLength={300} onChange={(e) => setWhy({ ...why, [l.line_no]: e.target.value })} /></td>}</tr>))}</tbody></table>
      {can && p.status === "open" && <p style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button aria-label={`Save picks ${p.reference}`} onClick={save}>Save picks</button>
        <button aria-label={`Picked all ${p.reference}`} onClick={() => void call("picked")}>All picked</button></p>}
      {can && p.status === "picked" && <div className="grid">
        <div><label htmlFor={`pk-${p.id}`}>Packages *</label><input id={`pk-${p.id}`} inputMode="numeric" value={packages} onChange={(e) => setPackages(e.target.value)} /></div>
        <div><label htmlFor={`pn-${p.id}`}>Packing note</label><input id={`pn-${p.id}`} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} /></div>
        <p><button aria-label={`Pack ${p.reference}`} onClick={() => void call("pack", { packages, note })}>Packed</button></p></div>}
      {can && p.status === "packed" && <div className="grid">
        <div><label htmlFor={`cr-${p.id}`}>Carrier or driver *</label><input id={`cr-${p.id}`} value={carrier} maxLength={100} onChange={(e) => setCarrier(e.target.value)} /></div>
        <div><label htmlFor={`wb-${p.id}`}>Waybill / tracking</label><input id={`wb-${p.id}`} value={waybill} maxLength={100} onChange={(e) => setWaybill(e.target.value)} /></div>
        <p><button aria-label={`Dispatch ${p.reference}`} onClick={() => void call("dispatch", { carrier, waybill })}>Send out</button></p></div>}
      {can && ["open", "picked", "packed"].includes(p.status) && <p><button className="secondary" aria-label={`Cancel ${p.reference}`} onClick={cancel}>Cancel list</button></p>}
      {["packed", "dispatched", "delivered"].includes(p.status) && <p><Link to={`/pick-lists/${p.id}/print`} aria-label={`Print delivery note ${p.reference}`}>Print delivery note</Link></p>}
      {p.packages !== null && <p className="muted">{p.packages} package(s){p.pack_note ? ` · ${p.pack_note}` : ""}</p>}
      {p.carrier && <p className="muted">Sent with {p.carrier}{p.waybill ? ` · ${p.waybill}` : ""}</p>}
      {p.closing_note && <p className="muted">Note: {p.closing_note}</p>}
    </div>
  );
}

export function PickListsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Pick>("/sales/pick-lists/");
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <h1>Pick, pack and dispatch</h1>
      <p className="muted">Start a pick list from Customer orders or Online orders. Picking moves no stock: the sale already did (online) or the order is a paper document.</p>
      {error && <p className="error">{error}</p>}
      <table>
        <thead><tr><th>List</th><th>Order</th><th>Customer</th><th>Status</th></tr></thead>
        <tbody>
          {rows.map((p) => (
            <FragmentRow key={p.id}>
              <tr><td><button className="link" aria-label={`Open ${p.reference}`} onClick={() => setOpen(open === p.id ? null : p.id)}>{p.reference}</button></td>
                <td>{p.order_reference}</td><td>{p.customer_name}</td><td><span className={`badge ${BADGE[p.status] ?? ""}`}>{label(p.status)}</span></td></tr>
              {open === p.id && <tr><td colSpan={4}><Detail p={p} can={can("sales.pick.manage")} onChange={reload} /></td></tr>}
            </FragmentRow>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={4} className="muted">No pick lists yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/** "Start picking" button for the order screens. */
export function StartPicking({ kind, id, reference, onDone }: { kind: "order" | "web_order"; id: number; reference: string; onDone?: () => void }) {
  const { can } = useAuth();
  const [key] = useState(() => crypto.randomUUID()); const [msg, setMsg] = useState(""); const [done, setDone] = useState(false);
  if (!can("sales.pick.manage")) return null;
  async function go() {
    setMsg("");
    try { await api("/sales/pick-lists/", { method: "POST", json: { client_key: key, [kind]: id } }); setDone(true); onDone?.(); } catch (x) { setMsg(errorText(x)); }
  }
  return <>{done ? <span className="muted">Pick list started</span> : <button className="secondary" aria-label={`Start picking ${reference}`} onClick={() => void go()}>Start picking</button>}{msg && <span role="alert" className="error"> {msg}</span>}</>;
}
