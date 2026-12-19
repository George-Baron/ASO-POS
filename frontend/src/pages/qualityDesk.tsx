import { useState, type FormEvent } from "react";
import { useAuth } from "../lib/auth";
import { label } from "../lib/format";
import { useList } from "../components/useList";
import { co, Empty, Err, useAct, useBranches, useVariants, VariantOpts } from "./deskKit";

interface Check { name: string; kind: string; min?: string; max?: string }
interface Plan { id: number; code: string; name: string; criteria: Check[]; is_active: boolean }
interface Ins { id: number; reference: string; plan: number; variant: number; quantity: string; status: string; hold_ref: string; source_id: string }
interface Action { id: number; description: string; owner_name: string; status: string; done_by: number | null }
interface Ncr { id: number; reference: string; description: string; severity: string; status: string; disposition: string; hold_ref: string; actions: Action[] }

export function InspectionPlansPage() {
  const { can, companyId } = useAuth();
  const plans = useList<Plan>(`/quality/plans/${co(companyId)}`);
  const { act, msg } = useAct(plans.reload);
  const [f, setF] = useState({ code: "", name: "", checks: "" });
  async function add(e: FormEvent) {
    e.preventDefault();
    // one check per line: "Name" for pass/fail, or "Name | min | max" for a measure
    const criteria = f.checks.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
      const [name, min, max] = l.split("|").map((x) => x.trim());
      return min || max ? { name, kind: "measure", min: min || null, max: max || null } : { name, kind: "pass_fail" };
    });
    if (await act("/quality/plans/", "POST", { company: companyId, code: f.code, name: f.name, criteria })) setF({ code: "", name: "", checks: "" });
  }
  return (
    <>
      <h1>Inspection plans</h1>
      <p className="muted">What to check on incoming or finished goods. For a measured check, type the lowest and highest allowed value yourself; none is built in.</p>
      <Err msg={plans.error || msg} />
      {can("quality.plan.manage") && (
        <form className="card" onSubmit={add} aria-label="New inspection plan" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="p-c">Code *</label><input id="p-c" required maxLength={30} value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></div>
            <div><label htmlFor="p-n">Name *</label><input id="p-n" required maxLength={200} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
          </div>
          <label htmlFor="p-k">Checks, one per line *</label>
          <textarea id="p-k" required rows={4} placeholder={"Packaging intact\nMoisture % | | 12"} value={f.checks} onChange={(e) => setF({ ...f, checks: e.target.value })} />
          <p className="muted">A plain line is a pass or fail check. For a measure write: name | lowest | highest.</p>
          <p><button>Save plan</button></p>
        </form>)}
      <table>
        <thead><tr><th>Code</th><th>Name</th><th>Checks</th></tr></thead>
        <tbody>{plans.rows.map((p) => <tr key={p.id}><td>{p.code}</td><td>{p.name}</td><td>{p.criteria.map((c) => c.kind === "measure" ? `${c.name} (${c.min ?? "…"} to ${c.max ?? "…"})` : c.name).join(", ")}</td></tr>)}
          <Empty show={!plans.loading && plans.rows.length === 0} cols={3} text="No plans yet." /></tbody>
      </table>
    </>
  );
}

export function InspectionsPage() {
  const { can, companyId } = useAuth();
  const plans = useList<Plan>(`/quality/plans/${co(companyId)}`);
  const ins = useList<Ins>(`/quality/inspections/${co(companyId)}`);
  const v = useVariants(); const branches = useBranches();
  const { act, msg } = useAct(ins.reload);
  const [f, setF] = useState({ plan: "", variant: "", quantity: "", branch: "", source_id: "" });
  const [answers, setAnswers] = useState<Record<number, Record<string, string>>>({});
  const record = can("quality.inspection.record");
  async function open(e: FormEvent) {
    e.preventDefault();
    if (await act("/quality/inspections/", "POST", { company: companyId, plan: Number(f.plan), variant: Number(f.variant), quantity: f.quantity, branch: Number(f.branch), source_type: f.source_id ? "manual" : "", source_id: f.source_id })) setF({ ...f, quantity: "", source_id: "" });
  }
  return (
    <>
      <h1>Inspections</h1>
      <p className="muted">A failed inspection puts that stock on hold at once, so it cannot be sold or issued until the non-conformance is closed.</p>
      <Err msg={ins.error || msg} />
      {record && (
        <form className="card" onSubmit={open} aria-label="Open inspection" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="i-p">Plan *</label><select id="i-p" required value={f.plan} onChange={(e) => setF({ ...f, plan: e.target.value })}><option value="">Select…</option>{plans.rows.filter((p) => p.is_active).map((p) => <option key={p.id} value={p.id}>{p.code} {p.name}</option>)}</select></div>
            <div><label htmlFor="i-v">Product *</label><select id="i-v" required value={f.variant} onChange={(e) => setF({ ...f, variant: e.target.value })}><option value="">Select…</option><VariantOpts rows={v.rows} /></select></div>
            <div><label htmlFor="i-q">Quantity *</label><input id="i-q" required inputMode="decimal" value={f.quantity} onChange={(e) => setF({ ...f, quantity: e.target.value })} /></div>
            <div><label htmlFor="i-b">Branch *</label><select id="i-b" required value={f.branch} onChange={(e) => setF({ ...f, branch: e.target.value })}><option value="">Select…</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
            <div><label htmlFor="i-s">Source document</label><input id="i-s" maxLength={40} value={f.source_id} onChange={(e) => setF({ ...f, source_id: e.target.value })} /></div>
          </div>
          <p><button>Open inspection</button></p>
        </form>)}
      <table>
        <thead><tr><th>Reference</th><th>Product</th><th>Qty</th><th>Status</th><th>Result</th></tr></thead>
        <tbody>
          {ins.rows.map((i) => {
            const plan = plans.rows.find((p) => p.id === i.plan); const a = answers[i.id] ?? {};
            return (
              <tr key={i.id}><td>{i.reference}</td><td>{v.name(i.variant)}</td><td>{i.quantity}</td>
                <td><span className={`badge ${i.status === "passed" ? "approved" : i.status === "failed" ? "cancelled" : "pending"}`}>{label(i.status)}</span>{i.hold_ref && <> <span className="muted">on hold {i.hold_ref}</span></>}</td>
                <td>{i.status === "open" && record && plan && (
                  <form onSubmit={(e) => { e.preventDefault(); void act(`/quality/inspections/${i.id}/result/`, "POST", { results: a }); }} aria-label={`Result for ${i.reference}`}>
                    {plan.criteria.map((c) => (
                      <span key={c.name} style={{ marginRight: 8 }}>
                        <label htmlFor={`r-${i.id}-${c.name}`}>{c.name}</label>{" "}
                        {c.kind === "measure"
                          ? <input id={`r-${i.id}-${c.name}`} required inputMode="decimal" size={6} value={a[c.name] ?? ""} onChange={(e) => setAnswers({ ...answers, [i.id]: { ...a, [c.name]: e.target.value } })} />
                          : <select id={`r-${i.id}-${c.name}`} required value={a[c.name] ?? ""} onChange={(e) => setAnswers({ ...answers, [i.id]: { ...a, [c.name]: e.target.value } })}><option value="">…</option><option value="pass">Pass</option><option value="fail">Fail</option></select>}
                      </span>))}
                    <button>Record result</button>
                  </form>)}</td></tr>);
          })}
          <Empty show={!ins.loading && ins.rows.length === 0} cols={5} text="No inspections yet." />
        </tbody>
      </table>
    </>
  );
}

