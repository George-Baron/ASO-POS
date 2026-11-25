import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";
import MasterData from "./MasterData";
import SimpleList from "./SimpleList";

const METHODS = [["fixed", "Fixed price"], ["markup", "Cost plus markup %"], ["margin", "Target margin %"]];

// --- price levels + company pricing settings -------------------------------------------------------------
interface Settings { costing_method: string; rounding_step: string }

function SettingsPanel({ company }: { company: number }) {
  const { can } = useAuth();
  const [s, setS] = useState<Settings | null>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => { api<Settings>(`/pricing/settings/?company=${company}`).then(setS).catch((e) => setMsg(errorText(e))); }, [company]);
  if (!s) return msg ? <p className="error">{msg}</p> : null;
  const canManage = can("inventory.pricing.manage");
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { setS(await api<Settings>("/pricing/settings/", { method: "PUT", json: { company, rounding_step: s!.rounding_step, costing_method: s!.costing_method } })); setMsg("Saved."); }
    catch (err) { setMsg(errorText(err)); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="Pricing settings" style={{ margin: "16px 0" }}>
      <h2>Pricing settings</h2>
      <div className="grid">
        <div><label htmlFor="ps-round">Round prices to the nearest</label>
          <input id="ps-round" type="number" step="any" min="0" disabled={!canManage} value={s.rounding_step} onChange={(e) => setS({ ...s, rounding_step: e.target.value })} /></div>
        <div><label htmlFor="ps-cost">Costing method</label>
          <select id="ps-cost" disabled={!canManage} value={s.costing_method} onChange={(e) => setS({ ...s, costing_method: e.target.value })}>
            <option value="fifo">FIFO</option></select></div>
      </div>
      {msg && <p role="status" className={msg === "Saved." ? "muted" : "error"}>{msg}</p>}
      {canManage && <p><button type="submit">Save settings</button></p>}
    </form>
  );
}

export function PriceLevelsPage() {
  const { me, can } = useAuth();
  const [msg, setMsg] = useState("");
  const options = (me?.companies ?? []).map((c) => ({ value: c.id, label: `${c.code} ${c.name}` }));
  const only = options.length === 1 ? options[0].value : "";
  const companyId = typeof only === "number" ? only : me?.companies[0]?.id;
  return (
    <>
      {msg && <p className="error" role="alert">{msg}</p>}
      <MasterData title="Price levels" noun="price level" path="/pricing/levels/" managePerm="inventory.pricing.manage" noEdit
        emptyHint="Add the levels you sell at (for example Retail, Wholesale), or use “Add standard levels”. Nothing is pre-loaded."
        extraActions={(reload) => companyId ? (
          <button className="secondary" onClick={() => { setMsg(""); api(`/pricing/levels/standard/?company=${companyId}`, { method: "POST" }).then(reload).catch((e) => setMsg(errorText(e))); }}>Add standard levels</button>
        ) : null}
        fields={[{ name: "company", label: "Company", type: "select", required: true, options, default: only },
          { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true },
          { name: "sort_order", label: "Sort order", type: "number", default: 0 }]}
        columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) }, { header: "Active", cell: (r) => (r.is_active ? "Yes" : "No") }]} />
      {companyId && can("inventory.pricing.view") && <SettingsPanel company={companyId} />}
    </>
  );
}

// --- price lists -----------------------------------------------------------------------------------------
interface Item { sku: string; variant: number; method: string; value: string; min_quantity: string }
interface PList { id: number; name: string; level_code: string; status: string; is_active: boolean; start_date: string; end_date: string | null; priority: number; items: Item[] }
interface Level { id: number; company: number; code: string; name: string; is_active: boolean }
interface DraftItem { variant: VariantOption | null; method: string; value: string; min: string }
const blankItem = (): DraftItem => ({ variant: null, method: "fixed", value: "", min: "1" });
const BADGE: Record<string, string> = { pending_approval: "pending", approved: "approved", completed: "approved", rejected: "rejected", cancelled: "cancelled" };
const statusLabel = (p: PList) => (p.status === "completed" ? (p.is_active ? "Live" : "Replaced") : label(p.status));

