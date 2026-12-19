import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

interface Branch { id: number; company: number; name: string }
interface Loc { id: number; code: string; branch: number | null }
const REASONS = [["putaway", "Putaway from receiving"], ["rebin", "Move to another bin"], ["replenish", "Replenish a pick location"], ["other", "Other (explain in the memo)"]];
function FragmentRow({ children }: { children: React.ReactNode }) { return <>{children}</>; }

// ---- transfers --------------------------------------------------------------------------------------------------
interface TLine { line_no: number; sku: string; from_code: string; to_code: string; quantity: string }
interface Transfer { id: number; reference: string; status: string; reason_code: string; memo: string; reversed_reason: string; created_at: string; lines: TLine[] }
interface TDraft { variant: VariantOption | null; from: string; to: string; qty: string }
const tblank = (): TDraft => ({ variant: null, from: "", to: "", qty: "" });

function NewTransfer({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/");
  const locations = useList<Loc>("/locations/");
  const [branch, setBranch] = useState(""); const [reason, setReason] = useState("rebin"); const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<TDraft[]>([tblank()]); const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(() => crypto.randomUUID()); // one key per form: a second click never moves the stock twice
  const b = branches.rows.find((x) => String(x.id) === branch);
  const locs = locations.rows.filter((l) => String(l.branch) === branch);
  const set = (i: number, p: Partial<TDraft>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)));
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (lines.some((l) => !l.variant || !l.from || !l.to || !(Number(l.qty) > 0))) { setMsg("Every line needs a product, both locations and a quantity above zero."); return; }
    if (lines.some((l) => l.from === l.to)) { setMsg("A line cannot move stock to the same location."); return; }
    setBusy(true);
    try {
      await api("/inventory/transfers/", { method: "POST", json: { company: b!.company, branch: Number(branch), client_key: key, reason_code: reason, memo,
        lines: lines.map((l) => ({ variant: l.variant!.id, from_location: Number(l.from), to_location: Number(l.to), quantity: l.qty })) } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New transfer" style={{ margin: "16px 0" }}>
      <h2>New stock transfer</h2>
      <p className="muted">Moves stock between locations of one branch. It posts at once and does not change the value of stock.</p>
      <div className="grid">
        <div><label htmlFor="t-branch">Branch *</label>
          <select id="t-branch" required value={branch} onChange={(e) => { setBranch(e.target.value); setLines([tblank()]); }}><option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="t-reason">Reason *</label><select id="t-reason" value={reason} onChange={(e) => setReason(e.target.value)}>{REASONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
        <div><label htmlFor="t-memo">Memo{reason === "other" ? " *" : ""}</label><input id="t-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>From</th><th>To</th><th>Quantity</th><th /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td><VariantPicker id={`t-variant-${i}`} label={`Product ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v })} /></td>
            <td><select aria-label={`From ${i + 1}`} value={l.from} onChange={(e) => set(i, { from: e.target.value })}><option value="">Select…</option>{locs.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></td>
            <td><select aria-label={`To ${i + 1}`} value={l.to} onChange={(e) => set(i, { to: e.target.value })}><option value="">Select…</option>{locs.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></td>
            <td><input aria-label={`Quantity ${i + 1}`} inputMode="decimal" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} /></td>
            <td>{lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, tblank()])}>Add line</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Move stock</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function TransfersPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Transfer>("/inventory/transfers/");
  const [creating, setCreating] = useState(false); const [open, setOpen] = useState<number | null>(null); const [msg, setMsg] = useState("");
  async function reverse(t: Transfer) {
    const reason = window.prompt(`Why is ${t.reference} being reversed?`);
    if (!reason?.trim()) return;
    setMsg("");
    try { await api(`/inventory/transfers/${t.id}/reverse/`, { method: "POST", json: { reason: reason.trim() } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  const manage = can("inventory.transfer.create");
  return (
    <>
      <h1>Stock transfers</h1>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {creating && manage && <NewTransfer onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {manage && !creating && <p><button onClick={() => setCreating(true)}>New transfer</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Reason</th><th>Date</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((t) => (
            <FragmentRow key={t.id}>
              <tr><td><button className="link" aria-label={`Open ${t.reference}`} onClick={() => setOpen(open === t.id ? null : t.id)}>{t.reference}</button></td>
                <td>{label(t.reason_code)}</td><td>{new Date(t.created_at).toLocaleDateString()}</td>
                <td><span className={`badge ${t.status === "posted" ? "approved" : "cancelled"}`}>{label(t.status)}</span></td>
                <td>{manage && t.status === "posted" && <button className="secondary" aria-label={`Reverse ${t.reference}`} onClick={() => void reverse(t)}>Reverse</button>}</td></tr>
              {open === t.id && <tr><td colSpan={5}>
                <table><thead><tr><th>Item</th><th>From</th><th>To</th><th>Qty</th></tr></thead>
                  <tbody>{t.lines.map((l) => <tr key={l.line_no}><td>{l.sku}</td><td>{l.from_code}</td><td>{l.to_code}</td><td>{trimDecimal(l.quantity)}</td></tr>)}</tbody></table>
                {t.memo && <p className="muted">{t.memo}</p>}{t.reversed_reason && <p className="muted">Reversed: {t.reversed_reason}</p>}</td></tr>}
            </FragmentRow>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={5} className="muted">No transfers yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

// ---- cycle counts -----------------------------------------------------------------------------------------------
interface CLine { line_no: number; variant: number; sku: string; name: string; batch: number | null; expected?: string; counted: string | null; variance?: string | null }
interface Count { id: number; reference: string; status: string; blind: boolean; location_code: string; memo: string; closing_note: string; adjustment_reference: string; adjustment_status: string; lines: CLine[] }
const CBADGE: Record<string, string> = { open: "pending", closed: "approved", cancelled: "cancelled" };

function OpenCount({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/"); const locations = useList<Loc>("/locations/");
  const [branch, setBranch] = useState(""); const [loc, setLoc] = useState(""); const [blind, setBlind] = useState(true); const [msg, setMsg] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  const b = branches.rows.find((x) => String(x.id) === branch);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/inventory/counts/", { method: "POST", json: { company: b!.company, branch: Number(branch), location: Number(loc), client_key: key, blind } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="Open count" style={{ margin: "16px 0" }}>
      <h2>Open a count</h2>
      <p className="muted">Freezes what the system expects in the location. Only one count can be open per location.</p>
      <div className="grid">
        <div><label htmlFor="n-branch">Branch *</label><select id="n-branch" required value={branch} onChange={(e) => { setBranch(e.target.value); setLoc(""); }}><option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="n-loc">Location *</label><select id="n-loc" required value={loc} onChange={(e) => setLoc(e.target.value)}><option value="">Select…</option>{locations.rows.filter((l) => String(l.branch) === branch).map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></div>
      </div>
      <label><input type="checkbox" checked={blind} onChange={(e) => setBlind(e.target.checked)} /> Blind count (counters do not see the expected quantities)</label>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit">Open count</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function CountDetail({ c, can, onChange }: { c: Count; can: boolean; onChange: () => Promise<void> }) {
  const [typed, setTyped] = useState<Record<number, string>>({}); const [extra, setExtra] = useState<VariantOption | null>(null); const [extraQty, setExtraQty] = useState("");
  const [msg, setMsg] = useState("");
  const editing = c.status === "open" && can;
  async function call(path: string, json: object = {}) { setMsg(""); try { await api(`/inventory/counts/${c.id}/${path}/`, { method: "POST", json }); setTyped({}); setExtra(null); setExtraQty(""); await onChange(); } catch (x) { setMsg(errorText(x)); } }
  function save() {
    const entries = c.lines.filter((l) => typed[l.line_no] !== undefined && typed[l.line_no] !== "").map((l) => ({ variant: l.variant, batch: l.batch, counted: typed[l.line_no] }));
    if (extra && extraQty !== "") entries.push({ variant: extra.id, batch: null, counted: extraQty });
    if (entries.length) void call("counts", { entries });
  }
  function cancel() { const r = window.prompt(`Why is ${c.reference} being cancelled?`); if (r?.trim()) void call("cancel", { reason: r.trim() }); }
  return (
    <div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <table><thead><tr><th>Item</th>{c.lines.some((l) => l.expected !== undefined) && <th>Expected</th>}<th>Counted</th>{c.status !== "open" && <th>Difference</th>}</tr></thead>
        <tbody>{c.lines.map((l) => (
          <tr key={l.line_no}><td>{l.sku} {l.name}</td>{l.expected !== undefined && <td>{trimDecimal(l.expected)}</td>}
            <td>{editing
              ? <input aria-label={`Counted ${l.sku}`} inputMode="decimal" placeholder={l.counted === null ? "" : trimDecimal(l.counted)} value={typed[l.line_no] ?? ""} onChange={(e) => setTyped({ ...typed, [l.line_no]: e.target.value })} />
              : l.counted === null ? "—" : trimDecimal(l.counted)}</td>
            {c.status !== "open" && <td>{l.variance == null ? "—" : trimDecimal(l.variance)}</td>}</tr>))}
          {c.lines.length === 0 && <tr><td colSpan={4} className="muted">Nothing is expected here. Add what you find below.</td></tr>}</tbody></table>
      {editing && <>
        <div className="grid" style={{ marginTop: 8 }}>
          <div><VariantPicker id={`x-variant-${c.id}`} label="Add another item" value={extra} onChange={setExtra} /></div>
          <div><label htmlFor={`x-qty-${c.id}`}>Counted</label><input id={`x-qty-${c.id}`} inputMode="decimal" value={extraQty} onChange={(e) => setExtraQty(e.target.value)} /></div>
        </div>
        <p style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button aria-label={`Save counts ${c.reference}`} onClick={save}>Save counts</button>
          <button className="secondary" aria-label={`Refresh ${c.reference}`} onClick={() => void call("refresh")}>Re-count moved items</button>
          <button aria-label={`Finish ${c.reference}`} onClick={() => void call("finish", {})}>Finish count</button>
          <button className="secondary" aria-label={`Cancel ${c.reference}`} onClick={cancel}>Cancel count</button></p></>}
      {c.status === "closed" && (c.adjustment_reference
        ? <p>Differences were sent for approval as <strong>{c.adjustment_reference}</strong> ({label(c.adjustment_status)}). Stock changes only when that adjustment is approved and posted.</p>
        : <p>Counted stock matched the system. No adjustment needed.</p>)}
      {c.closing_note && <p className="muted">Note: {c.closing_note}</p>}
    </div>
  );
}

export function CountsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Count>("/inventory/counts/");
  const [creating, setCreating] = useState(false); const [open, setOpen] = useState<number | null>(null);
  const manage = can("inventory.count.manage");
  return (
    <>
      <h1>Cycle counts</h1>
      {error && <p className="error">{error}</p>}
      {creating && manage && <OpenCount onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {manage && !creating && <p><button onClick={() => setCreating(true)}>Open a count</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>Location</th><th>Items</th><th>Status</th></tr></thead>
        <tbody>
          {rows.map((c) => (
            <FragmentRow key={c.id}>
              <tr><td><button className="link" aria-label={`Open ${c.reference}`} onClick={() => setOpen(open === c.id ? null : c.id)}>{c.reference}</button></td>
                <td>{c.location_code}</td><td>{c.lines.length}</td><td><span className={`badge ${CBADGE[c.status] ?? ""}`}>{label(c.status)}</span></td></tr>
              {open === c.id && <tr><td colSpan={4}><CountDetail c={c} can={manage} onChange={reload} /></td></tr>}
            </FragmentRow>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={4} className="muted">No counts yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

// ---- stock sent between branches --------------------------------------------------------------------------------
interface BLine { line_no: number; sku: string; from_code: string; quantity: string; received: string }
interface BTransfer { id: number; reference: string; status: string; from_branch: number; from_branch_name: string; to_branch: number; to_branch_name: string; transit_code: string; memo: string; closing_note: string; lines: BLine[] }
interface BLoc extends Loc { kind: string; is_active: boolean }

function ShipForm({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/"); const locations = useList<BLoc>("/locations/");
  const [from, setFrom] = useState(""); const [to, setTo] = useState(""); const [transit, setTransit] = useState(""); const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<TDraft[]>([tblank()]); const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(() => crypto.randomUUID());
  const b = branches.rows.find((x) => String(x.id) === from);
  const set = (i: number, p: Partial<TDraft>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)));
  const sources = locations.rows.filter((l) => String(l.branch) === from && l.is_active && l.kind !== "transit");
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (lines.some((l) => !l.variant || !l.from || !(Number(l.qty) > 0))) { setMsg("Every line needs a product, where it comes from and a quantity above zero."); return; }
    setBusy(true);
    try {
      await api("/inventory/branch-transfers/", { method: "POST", json: { company: b!.company, from_branch: Number(from), to_branch: Number(to), transit_location: Number(transit), client_key: key, memo,
        lines: lines.map((l) => ({ variant: l.variant!.id, from_location: Number(l.from), quantity: l.qty })) } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="Send stock" style={{ margin: "16px 0" }}>
      <h2>Send stock to another branch</h2>
      <p className="muted">The stock leaves your bins now and waits in the other branch's in-transit location until they receive it. Its cost goes with it.</p>
      <div className="grid">
        <div><label htmlFor="b-from">From branch *</label><select id="b-from" required value={from} onChange={(e) => { setFrom(e.target.value); setLines([tblank()]); }}><option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="b-to">To branch *</label><select id="b-to" required value={to} onChange={(e) => { setTo(e.target.value); setTransit(""); }}><option value="">Select…</option>{branches.rows.filter((x) => String(x.id) !== from).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="b-transit">Their in-transit location *</label><select id="b-transit" required value={transit} onChange={(e) => setTransit(e.target.value)}><option value="">Select…</option>
          {locations.rows.filter((l) => String(l.branch) === to && l.kind === "transit" && l.is_active).map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></div>
        <div><label htmlFor="b-memo">Memo</label><input id="b-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      {to && locations.rows.every((l) => !(String(l.branch) === to && l.kind === "transit")) && <p className="muted">That branch has no in-transit location yet. Create one under Locations (kind: In transit).</p>}
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>Take from</th><th>Quantity</th><th /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td><VariantPicker id={`b-variant-${i}`} label={`Product ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v })} /></td>
            <td><select aria-label={`Take from ${i + 1}`} value={l.from} onChange={(e) => set(i, { from: e.target.value })}><option value="">Select…</option>{sources.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></td>
            <td><input aria-label={`Quantity ${i + 1}`} inputMode="decimal" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} /></td>
            <td>{lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, tblank()])}>Add line</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Send stock</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function Receive({ t, onChange }: { t: BTransfer; onChange: () => Promise<void> }) {
  const locations = useList<BLoc>("/locations/");
  const [qty, setQty] = useState<Record<number, string>>({}); const [bin, setBin] = useState<Record<number, string>>({}); const [msg, setMsg] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  const bins = locations.rows.filter((l) => l.branch === t.to_branch && l.kind !== "transit" && l.is_active);
  async function save() {
    setMsg("");
    const entries = t.lines.filter((l) => qty[l.line_no]).map((l) => ({ line_no: l.line_no, quantity: qty[l.line_no], location: Number(bin[l.line_no]) }));
    if (!entries.length) { setMsg("Enter how much of at least one line arrived."); return; }
    if (entries.some((e) => !e.location)) { setMsg("Choose the bin for every line you are receiving."); return; }
    try { await api(`/inventory/branch-transfers/${t.id}/receive/`, { method: "POST", json: { client_key: key, entries } }); await onChange(); } catch (x) { setMsg(errorText(x)); }
  }
  async function closeShort() {
    const r = window.prompt(`Why will the rest of ${t.reference} not arrive?`);
    if (!r?.trim()) return;
    try { await api(`/inventory/branch-transfers/${t.id}/close-short/`, { method: "POST", json: { reason: r.trim() } }); await onChange(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <table><thead><tr><th>Item</th><th>Sent</th><th>Received</th><th>Arrived now</th><th>Into bin</th></tr></thead>
        <tbody>{t.lines.map((l) => {
          const left = Number(l.quantity) - Number(l.received);
          return (<tr key={l.line_no}><td>{l.sku}</td><td>{trimDecimal(l.quantity)}</td><td>{trimDecimal(l.received)}</td>
            <td>{left > 0 && <input aria-label={`Arrived ${l.sku}`} inputMode="decimal" value={qty[l.line_no] ?? ""} onChange={(e) => setQty({ ...qty, [l.line_no]: e.target.value })} />}</td>
            <td>{left > 0 && <select aria-label={`Bin ${l.sku}`} value={bin[l.line_no] ?? ""} onChange={(e) => setBin({ ...bin, [l.line_no]: e.target.value })}><option value="">Select…</option>{bins.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select>}</td></tr>);
        })}</tbody></table>
      <p style={{ display: "flex", gap: 8 }}>
        <button aria-label={`Receive ${t.reference}`} onClick={() => void save()}>Receive</button>
        <button className="secondary" aria-label={`Close short ${t.reference}`} onClick={() => void closeShort()}>Rest will not arrive</button></p>
    </div>
  );
}

export function BranchTransfersPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<BTransfer>("/inventory/branch-transfers/");
  const [creating, setCreating] = useState(false); const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <h1>Stock between branches</h1>
      {error && <p className="error">{error}</p>}
      {creating && can("inventory.branchtransfer.ship") && <ShipForm onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {can("inventory.branchtransfer.ship") && !creating && <p><button onClick={() => setCreating(true)}>Send stock</button></p>}
      <table>
        <thead><tr><th>Reference</th><th>From</th><th>To</th><th>Status</th></tr></thead>
        <tbody>
          {rows.map((t) => (
            <FragmentRow key={t.id}>
              <tr><td><button className="link" aria-label={`Open ${t.reference}`} onClick={() => setOpen(open === t.id ? null : t.id)}>{t.reference}</button></td>
                <td>{t.from_branch_name}</td><td>{t.to_branch_name}</td><td><span className={`badge ${t.status === "received" ? "approved" : "pending"}`}>{t.status === "received" ? "Received" : "In transit"}</span></td></tr>
              {open === t.id && <tr><td colSpan={4}>
                {t.status === "in_transit" && can("inventory.branchtransfer.receive")
                  ? <Receive t={t} onChange={reload} />
                  : <><table><thead><tr><th>Item</th><th>From bin</th><th>Sent</th><th>Received</th></tr></thead>
                    <tbody>{t.lines.map((l) => <tr key={l.line_no}><td>{l.sku}</td><td>{l.from_code}</td><td>{trimDecimal(l.quantity)}</td><td>{trimDecimal(l.received)}</td></tr>)}</tbody></table>
                    {t.memo && <p className="muted">{t.memo}</p>}{t.closing_note && <p className="muted">{t.closing_note}</p>}</>}</td></tr>}
            </FragmentRow>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={4} className="muted">Nothing sent between branches yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
