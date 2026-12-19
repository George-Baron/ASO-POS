import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import { StartPicking } from "./picking";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

const uuid = () => crypto.randomUUID();
interface Branch { id: number; company: number; name: string }
interface DLine { line_no: number; sku: string; name: string; quantity: string; unit_price: string; discount_percent: string; line_subtotal: string }
interface Quote { id: number; reference: string; status: string; shown_status: string; valid_until: string; customer_name: string; customer_phone: string; total: string; tax_total: string; decline_reason: string; order: number | null; lines: DLine[] }
interface SOrder { id: number; reference: string; status: string; order_date: string; promised_date: string | null; customer_name: string; customer_phone: string; total: string; closing_note: string; quotation_reference: string | null; hold_reasons?: string; sales_rep?: number | null; lines: DLine[] }
interface Draft { variant: VariantOption | null; qty: string; price: string; disc: string }
const blank = (): Draft => ({ variant: null, qty: "", price: "", disc: "" });
const BADGE: Record<string, [string, string]> = {
  draft: ["Draft", ""], sent: ["Sent", "pending"], accepted: ["Accepted", "approved"], declined: ["Declined", "cancelled"], ordered: ["Ordered", "approved"], expired: ["Expired", "cancelled"],
  awaiting_approval: ["Waiting for approval", "pending"], open: ["Open", "pending"], fulfilled: ["Fulfilled", "approved"], cancelled: ["Cancelled", "cancelled"] };
const tag = (s: string) => { const [t, c] = BADGE[s] ?? [label(s), ""]; return <span className={`badge ${c}`}>{t}</span>; };

function DocForm({ kind, onDone, onCancel }: { kind: "quote" | "order"; onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/");
  const [branch, setBranch] = useState(""); const [name, setName] = useState(""); const [phone, setPhone] = useState("");
  const [date, setDate] = useState(""); const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<Draft[]>([blank()]);
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(uuid); // one key per form: a retry never writes the document twice
  const company = branches.rows.find((b) => String(b.id) === branch)?.company;
  const set = (i: number, p: Partial<Draft>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)));
  const title = kind === "quote" ? "New quotation" : "New customer order";
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (lines.some((l) => !l.variant || !(Number(l.qty) > 0))) { setMsg("Every line needs a product and a quantity above zero."); return; }
    setBusy(true);
    try {
      const rows = lines.map((l) => ({ variant: l.variant!.id, quantity: l.qty, unit_price: l.price === "" ? null : l.price, discount_percent: l.disc === "" ? "0" : l.disc }));
      const common = { company, branch: Number(branch), client_key: key, customer_name: name.trim(), customer_phone: phone.trim(), memo, lines: rows };
      if (kind === "quote") await api("/sales/quotations/", { method: "POST", json: { ...common, valid_until: date } });
      else await api("/sales/orders/", { method: "POST", json: { ...common, promised_date: date || null } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label={title} style={{ margin: "16px 0" }}>
      <h2>{title}</h2>
      <p className="muted">Leave a price empty to use the live price list. VAT and the discount limit follow the company rules. This document does not take stock or post to the books.</p>
      <div className="grid">
        <div><label htmlFor="d-branch">Branch *</label>
          <select id="d-branch" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.rows.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
        <div><label htmlFor="d-name">Customer name *</label><input id="d-name" required value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></div>
        <div><label htmlFor="d-phone">Customer phone</label><input id="d-phone" value={phone} maxLength={40} onChange={(e) => setPhone(e.target.value)} /></div>
        <div><label htmlFor="d-date">{kind === "quote" ? "Valid until *" : "Promised for"}</label><input id="d-date" type="date" required={kind === "quote"} value={date} onChange={(e) => setDate(e.target.value)} /></div>
        <div><label htmlFor="d-memo">Memo</label><input id="d-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>Quantity</th><th>Price (optional)</th><th>Discount %</th><th /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td><VariantPicker id={`d-variant-${i}`} label={`Product ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v })} /></td>
            <td><input aria-label={`Quantity ${i + 1}`} inputMode="decimal" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} /></td>
            <td><input aria-label={`Price ${i + 1}`} inputMode="decimal" value={l.price} onChange={(e) => set(i, { price: e.target.value })} /></td>
            <td><input aria-label={`Discount ${i + 1}`} inputMode="decimal" value={l.disc} onChange={(e) => set(i, { disc: e.target.value })} /></td>
            <td>{lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, blank()])}>Add line</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || !branch}>{kind === "quote" ? "Save quotation" : "Save order"}</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function Lines({ rows }: { rows: DLine[] }) {
  return (
    <table className="lines"><thead><tr><th>Item</th><th>Qty</th><th>Price</th><th>Disc %</th><th>Amount</th></tr></thead>
      <tbody>{rows.map((l) => <tr key={l.line_no}><td>{l.sku} {l.name}</td><td>{trimDecimal(l.quantity)}</td><td>{money(l.unit_price)}</td><td>{trimDecimal(l.discount_percent)}</td><td>{money(l.line_subtotal)}</td></tr>)}</tbody></table>
  );
}

