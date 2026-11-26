import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";
import MasterData from "./MasterData";

const BADGE: Record<string, string> = { pending_approval: "pending", approved: "approved", completed: "approved", rejected: "rejected", cancelled: "cancelled" };
const STATE: Record<string, string> = { not_received: "Nothing received", partly_received: "Partly received", fully_received: "Fully received" };
const uuid = () => crypto.randomUUID();
interface Branch { id: number; company: number; name: string }
interface Supplier { id: number; company: number; code: string; name: string; is_active: boolean }
interface Loc { id: number; code: string; branch: number | null }

// --- suppliers -------------------------------------------------------------------------------------------
export function SuppliersPage() {
  const { me } = useAuth();
  const options = (me?.companies ?? []).map((c) => ({ value: c.id, label: `${c.code} ${c.name}` }));
  const only = options.length === 1 ? options[0].value : "";
  return (
    <MasterData title="Suppliers" noun="supplier" path="/purchasing/suppliers/" managePerm="purchasing.supplier.manage"
      emptyHint="Add the businesses you buy from. Nothing is pre-loaded."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "code", label: "Code", required: true, createOnly: true }, { name: "name", label: "Name", required: true },
        { name: "phone", label: "Phone" }, { name: "email", label: "Email" }, { name: "address", label: "Address" },
        { name: "payment_terms_days", label: "Payment terms (days)", type: "number", default: 0 },
        { name: "is_active", label: "Active", type: "boolean", default: "true" }]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) },
        { header: "Phone", cell: (r) => String(r.phone || "—") }, { header: "Terms", cell: (r) => (Number(r.payment_terms_days) ? `${r.payment_terms_days} days` : "On delivery") },
        { header: "Active", cell: (r) => (r.is_active ? "Yes" : "No") }]} />
  );
}

// --- purchase orders -------------------------------------------------------------------------------------
interface OLine { line_no: number; variant: number; sku: string; product_name: string; track_batches: boolean; track_expiry: boolean; quantity: string; unit_cost: string; received_quantity: string }
interface Order { id: number; company: number; branch: number; reference: string; status: string; receipt_state: string; supplier: number; supplier_name: string; order_date: string; total_value: string; lines: OLine[] }
interface DraftLine { variant: VariantOption | null; qty: string; cost: string }
const blank = (): DraftLine => ({ variant: null, qty: "", cost: "" });