function NewPriceList({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const levels = useList<Level>("/pricing/levels/");
  const [level, setLevel] = useState("");
  const [name, setName] = useState("");
  const [start, setStart] = useState("");
  const [priority, setPriority] = useState("0");
  const [items, setItems] = useState<DraftItem[]>([blankItem()]);
  const [msg, setMsg] = useState("");
  const company = levels.rows.find((l) => String(l.id) === level)?.company;
  const set = (i: number, p: Partial<DraftItem>) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, ...p } : x)));

  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const filled = items.filter((x) => x.variant || x.value !== "");
    if (filled.some((x) => !x.variant || x.value === "")) { setMsg("Every item needs a product and a value."); return; }
    try {
      await api("/pricing/lists/", { method: "POST", json: { company, level: Number(level), name, start_date: start, priority: Number(priority),
        items: filled.map((x) => ({ variant: x.variant!.id, method: x.method, value: x.value, min_quantity: x.min })) } });
      await onDone();
    } catch (err) { setMsg(errorText(err)); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New price list" style={{ margin: "16px 0" }}>
      <h2>New price list</h2>
      <div className="grid">
        <div><label htmlFor="pl-level">Level *</label>
          <select id="pl-level" required value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="">Select…</option>{levels.rows.filter((l) => l.is_active).map((l) => <option key={l.id} value={l.id}>{l.code} {l.name}</option>)}</select></div>
        <div><label htmlFor="pl-name">Name *</label><input id="pl-name" required value={name} onChange={(e) => setName(e.target.value)} /></div>
        <div><label htmlFor="pl-start">Starts on *</label><input id="pl-start" type="date" required value={start} onChange={(e) => setStart(e.target.value)} /></div>
        <div><label htmlFor="pl-prio">Priority</label><input id="pl-prio" type="number" value={priority} onChange={(e) => setPriority(e.target.value)} /></div>
      </div>
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Product</th><th>Method</th><th>Value</th><th>Min. quantity</th><th /></tr></thead>
        <tbody>{items.map((x, i) => (
          <tr key={i}>
            <td><VariantPicker id={`pl-variant-${i}`} label={`Product ${i + 1}`} value={x.variant} onChange={(v) => set(i, { variant: v })} /></td>
            <td><select aria-label={`Method ${i + 1}`} value={x.method} onChange={(e) => set(i, { method: e.target.value })}>{METHODS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></td>
            <td><input aria-label={`Value ${i + 1}`} type="number" step="any" min="0" value={x.value} onChange={(e) => set(i, { value: e.target.value })} /></td>
            <td><input aria-label={`Min quantity ${i + 1}`} type="number" step="any" min="0" value={x.min} onChange={(e) => set(i, { min: e.target.value })} /></td>
            <td>{items.length > 1 && <button type="button" className="secondary" onClick={() => setItems((xs) => xs.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setItems((xs) => [...xs, blankItem()])}>Add item</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit">Save draft</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function PriceListsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<PList>("/pricing/lists/");
  const [creating, setCreating] = useState(false);
  const [msg, setMsg] = useState("");
  const [warn, setWarn] = useState<Record<number, string[]>>({});
  const canManage = can("inventory.pricing.manage");
  const canPublish = can("inventory.pricing.publish");

  async function act(p: PList, action: "submit" | "publish" | "revise" | "cancel" | "withdraw") {
    setMsg("");
    let json: unknown = {};
    if (action === "cancel" || action === "withdraw") {
      const reason = window.prompt(`Reason for ${action === "cancel" ? "cancelling" : "withdrawing"} “${p.name}”?`);
      if (!reason?.trim()) return;
      json = { reason: reason.trim() };
    }
    try { await api(`/pricing/lists/${p.id}/${action}/`, { method: "POST", json }); await reload(); }
    catch (e) { setMsg(errorText(e)); }
  }
  async function belowCost(p: PList) {
    try {
      const r = await api<{ items: { sku?: string; price?: string; cost?: string }[] }>(`/pricing/lists/${p.id}/below-cost/`);
      setWarn((w) => ({ ...w, [p.id]: r.items.length ? r.items.map((i) => `${i.sku ?? "Item"} priced ${money(i.price)} below cost ${money(i.cost)}`) : ["No items below cost."] }));
    } catch (e) { setMsg(errorText(e)); }
  }

  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <h1 style={{ margin: 0 }}>Price lists</h1><span style={{ flex: 1 }} />
        {canManage && !creating && <button onClick={() => setCreating(true)}>New price list</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      {creating && canManage && <NewPriceList onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      <div className="card table-wrap" style={{ marginTop: 16 }}>
        <table>
          <thead><tr><th>Name</th><th>Level</th><th>Status</th><th>From</th><th style={{ textAlign: "right" }}>Items</th><th /></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.id}>
                <td>{p.name}{warn[p.id] && <ul className="muted" style={{ margin: "4px 0 0", paddingLeft: 16 }}>{warn[p.id].map((w) => <li key={w}>{w}</li>)}</ul>}</td>
                <td>{p.level_code}</td>
                <td><span className={`badge ${BADGE[p.status] ?? ""}`}>{statusLabel(p)}</span></td>
                <td>{p.start_date}</td><td style={{ textAlign: "right" }}>{p.items.length}</td>
                <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <button className="secondary" onClick={() => void belowCost(p)}>Check below cost</button>
                  {p.status === "draft" && canManage && <button onClick={() => void act(p, "submit")}>Submit for approval</button>}
                  {p.status === "pending_approval" && <span className="muted">Waiting for approval</span>}
                  {p.status === "approved" && canPublish && <button onClick={() => void act(p, "publish")}>Publish</button>}
                  {p.status === "completed" && p.is_active && canManage && <button className="secondary" onClick={() => void act(p, "revise")}>Revise</button>}
                  {p.status === "completed" && p.is_active && canPublish && <button className="secondary" onClick={() => void act(p, "withdraw")}>Withdraw</button>}
                  {["draft", "approved", "rejected"].includes(p.status) && canManage && <button className="secondary" onClick={() => void act(p, "cancel")}>Cancel</button>}
                </td>
              </tr>
            ))}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={6} className="muted">No price lists yet. Create a price level first, then use “New price list”.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

// --- history ---------------------------------------------------------------------------------------------
interface Hist { id: number; sku: string; price_list_name: string; method: string; value: string; price: string | null; cost: string | null; below_cost: boolean; recorded_at: string }
export function PriceHistoryPage() {
  return (
    <SimpleList<Hist> title="Price history" path="/pricing/history/" emptyHint="No price changes yet. Every published price is recorded here."
      columns={[{ header: "When", cell: (r) => new Date(r.recorded_at).toLocaleString() }, { header: "SKU", cell: (r) => r.sku },
        { header: "Price list", cell: (r) => r.price_list_name }, { header: "Method", cell: (r) => label(r.method) },
        { header: "Value", align: "right", cell: (r) => trimDecimal(r.value) }, { header: "Price", align: "right", cell: (r) => (r.price == null ? "—" : money(r.price)) },
        { header: "Below cost", cell: (r) => (r.below_cost ? "Yes" : "No") }]} />
  );
}
