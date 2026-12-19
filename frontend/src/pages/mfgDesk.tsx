import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { money } from "../lib/format";
import { useList } from "../components/useList";
import { co, Empty, Err, useAct, useBranches } from "./deskKit";

interface Wc { id: number; code: string; name: string; hourly_rate: string; hours_per_day: string; is_active: boolean }
interface Bom { id: number; code: string; name: string; version?: number; is_active: boolean }
interface Step { sequence: number; name: string; work_centre: number; work_centre_code: string; setup_minutes: string; run_minutes_per_unit: string }
interface Cost { conversion_cost: string; total_hours: string; steps: { sequence: number; name: string; work_centre: string; minutes: string; cost: string }[] }

export function WorkCentresPage() {
  const { can, companyId } = useAuth();
  const wc = useList<Wc>(`/manufacturing/work-centres/${co(companyId)}`);
  const { act, msg } = useAct(wc.reload);
  const [f, setF] = useState({ code: "", name: "", hourly_rate: "", hours_per_day: "8" });
  async function add(e: FormEvent) { e.preventDefault(); if (await act("/manufacturing/work-centres/", "POST", { company: companyId, ...f })) setF({ ...f, code: "", name: "", hourly_rate: "" }); }
  return (
    <>
      <h1>Work centres</h1>
      <p className="muted">Machines or work areas. The hourly cost is your own figure; it prices the labour and machine time on a recipe's route.</p>
      <Err msg={wc.error || msg} />
      {can("manufacturing.route.manage") && <form className="card" onSubmit={add} aria-label="New work centre" style={{ marginBottom: 16 }}>
        <div className="grid">
          <div><label htmlFor="c-c">Code *</label><input id="c-c" required maxLength={30} value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></div>
          <div><label htmlFor="c-n">Name *</label><input id="c-n" required maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
          <div><label htmlFor="c-r">Cost per hour *</label><input id="c-r" required inputMode="decimal" value={f.hourly_rate} onChange={(e) => setF({ ...f, hourly_rate: e.target.value })} /></div>
          <div><label htmlFor="c-h">Hours per day *</label><input id="c-h" required inputMode="decimal" value={f.hours_per_day} onChange={(e) => setF({ ...f, hours_per_day: e.target.value })} /></div>
        </div><p><button>Save work centre</button></p></form>}
      <table>
        <thead><tr><th>Code</th><th>Name</th><th>Cost per hour</th><th>Hours per day</th></tr></thead>
        <tbody>{wc.rows.map((c) => <tr key={c.id}><td>{c.code}</td><td>{c.name}</td><td>{money(c.hourly_rate)}</td><td>{c.hours_per_day}</td></tr>)}<Empty show={!wc.loading && wc.rows.length === 0} cols={4} text="No work centres yet." /></tbody>
      </table>
    </>
  );
}