function NewOrder({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/");
  const suppliers = useList<Supplier>("/purchasing/suppliers/");
  const [branch, setBranch] = useState("");
  const [supplier, setSupplier] = useState("");
  const [date, setDate] = useState("");
  const [expected, setExpected] = useState("");
  const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([blank()]);
  const [msg, setMsg] = useState("");
  const company = branches.rows.find((b) => String(b.id) === branch)?.company;
  const set = (i: number, p: Partial<DraftLine>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)));
  const total = lines.reduce((n, l) => n + (Number(l.qty) || 0) * (Number(l.cost) || 0), 0);

  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (lines.some((l) => !l.variant || !(Number(l.qty) > 0) || l.cost === "")) { setMsg("Every line needs a product, a quantity above zero and a unit cost."); return; }
    try {
      await api("/purchasing/orders/", { method: "POST", json: { company, branch: Number(branch), supplier: Number(supplier), order_date: date, expected_date: expected || null, memo,
        lines: lines.map((l) => ({ variant: l.variant!.id, quantity: l.qty, unit_cost: l.cost })) } });
      await onDone();
    } catch (err) { setMsg(errorText(err)); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New purchase order" style={{ margin: "16px 0" }}>
      <h2>New purchase order</h2>
      <div className="grid">
        <div><label htmlFor="po-branch">Deliver to branch *</label>
          <select id="po-branch" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.rows.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
        <div><label htmlFor="po-supplier">Supplier *</label>
          <select id="po-supplier" required value={supplier} onChange={(e) => setSupplier(e.target.value)}><option value="">Select…</option>
            {suppliers.rows.filter((s) => s.is_active && (!company || s.company === company)).map((s) => <option key={s.id} value={s.id}>{s.code} {s.name}</option>)}</select></div>
        <div><label htmlFor="po-date">Order date *</label><input id="po-date" type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></div>
        <div><label htmlFor="po-expected">Expected on</label><input id="po-expected" type="date" value={expected} onChange={(e) => setExpected(e.target.value)} /></div>
        <div><label htmlFor="po-memo">Memo</label><input id="po-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>Quantity</th><th>Unit cost</th><th /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td><VariantPicker id={`po-variant-${i}`} label={`Product ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v })} /></td>
            <td><input aria-label={`Quantity ${i + 1}`} type="number" step="any" min="0" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} /></td>
            <td><input aria-label={`Unit cost ${i + 1}`} type="number" step="any" min="0" value={l.cost} onChange={(e) => set(i, { cost: e.target.value })} /></td>
            <td>{lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, blank()])}>Add line</button> <span className="muted">Order value {money(String(total))}</span></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit">Save draft</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function PurchaseOrdersPage() {
  const { can } = useAuth();
  const nav = useNavigate();
  const { rows, error, loading, reload } = useList<Order>("/purchasing/orders/");
  const [creating, setCreating] = useState(false);
  const [msg, setMsg] = useState("");
  const canCreate = can("purchasing.order.create");
  const canReceive = can("purchasing.receipt.create");

  async function act(o: Order, action: "submit" | "cancel" | "close") {
    setMsg("");
    let json: unknown = {};
    if (action !== "submit") {
      const reason = window.prompt(action === "cancel" ? `Why are you cancelling ${o.reference}?` : `Why is ${o.reference} complete? (for example: supplier will not deliver the rest)`);
      if (!reason?.trim()) return;
      json = { reason: reason.trim() };
    }
    try { await api(`/purchasing/orders/${o.id}/${action}/`, { method: "POST", json }); await reload(); } catch (e) { setMsg(errorText(e)); }
  }
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <h1 style={{ margin: 0 }}>Purchase orders</h1><span style={{ flex: 1 }} />
        {canCreate && !creating && <button onClick={() => setCreating(true)}>New purchase order</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      {creating && canCreate && <NewOrder onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      <div className="card table-wrap" style={{ marginTop: 16 }}>
        <table>
          <thead><tr><th>Reference</th><th>Supplier</th><th>Date</th><th>Status</th><th>Delivery</th><th style={{ textAlign: "right" }}>Value</th><th /></tr></thead>
          <tbody>
            {rows.map((o) => (
              <tr key={o.id}>
                <td>{o.reference}</td><td>{o.supplier_name}</td><td>{o.order_date}</td>
                <td><span className={`badge ${BADGE[o.status] ?? ""}`}>{o.status === "completed" ? "Closed" : label(o.status)}</span></td>
                <td>{o.status === "approved" || o.status === "completed" ? STATE[o.receipt_state] : "—"}</td>
                <td style={{ textAlign: "right" }}>{money(o.total_value)}</td>
                <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {o.status === "draft" && canCreate && <button onClick={() => void act(o, "submit")}>Submit for approval</button>}
                  {o.status === "pending_approval" && <span className="muted">Waiting for approval</span>}
                  {o.status === "approved" && canReceive && o.receipt_state !== "fully_received" && <button onClick={() => nav(`/goods-receipts?order=${o.id}`)}>Receive goods</button>}
                  {o.status === "approved" && canCreate && o.receipt_state !== "not_received" && <button className="secondary" onClick={() => void act(o, "close")}>Close order</button>}
                  {["draft", "approved", "rejected"].includes(o.status) && o.receipt_state === "not_received" && canCreate && <button className="secondary" onClick={() => void act(o, "cancel")}>Cancel</button>}
                </td>
              </tr>
            ))}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={7} className="muted">No purchase orders yet.{canCreate ? " Add a supplier first, then use “New purchase order”." : ""}</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

// --- goods receipts --------------------------------------------------------------------------------------
interface RLine { id?: number; billed?: string; line_no: number; sku: string; quantity: string; unit_cost: string; ordered_unit_cost: string | null; batch_number: string | null }
interface Receipt { id: number; reference: string; supplier_name: string; order_reference: string | null; received_at: string; total_value: string; reversed: boolean; supplier_ref: string; lines: RLine[] }
interface RDraft { variant: VariantOption | null; sku: string; due?: string; qty: string; cost: string; batch: string; expiry: string; trackBatches: boolean; trackExpiry: boolean; fromOrder: boolean }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }

function AccountsPanel({ company }: { company: number }) {
  const accts = useList<Acct>(`/accounting/accounts/?company=${company}`);
  const [inv, setInv] = useState(""), [grni, setGrni] = useState(""), [payable, setPayable] = useState(""), [variance, setVariance] = useState(""), [msg, setMsg] = useState("");
  useEffect(() => { api<{ inventory: number | null; grni: number | null; payable?: number | null; price_variance?: number | null }>(`/purchasing/accounts/?company=${company}`).then((a) => { setPayable((x) => x || (a.payable ? String(a.payable) : "")); setVariance((x) => x || (a.price_variance ? String(a.price_variance) : "")); setInv((x) => x || (a.inventory ? String(a.inventory) : "")); setGrni((x) => x || (a.grni ? String(a.grni) : "")); }).catch(() => {}); }, [company]);
  const pick = (type: string) => accts.rows.filter((a) => a.type === type && a.is_postable && a.is_active);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/purchasing/accounts/", { method: "PUT", json: { company, inventory: Number(inv), grni: Number(grni), payable: payable ? Number(payable) : null, price_variance: variance ? Number(variance) : null } }); setMsg("Saved."); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="Purchasing accounts" style={{ margin: "16px 0" }}>
      <h2>Purchasing accounts</h2>
      <p className="muted">Receiving goods debits an inventory account and credits a “goods received, not invoiced” liability account. Choose both before the first receipt.</p>
      <div className="grid">
        <div><label htmlFor="pa-inv">Inventory account (asset)</label><select id="pa-inv" required value={inv} onChange={(e) => setInv(e.target.value)}><option value="">Select…</option>{pick("asset").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="pa-grni">Goods received, not invoiced (liability)</label><select id="pa-grni" required value={grni} onChange={(e) => setGrni(e.target.value)}><option value="">Select…</option>{pick("liability").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="pa-pay">Accounts payable, what we owe suppliers (liability)</label><select id="pa-pay" value={payable} onChange={(e) => setPayable(e.target.value)}><option value="">Not set (bills disabled)</option>{pick("liability").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="pa-var">Purchase price variance (expense)</label><select id="pa-var" value={variance} onChange={(e) => setVariance(e.target.value)}><option value="">Not set (a bill price must match the receipt)</option>{pick("expense").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
      </div>
      {msg && <p role="status" className={msg === "Saved." ? "muted" : "error"}>{msg}</p>}
      <p><button type="submit">Save accounts</button></p>
    </form>
  );
}

function ReceiveForm({ initialOrder, onDone, onCancel }: { initialOrder: string; onDone: () => Promise<void>; onCancel: () => void }) {
  const { can } = useAuth();
  const orders = useList<Order>("/purchasing/orders/?status=approved");
  const branches = useList<Branch>("/branches/");
  const suppliers = useList<Supplier>("/purchasing/suppliers/");
  const locations = useList<Loc>("/locations/");
  const [orderId, setOrderId] = useState(initialOrder);
  const [branch, setBranch] = useState("");
  const [supplier, setSupplier] = useState("");
  const [loc, setLoc] = useState("");
  const [ref, setRef] = useState("");
  const [lines, setLines] = useState<RDraft[]>([]);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const key = useRef(uuid()); // one key per form: a retry after a dropped connection can never receive twice
  const order = orders.rows.find((o) => String(o.id) === orderId);
  const direct = !orderId;
  const company = order?.company ?? branches.rows.find((b) => String(b.id) === branch)?.company;

  useEffect(() => {
    if (!order) return;
    setBranch(String(order.branch)); setSupplier(String(order.supplier));
    setLines(order.lines.filter((l) => Number(l.quantity) > Number(l.received_quantity)).map((l) => ({
      variant: { id: l.variant, sku: l.sku, label: `${l.sku} · ${l.product_name}` }, sku: l.sku, due: String(Number(l.quantity) - Number(l.received_quantity)),
      qty: String(Number(l.quantity) - Number(l.received_quantity)), cost: trimDecimal(l.unit_cost), batch: "", expiry: "", trackBatches: l.track_batches, trackExpiry: l.track_expiry, fromOrder: true })));
  }, [order]);
  const set = (i: number, p: Partial<RDraft>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)));
  const locs = locations.rows.filter((l) => String(l.branch) === branch);

  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const used = lines.filter((l) => Number(l.qty) > 0);
    if (!used.length) { setMsg("Enter a quantity for at least one line."); return; }
    if (used.some((l) => !l.variant || l.cost === "")) { setMsg("Every line needs a product and a unit cost."); return; }
    setBusy(true);
    try {
      await api("/purchasing/receipts/", { method: "POST", json: { company, branch: Number(branch), supplier: Number(supplier), purchase_order: order ? order.id : null,
        location: Number(loc), client_key: key.current, received_at: new Date().toISOString(), supplier_ref: ref,
        lines: used.map((l) => ({ variant: l.variant!.id, quantity: l.qty, unit_cost: l.cost, batch_number: l.batch, expiry_on: l.expiry || null })) } });
      await onDone();
    } catch (err) { setMsg(errorText(err)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="Receive goods" style={{ margin: "16px 0" }}>
      <h2>Receive goods</h2>
      <div className="grid">
        <div><label htmlFor="rg-order">Against order</label>
          <select id="rg-order" value={orderId} onChange={(e) => { setOrderId(e.target.value); if (!e.target.value) setLines([{ variant: null, sku: "", qty: "", cost: "", batch: "", expiry: "", trackBatches: false, trackExpiry: false, fromOrder: false }]); }}>
            {can("purchasing.receipt.direct") && <option value="">No order (direct receipt)</option>}
            {!can("purchasing.receipt.direct") && <option value="">Select an order…</option>}
            {orders.rows.filter((o) => o.receipt_state !== "fully_received").map((o) => <option key={o.id} value={o.id}>{o.reference} · {o.supplier_name}</option>)}</select></div>
        <div><label htmlFor="rg-branch">Branch *</label>
          <select id="rg-branch" required disabled={!direct} value={branch} onChange={(e) => { setBranch(e.target.value); setLoc(""); }}><option value="">Select…</option>{branches.rows.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
        <div><label htmlFor="rg-supplier">Supplier *</label>
          <select id="rg-supplier" required disabled={!direct} value={supplier} onChange={(e) => setSupplier(e.target.value)}><option value="">Select…</option>{suppliers.rows.filter((s) => s.is_active || String(s.id) === supplier).map((s) => <option key={s.id} value={s.id}>{s.code} {s.name}</option>)}</select></div>
        <div><label htmlFor="rg-loc">Put into location *</label>
          <select id="rg-loc" required value={loc} onChange={(e) => setLoc(e.target.value)}><option value="">Select…</option>{locs.map((l) => <option key={l.id} value={l.id}>{l.code}</option>)}</select></div>
        <div><label htmlFor="rg-ref">Supplier delivery note no.</label><input id="rg-ref" value={ref} maxLength={100} onChange={(e) => setRef(e.target.value)} /></div>
      </div>
      {branch && locs.length === 0 && !locations.loading && <p className="muted">This branch has no locations yet. Add one under Locations first.</p>}
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>Still due</th><th>Received now</th><th>Unit cost</th><th>Batch</th><th>Expiry</th><th /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td>{l.fromOrder ? l.variant?.label : <VariantPicker id={`rg-variant-${i}`} label={`Product ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v, trackBatches: !!v?.trackBatches, trackExpiry: !!v?.trackExpiry })} />}</td>
            <td>{l.due ?? "—"}</td>
            <td><input aria-label={`Received ${i + 1}`} type="number" step="any" min="0" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} /></td>
            <td><input aria-label={`Cost ${i + 1}`} type="number" step="any" min="0" value={l.cost} onChange={(e) => set(i, { cost: e.target.value })} /></td>
            <td>{l.trackBatches ? <input aria-label={`Batch ${i + 1}`} value={l.batch} onChange={(e) => set(i, { batch: e.target.value })} /> : <span className="muted">—</span>}</td>
            <td>{l.trackExpiry ? <input aria-label={`Expiry ${i + 1}`} type="date" value={l.expiry} onChange={(e) => set(i, { expiry: e.target.value })} /> : <span className="muted">—</span>}</td>
            <td>{!l.fromOrder && lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      {direct && <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, { variant: null, sku: "", qty: "", cost: "", batch: "", expiry: "", trackBatches: false, trackExpiry: false, fromOrder: false }])}>Add line</button></p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Receive into stock</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function GoodsReceiptsPage() {
  const { me, can } = useAuth();
  const [params, setParams] = useSearchParams();
  const { rows, error, loading, reload } = useList<Receipt>("/purchasing/receipts/");
  const initial = params.get("order") ?? "";
  const [open, setOpen] = useState(!!initial);
  const [msg, setMsg] = useState("");
  const canReceive = can("purchasing.receipt.create");
  const companyId = useMemo(() => me?.companies[0]?.id, [me]);

  async function reverse(r: Receipt) {
    setMsg("");
    const reason = window.prompt(`Why are you reversing ${r.reference}? The stock will be taken back out.`);
    if (!reason?.trim()) return;
    try { await api(`/purchasing/receipts/${r.id}/reverse/`, { method: "POST", json: { reason: reason.trim() } }); await reload(); } catch (e) { setMsg(errorText(e)); }
  }
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <h1 style={{ margin: 0 }}>Goods receipts</h1><span style={{ flex: 1 }} />
        {canReceive && !open && <button onClick={() => setOpen(true)}>Receive goods</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      {open && canReceive && <ReceiveForm initialOrder={initial} onCancel={() => { setOpen(false); setParams({}); }} onDone={async () => { setOpen(false); setParams({}); await reload(); }} />}
      <div className="card table-wrap" style={{ marginTop: 16 }}>
        <table>
          <thead><tr><th>Reference</th><th>Received</th><th>Supplier</th><th>Order</th><th>Delivery note</th><th style={{ textAlign: "right" }}>Value</th><th>Status</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.reference}</td><td>{new Date(r.received_at).toLocaleString()}</td><td>{r.supplier_name}</td><td>{r.order_reference ?? "Direct"}</td><td>{r.supplier_ref || "—"}</td>
                <td style={{ textAlign: "right" }}>{money(r.total_value)}</td>
                <td><span className={`badge ${r.reversed ? "cancelled" : "approved"}`}>{r.reversed ? "Reversed" : "In stock"}</span></td>
                <td>{!r.reversed && can("purchasing.receipt.reverse") && <button className="secondary" onClick={() => void reverse(r)}>Reverse</button>}</td>
              </tr>
            ))}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={8} className="muted">No goods received yet.{canReceive ? " Approve a purchase order, then use “Receive goods”." : ""}</td></tr>}
          </tbody>
        </table>
      </div>
      {companyId && can("purchasing.setup.manage") && <AccountsPanel company={companyId} />}
    </>
  );
}
