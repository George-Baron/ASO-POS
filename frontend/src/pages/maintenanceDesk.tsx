import { useState, type FormEvent } from "react";
import { useAuth } from "../lib/auth";
import { label, money } from "../lib/format";
import { useList } from "../components/useList";
import { co, Empty, Err, today, useAct } from "./deskKit";

interface Asset { id: number; code: string; name: string; status: string }
interface Wo { id: number; reference: string; asset_code: string; asset_name: string; kind: string; description: string; status: string; due_date: string | null; labour_cost: string; parts_cost: string }
interface Sch { id: number; asset_code: string; name: string; interval_days: number; next_due: string }

export function WorkOrdersPage() {
  const { can, companyId } = useAuth();
  const wos = useList<Wo>(`/maintenance/work-orders/${co(companyId)}`);
  const assets = useList<Asset>(`/accounting/assets/${co(companyId)}`);
  const { act, msg } = useAct(wos.reload);
  const [f, setF] = useState({ asset: "", description: "" }); const [cost, setCost] = useState<Record<number, { labour: string; parts: string }>>({});
  const manage = can("maintenance.workorder.manage");
  async function add(e: FormEvent) { e.preventDefault(); if (await act("/maintenance/work-orders/", "POST", { company: companyId, asset: Number(f.asset), description: f.description })) setF({ asset: "", description: "" }); }
  return (
    <>
      <h1>Maintenance work orders</h1>
      <p className="muted">Jobs on the same asset register Finance uses. Record the labour and parts cost when a job is done; book it as an expense in Finance.</p>
      <Err msg={wos.error || msg} />
      {manage && <form className="card" onSubmit={add} aria-label="New work order" style={{ marginBottom: 16 }}>
        <div className="grid">
          <div><label htmlFor="w-a">Asset *</label><select id="w-a" required value={f.asset} onChange={(e) => setF({ ...f, asset: e.target.value })}><option value="">Select…</option>{assets.rows.filter((a) => a.status !== "retired").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
          <div><label htmlFor="w-d">What needs doing *</label><input id="w-d" required maxLength={1000} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></div>
        </div><p><button>Create work order</button></p></form>}
      <table>
        <thead><tr><th>Reference</th><th>Asset</th><th>Job</th><th>Status</th><th>Cost</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{wos.rows.map((w) => { const c = cost[w.id] ?? { labour: "", parts: "" }; return (
          <tr key={w.id}><td>{w.reference}</td><td>{w.asset_code} {w.asset_name}</td><td>{w.description} <span className="muted">({label(w.kind)}{w.due_date ? `, due ${w.due_date}` : ""})</span></td><td>{label(w.status)}</td>
            <td>{money(String(Number(w.labour_cost) + Number(w.parts_cost)))}</td>
            <td>{manage && w.status === "open" && <button aria-label={`Start ${w.reference}`} onClick={() => void act(`/maintenance/work-orders/${w.id}/start/`, "POST")}>Start</button>}
              {manage && ["open", "in_progress"].includes(w.status) && <form onSubmit={(e) => { e.preventDefault(); void act(`/maintenance/work-orders/${w.id}/complete/`, "POST", { labour_cost: c.labour || "0", parts_cost: c.parts || "0" }); }} aria-label={`Finish ${w.reference}`}>
                <input aria-label={`Labour cost for ${w.reference}`} inputMode="decimal" placeholder="Labour" size={8} value={c.labour} onChange={(e) => setCost({ ...cost, [w.id]: { ...c, labour: e.target.value } })} /> <input aria-label={`Parts cost for ${w.reference}`} inputMode="decimal" placeholder="Parts" size={8} value={c.parts} onChange={(e) => setCost({ ...cost, [w.id]: { ...c, parts: e.target.value } })} /> <button>Finish</button></form>}</td></tr>); })}
          <Empty show={!wos.loading && wos.rows.length === 0} cols={6} text="No work orders yet." /></tbody>
      </table>
    </>
  );
}

export function MaintenanceSchedulesPage() {
  const { can, companyId } = useAuth();
  const sch = useList<Sch>(`/maintenance/schedules/${co(companyId)}`);
  const assets = useList<Asset>(`/accounting/assets/${co(companyId)}`);
  const { act, msg } = useAct(sch.reload); const [made, setMade] = useState<number | null>(null);
  const [f, setF] = useState({ asset: "", name: "", interval_days: "", first_due: today() });
  const manage = can("maintenance.schedule.manage");
  async function add(e: FormEvent) { e.preventDefault(); if (await act("/maintenance/schedules/", "POST", { company: companyId, asset: Number(f.asset), name: f.name, interval_days: Number(f.interval_days), first_due: f.first_due })) setF({ ...f, name: "", interval_days: "" }); }
  return (
    <>
      <h1>Preventive schedules</h1>
      <p className="muted">A schedule makes one work order each time it falls due. After a job is finished, the next due date moves on by the interval.</p>
      <Err msg={sch.error || msg} />
      {manage && <>
        <form className="card" onSubmit={add} aria-label="New schedule" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="s-a">Asset *</label><select id="s-a" required value={f.asset} onChange={(e) => setF({ ...f, asset: e.target.value })}><option value="">Select…</option>{assets.rows.filter((a) => a.status !== "retired").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
            <div><label htmlFor="s-n">Job *</label><input id="s-n" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="s-i">Every how many days *</label><input id="s-i" required type="number" min={1} value={f.interval_days} onChange={(e) => setF({ ...f, interval_days: e.target.value })} /></div>
            <div><label htmlFor="s-d">First due *</label><input id="s-d" type="date" required value={f.first_due} onChange={(e) => setF({ ...f, first_due: e.target.value })} /></div>
          </div><p><button>Save schedule</button></p></form>
        <p><button onClick={() => void act("/maintenance/schedules/generate-due/", "POST", { company: companyId }).then(async () => { await sch.reload(); setMade(-1); })}>Create work orders that are due</button>{made !== null && <span className="muted"> Done. See Work orders.</span>}</p></>}
      <table>
        <thead><tr><th>Asset</th><th>Job</th><th>Every</th><th>Next due</th></tr></thead>
        <tbody>{sch.rows.map((s) => <tr key={s.id}><td>{s.asset_code}</td><td>{s.name}</td><td>{s.interval_days} days</td><td>{s.next_due}</td></tr>)}<Empty show={!sch.loading && sch.rows.length === 0} cols={4} text="No schedules yet." /></tbody>
      </table>
    </>
  );
}