export function RoutesPage() {
  const { can, companyId } = useAuth();
  const boms = useList<Bom>(`/manufacturing/boms/${co(companyId)}`);
  const wcs = useList<Wc>(`/manufacturing/work-centres/${co(companyId)}`);
  const [bom, setBom] = useState(""); const [steps, setSteps] = useState<{ name: string; work_centre: string; setup_minutes: string; run_minutes_per_unit: string }[]>([]);
  const [qty, setQty] = useState("1"); const [cost, setCost] = useState<Cost | null>(null); const [err, setErr] = useState(""); const [saved, setSaved] = useState("");
  const manage = can("manufacturing.route.manage");
  const { act, msg } = useAct(boms.reload);
  async function pick(id: string) {
    setBom(id); setCost(null); setSaved(""); setErr(""); if (!id) return setSteps([]);
    try { const r = await api<{ steps: Step[] }>(`/manufacturing/boms/${id}/route/`); setSteps(r.steps.map((s) => ({ name: s.name, work_centre: String(s.work_centre), setup_minutes: s.setup_minutes, run_minutes_per_unit: s.run_minutes_per_unit }))); } catch (x) { setErr(errorText(x)); }
  }
  async function save() { setErr(""); setSaved(""); try { await api(`/manufacturing/boms/${bom}/route/`, { method: "PUT", json: { steps: steps.map((s) => ({ ...s, work_centre: Number(s.work_centre) })) } }); setSaved("Route saved."); } catch (x) { setErr(errorText(x)); } }
  async function price() { setErr(""); try { setCost(await api<Cost>(`/manufacturing/boms/${bom}/costing/?quantity=${encodeURIComponent(qty)}`)); } catch (x) { setErr(errorText(x)); } }
  const set = (i: number, k: string, v: string) => setSteps(steps.map((s, j) => (j === i ? { ...s, [k]: v } : s)));
  return (
    <>
      <h1>Recipe routes and versions</h1>
      <p className="muted">How each recipe is made, step by step, and what the labour and machine time costs. Changing a recipe makes a new version; orders already made keep the version they used.</p>
      <Err msg={err || msg || boms.error} />
      <label htmlFor="r-b">Recipe</label>
      <select id="r-b" value={bom} onChange={(e) => void pick(e.target.value)}><option value="">Select…</option>{boms.rows.filter((b) => b.is_active).map((b) => <option key={b.id} value={b.id}>{b.code} {b.name} (version {b.version ?? 1})</option>)}</select>
      {bom && (
        <section className="card" style={{ marginTop: 12 }} aria-label="Route">
          <table>
            <thead><tr><th>Step</th><th>Work centre</th><th>Setup minutes</th><th>Minutes per unit</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{steps.map((s, i) => (
              <tr key={i}><td><input aria-label={`Step ${i + 1} name`} value={s.name} disabled={!manage} onChange={(e) => set(i, "name", e.target.value)} /></td>
                <td><select aria-label={`Step ${i + 1} work centre`} value={s.work_centre} disabled={!manage} onChange={(e) => set(i, "work_centre", e.target.value)}><option value="">Select…</option>{wcs.rows.filter((c) => c.is_active).map((c) => <option key={c.id} value={c.id}>{c.code} {c.name}</option>)}</select></td>
                <td><input aria-label={`Step ${i + 1} setup minutes`} inputMode="decimal" size={6} value={s.setup_minutes} disabled={!manage} onChange={(e) => set(i, "setup_minutes", e.target.value)} /></td>
                <td><input aria-label={`Step ${i + 1} minutes per unit`} inputMode="decimal" size={6} value={s.run_minutes_per_unit} disabled={!manage} onChange={(e) => set(i, "run_minutes_per_unit", e.target.value)} /></td>
                <td>{manage && <button aria-label={`Remove step ${i + 1}`} onClick={() => setSteps(steps.filter((_, j) => j !== i))}>Remove</button>}</td></tr>))}
              <Empty show={steps.length === 0} cols={5} text="No steps yet." /></tbody>
          </table>
          {manage && <p style={{ display: "flex", gap: 8 }}><button onClick={() => setSteps([...steps, { name: "", work_centre: "", setup_minutes: "0", run_minutes_per_unit: "0" }])}>Add step</button><button onClick={() => void save()}>Save route</button>
            <button onClick={() => void act(`/manufacturing/boms/${bom}/revise/`, "POST", {}).then((ok) => ok && setBom(""))}>Make a new version</button>{saved && <span className="muted">{saved}</span>}</p>}
          <p><label htmlFor="r-q">Cost of making</label> <input id="r-q" inputMode="decimal" size={6} value={qty} onChange={(e) => setQty(e.target.value)} /> units <button onClick={() => void price()}>Work out cost</button></p>
          {cost && <p>Labour and machine cost: <strong>{money(cost.conversion_cost)}</strong> over {Number(cost.total_hours)} hours{cost.steps.length > 0 && <> ({cost.steps.map((s) => `${s.name} ${money(s.cost)}`).join(", ")})</>}</p>}
        </section>)}
    </>
  );
}

interface MLine { variant: number; sku: string; required: string; available: string; incoming: string; shortage: string }
interface Run { id: number; reference: string; requisition: number | null; created_at: string; lines: MLine[] }

export function MrpPage() {
  const { can, companyId } = useAuth();
  const runs = useList<Run>(`/planning/mrp/${co(companyId)}`); const branches = useBranches();
  const { act, msg } = useAct(runs.reload); const [branch, setBranch] = useState("");
  return (
    <>
      <h1>Material planning</h1>
      <p className="muted">Looks at what open production orders still need, against stock you can use and what is already on order. Any shortage becomes a purchase request for a buyer to review; no order is placed.</p>
      <Err msg={runs.error || msg} />
      {can("planning.mrp.run") && <form onSubmit={(e) => { e.preventDefault(); void act("/planning/mrp/", "POST", { company: companyId, branch: Number(branch), client_key: crypto.randomUUID() }); }} aria-label="Run planning" style={{ marginBottom: 16 }}>
        <label htmlFor="m-b">Branch *</label> <select id="m-b" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select> <button>Run planning</button></form>}
      {runs.rows.map((r) => (
        <section key={r.id} className="card" style={{ marginBottom: 12 }} aria-label={`Planning run ${r.reference}`}>
          <h2>{r.reference}</h2>
          <p className="muted">{r.requisition ? `Purchase request #${r.requisition} was created for the shortages.` : "Nothing is short. No purchase request was needed."}</p>
          <table><thead><tr><th>Item</th><th>Needed</th><th>In stock</th><th>On order</th><th>Short by</th></tr></thead>
            <tbody>{r.lines.map((l) => <tr key={l.variant}><td>{l.sku}</td><td>{Number(l.required)}</td><td>{Number(l.available)}</td><td>{Number(l.incoming)}</td><td>{Number(l.shortage) > 0 ? <strong>{Number(l.shortage)}</strong> : 0}</td></tr>)}<Empty show={r.lines.length === 0} cols={5} text="No open production orders need materials." /></tbody></table>
        </section>))}
      {!runs.loading && runs.rows.length === 0 && <p className="muted">No planning runs yet.</p>}
    </>
  );
}
