import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

interface Level { id: number; branch: number; variant: number; sku: string; min_quantity: string; reorder_quantity: string | null }

export default function ReorderLevelsPage() {
  const { can, companyId, me } = useAuth();
  const branches = me?.companies.find((c) => c.id === companyId)?.branches ?? [];
  const { rows, error, loading, reload } = useList<Level>("/inventory/reorder-levels/");
  const [branch, setBranch] = useState(""); const [variant, setVariant] = useState<VariantOption | null>(null);
  const [min, setMin] = useState(""); const [order, setOrder] = useState(""); const [msg, setMsg] = useState("");
  const name = (id: number) => branches.find((b) => b.id === id)?.name ?? String(id);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (!variant) { setMsg("Choose a product."); return; }
    try {
      await api("/inventory/reorder-levels/", { method: "POST", json: { company: companyId, branch: Number(branch), variant: variant.id, min_quantity: min, reorder_quantity: order.trim() || null } });
      setMin(""); setOrder(""); setVariant(null); await reload();
    } catch (x) { setMsg(errorText(x)); }
  }
  async function remove(l: Level) {
    setMsg("");
    try { await api(`/inventory/reorder-levels/${l.id}/`, { method: "DELETE" }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Reorder levels</h1>
      <p className="muted">The least of an item a branch wants on hand. At or below it, the item shows on the Low stock report. Setting a level again changes it.</p>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {can("inventory.reorder.manage") && (
        <form className="card" onSubmit={save} aria-label="Set reorder level" style={{ margin: "16px 0" }}>
          <div className="grid">
            <div><label htmlFor="rl-branch">Branch *</label><select id="rl-branch" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
            <div><label>Product</label><VariantPicker id="rl-variant" label="Product" value={variant} onChange={setVariant} /></div>
            <div><label htmlFor="rl-min">Minimum on hand *</label><input id="rl-min" required inputMode="decimal" value={min} onChange={(e) => setMin(e.target.value)} /></div>
            <div><label htmlFor="rl-order">Usual order quantity</label><input id="rl-order" inputMode="decimal" value={order} onChange={(e) => setOrder(e.target.value)} /></div>
          </div>
          <p><button type="submit">Save level</button></p>
        </form>)}
      <table>
        <thead><tr><th>Branch</th><th>Product</th><th>Minimum</th><th>Usual order</th><th /></tr></thead>
        <tbody>
          {rows.map((l) => (
            <tr key={l.id}><td>{name(l.branch)}</td><td>{l.sku}</td><td>{trimDecimal(l.min_quantity)}</td><td>{l.reorder_quantity ? trimDecimal(l.reorder_quantity) : ""}</td>
              <td>{can("inventory.reorder.manage") && <button className="secondary" aria-label={`Remove level ${l.sku}`} onClick={() => void remove(l)}>Remove</button>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={5} className="muted">No reorder levels yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
