import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

interface Line { line_no: number; sku: string; location_code: string; quantity_delta: string; unit_cost: string | null }
interface Adjustment { id: number; reference: string; status: string; reason_code: string; memo: string; estimated_value: string | null; lines: Line[] }
interface Branch { id: number; company: number; name: string }
interface Loc { id: number; code: string; branch: number | null }

const REASONS = [["count_correction", "Count correction"], ["damage", "Damaged"], ["expired", "Expired"],
  ["theft", "Theft or loss"], ["found", "Found stock"], ["other", "Other (explain in the memo)"]];
const BADGE: Record<string, string> = { pending_approval: "pending", approved: "approved", completed: "approved", rejected: "rejected", cancelled: "cancelled" };

interface DraftLine { variant: VariantOption | null; location: string; delta: string; cost: string }
const blank = (): DraftLine => ({ variant: null, location: "", delta: "", cost: "" });

function NewAdjustment({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const { me } = useAuth();
  const branches = useList<Branch>("/branches/");
  const locations = useList<Loc>("/locations/");
  const [branch, setBranch] = useState("");
  const [reason, setReason] = useState("count_correction");
  const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([blank()]);
  const [msg, setMsg] = useState("");
  const [saving, setSaving] = useState(false);
  const b = branches.rows.find((x) => String(x.id) === branch);
  const company = b?.company ?? me?.companies[0]?.id;
  const locs = locations.rows.filter((l) => String(l.branch) === branch);
  const set = (i: number, patch: Partial<DraftLine>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));

  async function save(e: FormEvent) {
    e.preventDefault();
    setMsg("");
    if (lines.some((l) => !l.variant || !l.location || l.delta === "" || Number(l.delta) === 0)) { setMsg("Every line needs a product, a location and a non-zero quantity change."); return; }
    if (reason === "other" && !memo.trim()) { setMsg("Explain the adjustment in the memo."); return; }
    setSaving(true);
    try {
      await api("/inventory/adjustments/", { method: "POST", json: {
        company, branch: Number(branch), reason_code: reason, memo,
        lines: lines.map((l) => ({ variant: l.variant!.id, location: Number(l.location), quantity_delta: l.delta, unit_cost: l.cost === "" ? null : l.cost })),
      } });
      await onDone();
    } catch (err) { setMsg(errorText(err)); } finally { setSaving(false); }
  }

  return (
    <form className="card" onSubmit={save} aria-label="New adjustment" style={{ margin: "16px 0" }}>
      <h2>New adjustment</h2>
      <div className="grid">
        <div><label htmlFor="adj-branch">Branch *</label>
          <select id="adj-branch" value={branch} required onChange={(e) => { setBranch(e.target.value); setLines([blank()]); }}>
            <option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select></div>
        <div><label htmlFor="adj-reason">Reason *</label>
          <select id="adj-reason" value={reason} onChange={(e) => setReason(e.target.value)}>{REASONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
        <div><label htmlFor="adj-memo">Memo{reason === "other" ? " *" : ""}</label>
          <input id="adj-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      {branch && locs.length === 0 && !locations.loading && <p className="muted">This branch has no locations yet. Add one under Locations first.</p>}
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>Location</th><th>Quantity change (+/−)</th><th>Unit cost (for gains)</th><th /></tr></thead>
        <tbody>
          {lines.map((l, i) => (
            <tr key={i}>
              <td><VariantPicker id={`adj-variant-${i}`} label={`Product ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v })} /></td>
              <td><select aria-label={`Location ${i + 1}`} value={l.location} onChange={(e) => set(i, { location: e.target.value })}>
                <option value="">Select…</option>{locs.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></td>
              <td><input aria-label={`Quantity change ${i + 1}`} type="number" step="any" value={l.delta} onChange={(e) => set(i, { delta: e.target.value })} /></td>
              <td><input aria-label={`Unit cost ${i + 1}`} type="number" step="any" min="0" value={l.cost} onChange={(e) => set(i, { cost: e.target.value })} /></td>
              <td>{lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))} aria-label={`Remove line ${i + 1}`}>Remove</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, blank()])}>Add line</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}>
        <button type="submit" disabled={saving}>Save draft</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </p>
    </form>
  );
}

export default function AdjustmentsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Adjustment>("/inventory/adjustments/");
  const [creating, setCreating] = useState(false);
  const [msg, setMsg] = useState("");
  const canCreate = can("inventory.adjustment.create");
  const canPost = can("inventory.adjustment.post");

  async function act(a: Adjustment, action: "submit" | "post" | "cancel") {
    setMsg("");
    let json: unknown;
    if (action === "cancel") {
      const reason = window.prompt(`Why are you cancelling ${a.reference}?`);
      if (!reason?.trim()) return;
      json = { reason: reason.trim() };
    }
    try { await api(`/inventory/adjustments/${a.id}/${action}/`, { method: "POST", json: json ?? {} }); await reload(); }
    catch (e) { setMsg(errorText(e)); }
  }

  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <h1 style={{ margin: 0 }}>Stock adjustments</h1><span style={{ flex: 1 }} />
        {canCreate && !creating && <button onClick={() => setCreating(true)}>New adjustment</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      {creating && canCreate && <NewAdjustment onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      <div className="card table-wrap" style={{ marginTop: 16 }}>
        <table>
          <thead><tr><th>Reference</th><th>Reason</th><th>Status</th><th style={{ textAlign: "right" }}>Est. value</th><th style={{ textAlign: "right" }}>Lines</th><th /></tr></thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.id}>
                <td>{a.reference}</td><td>{label(a.reason_code)}</td>
                <td><span className={`badge ${BADGE[a.status] ?? ""}`}>{label(a.status)}</span></td>
                <td style={{ textAlign: "right" }}>{a.estimated_value == null ? "—" : money(a.estimated_value)}</td>
                <td style={{ textAlign: "right" }}>{a.lines.length}</td>
                <td style={{ display: "flex", gap: 6 }}>
                  {a.status === "draft" && canCreate && <button className="secondary" onClick={() => void act(a, "submit")}>Submit for approval</button>}
                  {a.status === "pending_approval" && <span className="muted">Waiting for approval</span>}
                  {a.status === "approved" && canPost && <button onClick={() => void act(a, "post")}>Post to stock</button>}
                  {["draft", "approved", "rejected"].includes(a.status) && canCreate && <button className="secondary" onClick={() => void act(a, "cancel")}>Cancel</button>}
                </td>
              </tr>
            ))}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={6} className="muted">No adjustments yet.{canCreate ? " Use “New adjustment” to correct a count or record damage." : ""}</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
