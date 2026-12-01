import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

interface Branch { id: number; company: number; name: string }
interface Loc { id: number; code: string; kind: string; branch: number | null; is_active: boolean }
interface Rule { id: number; branch: number; variant: number; sku: string; location: number; location_code: string; priority: number; max_quantity: string | null }
interface Suggestion { quantity: string; unplaced: string; has_rules: boolean; placements: { location: number; code: string; quantity: string; room_before: string | null }[] }

function NewRule({ branches, onDone, onCancel }: { branches: Branch[]; onDone: () => Promise<void>; onCancel: () => void }) {
  const locations = useList<Loc>("/locations/");
  const [branch, setBranch] = useState(""); const [variant, setVariant] = useState<VariantOption | null>(null); const [bin, setBin] = useState("");
  const [priority, setPriority] = useState("10"); const [cap, setCap] = useState(""); const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const b = branches.find((x) => String(x.id) === branch);
  const bins = locations.rows.filter((l) => String(l.branch) === branch && l.kind === "bin" && l.is_active);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (!variant) { setMsg("Choose a product."); return; }
    setBusy(true);
    try {
      await api("/inventory/putaway-rules/", { method: "POST", json: { company: b!.company, branch: Number(branch), variant: variant.id, location: Number(bin), priority: Number(priority || 10), max_quantity: cap.trim() || null } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New putaway rule" style={{ margin: "16px 0" }}>
      <h2>New putaway rule</h2>
      <p className="muted">This item goes in this bin. Lower priority numbers are tried first. Leave capacity blank for no limit.</p>
      <div className="grid">
        <div><label htmlFor="pr-branch">Branch *</label><select id="pr-branch" required value={branch} onChange={(e) => { setBranch(e.target.value); setBin(""); }}><option value="">Select…</option>{branches.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label>Product</label><VariantPicker id="pr-variant" label="Product" value={variant} onChange={setVariant} /></div>
        <div><label htmlFor="pr-bin">Bin *</label><select id="pr-bin" required value={bin} onChange={(e) => setBin(e.target.value)}><option value="">Select…</option>{bins.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></div>
        <div><label htmlFor="pr-prio">Priority</label><input id="pr-prio" inputMode="numeric" value={priority} onChange={(e) => setPriority(e.target.value)} /></div>
        <div><label htmlFor="pr-cap">Capacity of this item in the bin</label><input id="pr-cap" inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)} /></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Save rule</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function Suggest({ branches }: { branches: Branch[] }) {
  const [branch, setBranch] = useState(""); const [variant, setVariant] = useState<VariantOption | null>(null); const [qty, setQty] = useState("");
  const [result, setResult] = useState<Suggestion | null>(null); const [msg, setMsg] = useState("");
  const b = branches.find((x) => String(x.id) === branch);
  async function ask(e: FormEvent) {
    e.preventDefault(); setMsg(""); setResult(null);
    if (!variant) { setMsg("Choose a product."); return; }
    try { setResult(await api<Suggestion>(`/inventory/putaway-suggest/?company=${b!.company}&branch=${branch}&variant=${variant.id}&quantity=${encodeURIComponent(qty)}`)); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <form className="card" onSubmit={ask} aria-label="Where should it go" style={{ margin: "16px 0" }}>
      <h2>Where should it go?</h2>
      <div className="grid">
        <div><label htmlFor="sg-branch">Branch *</label><select id="sg-branch" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label>Product</label><VariantPicker id="sg-variant" label="Product to put away" value={variant} onChange={setVariant} /></div>
        <div><label htmlFor="sg-qty">Quantity *</label><input id="sg-qty" required inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} /></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p><button type="submit">Suggest bins</button></p>
      {result && (
        <div role="status">
          {result.placements.map((p) => <p key={p.location}>Put <strong>{trimDecimal(p.quantity)}</strong> in <strong>{p.code}</strong>{p.room_before !== null ? ` (room for ${trimDecimal(p.room_before)})` : ""}</p>)}
          {Number(result.unplaced) > 0 && <p className="error">{trimDecimal(result.unplaced)} could not be placed{result.has_rules ? ": every bin with a rule is full." : ": this item has no putaway rule."}</p>}
        </div>)}
    </form>
  );
}

export default function PutawayPage() {
  const { can, companyId, me } = useAuth();
  const branches: Branch[] = (me?.companies.find((c) => c.id === companyId)?.branches ?? []).map((b) => ({ id: b.id, company: companyId ?? 0, name: b.name }));
  const { rows, error, loading, reload } = useList<Rule>("/inventory/putaway-rules/");
  const [creating, setCreating] = useState(false); const [msg, setMsg] = useState("");
  async function remove(r: Rule) {
    setMsg("");
    try { await api(`/inventory/putaway-rules/${r.id}/`, { method: "DELETE" }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Putaway rules</h1>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {creating && can("inventory.putaway.manage") && <NewRule branches={branches} onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {can("inventory.putaway.manage") && !creating && <p><button onClick={() => setCreating(true)}>New rule</button></p>}
      <Suggest branches={branches} />
      <table>
        <thead><tr><th>Product</th><th>Bin</th><th>Priority</th><th>Capacity</th><th /></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}><td>{r.sku}</td><td>{r.location_code}</td><td>{r.priority}</td><td>{r.max_quantity ? trimDecimal(r.max_quantity) : "No limit"}</td>
              <td>{can("inventory.putaway.manage") && <button className="secondary" aria-label={`Remove rule ${r.sku} ${r.location_code}`} onClick={() => void remove(r)}>Remove</button>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={5} className="muted">No putaway rules yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