export function QuotationsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Quote>("/sales/quotations/");
  const [creating, setCreating] = useState(false); const [open, setOpen] = useState<number | null>(null); const [msg, setMsg] = useState("");
  async function act(q: Quote, verb: string, json?: object) {
    setMsg("");
    try { await api(`/sales/quotations/${q.id}/${verb}/`, { method: "POST", json: json ?? {} }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  function decline(q: Quote) {
    const reason = window.prompt(`Why was ${q.reference} declined?`);
    if (reason?.trim()) void act(q, "decline", { reason: reason.trim() });
  }
  return (
    <>
      <h1>Quotations</h1>
      {error && <p className="error">{error}</p>}
      {msg && <p role="alert" className="error">{msg}</p>}
      {creating && <DocForm kind="quote" onDone={async () => { setCreating(false); await reload(); }} onCancel={() => setCreating(false)} />}
      {can("sales.quote.manage") && !creating && <p><button onClick={() => setCreating(true)}>New quotation</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Customer</th><th>Valid until</th><th>Total</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((q) => {
            const manage = can("sales.quote.manage");
            return (
              <FragmentRow key={q.id}>
                <tr><td><button className="link" aria-label={`Open ${q.reference}`} onClick={() => setOpen(open === q.id ? null : q.id)}>{q.reference}</button></td><td>{q.customer_name}</td><td>{q.valid_until}</td><td>{money(q.total)}</td><td>{tag(q.shown_status)}</td>
                  <td>
                    {manage && q.shown_status === "draft" && <button className="secondary" aria-label={`Send ${q.reference}`} onClick={() => void act(q, "send")}>Mark sent</button>}{" "}
                    {manage && q.shown_status === "sent" && <button className="secondary" aria-label={`Accept ${q.reference}`} onClick={() => void act(q, "accept")}>Customer accepted</button>}{" "}
                    {manage && (q.shown_status === "draft" || q.shown_status === "sent") && <button className="secondary" aria-label={`Decline ${q.reference}`} onClick={() => decline(q)}>Declined</button>}
                    {can("sales.order.manage") && q.status === "accepted" && <button aria-label={`Convert ${q.reference}`} onClick={() => void act(q, "convert")}>Make order</button>}
                  </td></tr>
                {open === q.id && <tr><td colSpan={6}><Lines rows={q.lines} />{q.decline_reason && <p className="muted">Declined: {q.decline_reason}</p>}</td></tr>}
              </FragmentRow>);
          })}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No quotations yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

function FragmentRow({ children }: { children: React.ReactNode }) { return <>{children}</>; }

export function SalesOrdersPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<SOrder>("/sales/orders/");
  const [creating, setCreating] = useState(false); const [open, setOpen] = useState<number | null>(null); const [msg, setMsg] = useState("");
  async function act(o: SOrder, verb: string, json: object) {
    setMsg("");
    try { await api(`/sales/orders/${o.id}/${verb}/`, { method: "POST", json }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  function cancel(o: SOrder) {
    const reason = window.prompt(`Why is ${o.reference} being cancelled?`);
    if (reason?.trim()) void act(o, "cancel", { reason: reason.trim() });
  }
  return (
    <>
      <h1>Customer orders</h1>
      {error && <p className="error">{error}</p>}
      {msg && <p role="alert" className="error">{msg}</p>}
      {creating && <DocForm kind="order" onDone={async () => { setCreating(false); await reload(); }} onCancel={() => setCreating(false)} />}
      {can("sales.order.manage") && !creating && <p><button onClick={() => setCreating(true)}>New order</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Customer</th><th>Promised</th><th>Total</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((o) => (
            <FragmentRow key={o.id}>
              <tr><td><button className="link" aria-label={`Open ${o.reference}`} onClick={() => setOpen(open === o.id ? null : o.id)}>{o.reference}</button></td><td>{o.customer_name}</td><td>{o.promised_date ?? "—"}</td><td>{money(o.total)}</td><td>{tag(o.status)}</td>
                <td>{can("sales.order.manage") && o.status === "open" && <>
                  <StartPicking kind="order" id={o.id} reference={o.reference} onDone={reload} />{" "}
                  <button aria-label={`Fulfil ${o.reference}`} onClick={() => void act(o, "fulfil", {})}>Fulfilled</button>{" "}
                  <button className="secondary" aria-label={`Cancel ${o.reference}`} onClick={() => cancel(o)}>Cancel</button></>}</td></tr>
              {open === o.id && <tr><td colSpan={6}><Lines rows={o.lines} />{o.status === "awaiting_approval" && <p role="status">Waiting for approval because of: {(o.hold_reasons || "").split(",").filter(Boolean).map((r) => r === "credit_limit" ? "the customer's credit limit" : r === "discount" ? "a discount above the allowed limit" : label(r)).join(" and ") || "policy"}. It cannot be invoiced or picked until a different person approves it in Approvals.</p>}{o.quotation_reference && <p className="muted">From quotation {o.quotation_reference}</p>}{o.closing_note && <p className="muted">Note: {o.closing_note}</p>}</td></tr>}
            </FragmentRow>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No customer orders yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
