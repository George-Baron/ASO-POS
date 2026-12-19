import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { trimDecimal } from "../lib/format";
import ScanInput from "../components/ScanInput";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

function useBranch() {
  const { companyId, me } = useAuth();
  const branches = me?.companies.find((c) => c.id === companyId)?.branches ?? [];
  const [branch, setBranch] = useState("");
  useEffect(() => { if (!branch && branches.length === 1) setBranch(String(branches[0].id)); }, [branches, branch]);
  const picker = (
    <p><label htmlFor="sc-branch">Branch</label>{" "}
      <select id="sc-branch" value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></p>);
  return { companyId, branch, picker, branches };
}

// ---------------------------------------------------------------- Product finder
interface Hit {
  variant: number; sku: string; name: string; unit: string; matched_on: string; scanned_pack_quantity: string | null;
  packagings: { id: number; name: string; factor: string }[];
  bins: { location: string; batch: string; expiry_on: string | null; quantity: string }[];
  availability: { on_hand: string; reserved: string; held: string; expired: string; available: string };
}

export function ProductFinderPage() {
  const { companyId, branch, picker } = useBranch();
  const [q, setQ] = useState(""); const [hits, setHits] = useState<Hit[] | null>(null); const [err, setErr] = useState("");
  async function find(code: string) {
    setQ(code); setErr("");
    if (!branch) { setErr("Choose a branch."); return; }
    try { setHits((await api<{ results: Hit[] }>(`/inventory/finder/?company=${companyId}&branch=${branch}&q=${encodeURIComponent(code)}`)).results); } catch (x) { setErr(errorText(x)); }
  }
  return (
    <>
      <h1>Product finder</h1>
      <p className="muted">Scan a barcode or type a name or code. You see the packs, the bins and what is free to sell. Nothing here can be changed.</p>
      {picker}
      <ScanInput autoFocus onScan={(code) => void find(code)} />
      {err && <p role="alert" className="error">{err}</p>}
      {hits && hits.length === 0 && <p className="muted">Nothing found for “{q}”.</p>}
      {hits?.map((h) => (
        <section key={h.variant} className="card" aria-label={h.sku} style={{ margin: "12px 0" }}>
          <h2>{h.name} <span className="muted">{h.sku}</span></h2>
          {h.scanned_pack_quantity && <p>Scanned as {trimDecimal(h.scanned_pack_quantity)} × pack ({h.matched_on}).</p>}
          <p><strong>Free to sell: {trimDecimal(h.availability.available)} {h.unit}</strong> · On hand {trimDecimal(h.availability.on_hand)} · Reserved {trimDecimal(h.availability.reserved)} · On hold {trimDecimal(h.availability.held)}{Number(h.availability.expired) > 0 ? ` · Expired ${trimDecimal(h.availability.expired)}` : ""}</p>
          {h.packagings.length > 0 && <p>Packs: {h.packagings.map((p) => `${p.name} (${trimDecimal(p.factor)})`).join(", ")}</p>}
          <table><thead><tr><th>Bin</th><th>Batch</th><th>Expires</th><th>Quantity</th></tr></thead>
            <tbody>{h.bins.map((b, i) => <tr key={i}><td>{b.location}</td><td>{b.batch}</td><td>{b.expiry_on ?? ""}</td><td>{trimDecimal(b.quantity)}</td></tr>)}
              {h.bins.length === 0 && <tr><td colSpan={4} className="muted">No stock in any bin.</td></tr>}</tbody></table>
        </section>))}
    </>
  );
}

// ---------------------------------------------------------------- Holds
interface HoldRow { hold_ref: string; branch: number; variant: number; sku: string; batch: string; quantity: string; reason_code: string; note: string; recall: number | null }
const REASONS: [string, string][] = [["inspection", "Waiting for inspection"], ["quarantine", "Quarantine"], ["damage", "Damaged, waiting a decision"], ["other", "Other"]];