export function NonConformancesPage() {
  const { can, companyId, me } = useAuth();
  const ncrs = useList<Ncr>(`/quality/ncrs/${co(companyId)}`);
  const { act, msg } = useAct(ncrs.reload);
  const [text, setText] = useState<Record<number, string>>({});
  const [disp, setDisp] = useState<Record<number, string>>({});
  return (
    <>
      <h1>Non-conformances</h1>
      <p className="muted">Each failed inspection opens one. A major or critical one closes only after every corrective action is done and checked by someone else. Accepting failed stock as it is needs a second person.</p>
      <Err msg={ncrs.error || msg} />
      <table>
        <thead><tr><th>Reference</th><th>What went wrong</th><th>Severity</th><th>Status</th><th>Corrective actions</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {ncrs.rows.map((n) => (
            <tr key={n.id}><td>{n.reference}</td><td>{n.description}</td><td>{label(n.severity)}</td>
              <td>{n.status === "closed" ? `Closed: ${label(n.disposition)}` : "Open"}{n.hold_ref && <span className="muted"> · hold {n.hold_ref}</span>}</td>
              <td>
                {n.actions.map((a) => (
                  <div key={a.id}>{a.description} <span className="badge pending">{label(a.status)}</span>
                    {a.status === "open" && can("quality.capa.manage") && <button aria-label={`Mark done: ${a.description}`} onClick={() => void act(`/quality/actions/${a.id}/complete/`, "POST")}>Done</button>}
                    {a.status === "done" && can("quality.capa.verify") && a.done_by !== me?.id && <button aria-label={`Verify: ${a.description}`} onClick={() => void act(`/quality/actions/${a.id}/verify/`, "POST")}>Verify</button>}
                    {a.status === "done" && a.done_by === me?.id && <span className="muted"> Waiting for someone else to verify</span>}
                  </div>))}
                {n.status === "open" && can("quality.capa.manage") && (
                  <form onSubmit={(e) => { e.preventDefault(); void act(`/quality/ncrs/${n.id}/actions/`, "POST", { description: text[n.id] }).then((ok) => ok && setText({ ...text, [n.id]: "" })); }} aria-label={`Add action to ${n.reference}`}>
                    <input aria-label={`New action for ${n.reference}`} required maxLength={500} value={text[n.id] ?? ""} onChange={(e) => setText({ ...text, [n.id]: e.target.value })} /> <button>Add action</button>
                  </form>)}
              </td>
              <td>{n.status === "open" && can("quality.ncr.manage") && (
                <form onSubmit={(e) => { e.preventDefault(); void act(`/quality/ncrs/${n.id}/close/`, "POST", { disposition: disp[n.id] }); }} aria-label={`Close ${n.reference}`}>
                  <select aria-label={`What happens to the stock for ${n.reference}`} required value={disp[n.id] ?? ""} onChange={(e) => setDisp({ ...disp, [n.id]: e.target.value })}>
                    <option value="">Stock goes…</option><option value="use_as_is">Used as it is</option><option value="rework">Reworked</option><option value="scrap">Scrapped</option><option value="return_to_supplier">Returned to supplier</option></select> <button>Close</button>
                </form>)}</td></tr>))}
          <Empty show={!ncrs.loading && ncrs.rows.length === 0} cols={6} text="Nothing open. Failed inspections appear here." />
        </tbody>
      </table>
    </>
  );
}