export function HoldsPage() {
  const { can } = useAuth();
  const { companyId, branch, picker } = useBranch();
  const [rows, setRows] = useState<HoldRow[]>([]); const [limit, setLimit] = useState<string | null>(null);
  const [variant, setVariant] = useState<VariantOption | null>(null); const [qty, setQty] = useState(""); const [reason, setReason] = useState("inspection"); const [note, setNote] = useState("");
  const [rel, setRel] = useState<HoldRow | null>(null); const [why, setWhy] = useState(""); const [second, setSecond] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback(async () => {
    if (!branch) { setRows([]); return; }
    try { const r = await api<{ results: HoldRow[]; release_limit: string | null }>(`/inventory/holds/?company=${companyId}&branch=${branch}`); setRows(r.results); setLimit(r.release_limit); }
    catch (x) { setMsg(errorText(x)); }
  }, [companyId, branch]);
  useEffect(() => { void load(); }, [load]);
  async function place(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (!variant) { setMsg("Choose a product."); return; }
    try { await api("/inventory/holds/", { method: "POST", json: { company: companyId, branch: Number(branch), variant: variant.id, quantity: qty, reason_code: reason, note } }); setQty(""); setNote(""); setVariant(null); await load(); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function release(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (!rel) return;
    try { await api("/inventory/holds/release/", { method: "POST", json: { company: companyId, hold_ref: rel.hold_ref, reason: why, second_person: second ? Number(second) : null } }); setRel(null); setWhy(""); setSecond(""); await load(); }
    catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Holds and quarantine</h1>
      <p className="muted">Held stock stays on hand but cannot be reserved, picked or sold. Releasing it needs a reason{limit ? `, and a second person when it is worth more than ${trimDecimal(limit)}` : ""}.</p>
      {picker}{msg && <p role="alert" className="error">{msg}</p>}
      {can("inventory.hold.manage") && branch && (
        <form className="card" onSubmit={place} aria-label="Put stock on hold" style={{ margin: "12px 0" }}>
          <div className="grid">
            <div><label>Product</label><VariantPicker id="hold-variant" label="Product" value={variant} onChange={setVariant} /></div>
            <div><label htmlFor="hold-qty">Quantity *</label><input id="hold-qty" required inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} /></div>
            <div><label htmlFor="hold-reason">Why *</label><select id="hold-reason" value={reason} onChange={(e) => setReason(e.target.value)}>{REASONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
            <div><label htmlFor="hold-note">Note</label><input id="hold-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></div>
          </div>
          <p><button type="submit">Put on hold</button></p>
        </form>)}
      {rel && (
        <form className="card" onSubmit={release} aria-label="Release hold">
          <h2>Release {rel.hold_ref} ({rel.sku}, {trimDecimal(rel.quantity)})</h2>
          <label htmlFor="rel-why">Reason *</label><input id="rel-why" required maxLength={500} value={why} onChange={(e) => setWhy(e.target.value)} />
          {limit && <><label htmlFor="rel-second">Second person's user number (needed above the limit)</label><input id="rel-second" inputMode="numeric" value={second} onChange={(e) => setSecond(e.target.value.replace(/\D/g, ""))} /></>}
          <p style={{ display: "flex", gap: 8 }}><button type="submit">Release stock</button><button type="button" className="secondary" onClick={() => setRel(null)}>Keep on hold</button></p>
        </form>)}
      <table>
        <thead><tr><th>Reference</th><th>Product</th><th>Batch</th><th>Quantity</th><th>Why</th><th /></tr></thead>
        <tbody>
          {rows.map((h) => (
            <tr key={h.hold_ref}><td>{h.hold_ref}</td><td>{h.sku}</td><td>{h.batch}</td><td>{trimDecimal(h.quantity)}</td><td>{h.recall ? "Recall" : h.reason_code}{h.note ? ` · ${h.note}` : ""}</td>
              <td>{can("inventory.hold.manage") && <button className="secondary" aria-label={`Release ${h.hold_ref}`} onClick={() => setRel(h)}>Release</button>}</td></tr>))}
          {rows.length === 0 && <tr><td colSpan={6} className="muted">{branch ? "Nothing is on hold." : "Choose a branch."}</td></tr>}
        </tbody>
      </table>
    </>
  );
}

// ---------------------------------------------------------------- Recalls
interface RecallRow { id: number; reference: string; reason: string; status: string; created_at: string }
interface Quant { id: number; sku: string; product_name: string; batch: number | null; batch_number: string | null }
interface Trace { moves: { batch: string; sku: string; move_type: string; quantity: string; posted_at: string }[]; sales: { detail: { sale: string; customer_id: number | null; batch: string; quantity: string }[]; by_customer: { customer_id: number | null; quantity: string; sales: number[] }[] } }

export function RecallsPage() {
  const { can, companyId } = useAuth();
  const [rows, setRows] = useState<RecallRow[]>([]); const [batches, setBatches] = useState<Quant[]>([]); const [picked, setPicked] = useState<number[]>([]);
  const [reason, setReason] = useState(""); const [msg, setMsg] = useState(""); const [trace, setTrace] = useState<{ ref: string; t: Trace } | null>(null);
  const load = useCallback(async () => {
    try {
      setRows((await api<{ results: RecallRow[] }>(`/inventory/recalls/?company=${companyId}`)).results);
      const q = await api<{ results: Quant[] }>("/stock/on-hand/?page_size=200");
      const seen = new Set<number>(); setBatches(q.results.filter((x) => x.batch && !seen.has(x.batch) && seen.add(x.batch)));
    } catch (x) { setMsg(errorText(x)); }
  }, [companyId]);
  useEffect(() => { void load(); }, [load]);
  async function start(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/inventory/recalls/", { method: "POST", json: { company: companyId, batches: picked, reason } }); setPicked([]); setReason(""); await load(); } catch (x) { setMsg(errorText(x)); }
  }
  async function show(r: RecallRow) {
    setMsg("");
    try {
      const [inv, sales] = await Promise.all([api<{ moves: Trace["moves"] }>(`/inventory/recalls/${r.id}/trace/`), api<Trace["sales"]>(`/sales/recalls/${r.id}/trace/`)]);
      setTrace({ ref: r.reference, t: { moves: inv.moves, sales } });
    } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Recalls</h1>
      <p className="muted">Starting a recall puts all remaining stock of the chosen batches on hold in every branch and lists where each unit went.</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {can("inventory.recall.manage") && (
        <form className="card" onSubmit={start} aria-label="Start recall" style={{ margin: "12px 0" }}>
          <fieldset><legend>Batches to recall</legend>
            {batches.map((b) => (
              <label key={b.batch} style={{ display: "block" }}><input type="checkbox" checked={picked.includes(b.batch!)} onChange={(e) => setPicked((p) => e.target.checked ? [...p, b.batch!] : p.filter((x) => x !== b.batch))} /> {b.sku} · batch {b.batch_number}</label>))}
            {batches.length === 0 && <span className="muted">No batch-tracked stock on hand.</span>}
          </fieldset>
          <label htmlFor="rc-why">Why *</label><input id="rc-why" required maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
          <p><button type="submit" disabled={picked.length === 0}>Hold batches and start recall</button></p>
        </form>)}
      <table>
        <thead><tr><th>Reference</th><th>Reason</th><th>Status</th><th /></tr></thead>
        <tbody>
          {rows.map((r) => <tr key={r.id}><td>{r.reference}</td><td>{r.reason}</td><td>{r.status}</td><td><button className="secondary" aria-label={`Trace ${r.reference}`} onClick={() => void show(r)}>Where did it go</button></td></tr>)}
          {rows.length === 0 && <tr><td colSpan={4} className="muted">No recalls.</td></tr>}
        </tbody>
      </table>
      {trace && (
        <section className="card" aria-label={`Trace ${trace.ref}`} style={{ marginTop: 16 }}>
          <h2>{trace.ref}: where the units went</h2>
          <h3>Customers who bought it</h3>
          <table><thead><tr><th>Customer</th><th>Units</th><th>Sales</th></tr></thead>
            <tbody>{trace.t.sales.by_customer.map((c, i) => <tr key={i}><td>{c.customer_id ?? "Walk-in (no customer on the sale)"}</td><td>{trimDecimal(c.quantity)}</td><td>{trace.t.sales.detail.filter((d) => c.sales.length && d.customer_id === c.customer_id).map((d) => d.sale).join(", ")}</td></tr>)}
              {trace.t.sales.by_customer.length === 0 && <tr><td colSpan={3} className="muted">No sales of these batches.</td></tr>}</tbody></table>
          <h3>Every stock movement</h3>
          <table><thead><tr><th>When</th><th>Batch</th><th>Movement</th><th>Quantity</th></tr></thead>
            <tbody>{trace.t.moves.map((m, i) => <tr key={i}><td>{m.posted_at.slice(0, 10)}</td><td>{m.batch}</td><td>{m.move_type}</td><td>{trimDecimal(m.quantity)}</td></tr>)}</tbody></table>
        </section>)}
    </>
  );
}

// ---------------------------------------------------------------- Replenishment
interface Suggestion { variant: number; sku: string; name: string; available: string; incoming: string; daily_rate: string; lead_time_days: number; reorder_level: string; suggested_quantity: string }

export function ReplenishmentPage() {
  const { can } = useAuth();
  const { companyId, branch, picker } = useBranch();
  const [rows, setRows] = useState<Suggestion[] | null>(null); const [msg, setMsg] = useState(""); const [done, setDone] = useState("");
  const load = useCallback(async () => {
    if (!branch) return;
    try { setRows((await api<{ results: Suggestion[] }>(`/purchasing/replenishment/?company=${companyId}&branch=${branch}`)).results); } catch (x) { setMsg(errorText(x)); }
  }, [companyId, branch]);
  useEffect(() => { void load(); }, [load]);
  async function make() {
    setMsg(""); setDone("");
    try {
      const r = await api<{ reference: string }>("/purchasing/requisitions/", { method: "POST", json: { company: companyId, branch: Number(branch), client_key: `rq-${Date.now()}`, from_suggestions: true } });
      setDone(`Requisition ${r.reference} created. It is a request to buy, not an order.`); await load();
    } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>What to reorder</h1>
      <p className="muted">Suggestions from each item's reorder level, how long the supplier takes and how fast it sells. A requisition is a request to buy; a buyer raises the order from it.</p>
      {picker}{msg && <p role="alert" className="error">{msg}</p>}{done && <p role="status">{done}</p>}
      {rows && (
        <table>
          <thead><tr><th>Product</th><th>Free now</th><th>Already coming</th><th>Sells a day</th><th>Lead time</th><th>Suggested</th></tr></thead>
          <tbody>
            {rows.map((s) => <tr key={s.variant}><td>{s.sku} {s.name}</td><td>{trimDecimal(s.available)}</td><td>{trimDecimal(s.incoming)}</td><td>{trimDecimal(s.daily_rate)}</td><td>{s.lead_time_days} days</td><td><strong>{trimDecimal(s.suggested_quantity)}</strong></td></tr>)}
            {rows.length === 0 && <tr><td colSpan={6} className="muted">Nothing needs ordering.</td></tr>}
          </tbody>
        </table>)}
      {rows && rows.length > 0 && can("purchasing.requisition.manage") && <p><button onClick={() => void make()}>Create requisition</button></p>}
    </>
  );
}
