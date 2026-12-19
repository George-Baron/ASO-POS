import { Fragment, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";

interface Branch { id: number; company: number; name: string }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
const usable = (a: Acct) => a.is_postable && a.is_active;

// ---- employees --------------------------------------------------------------------------------------------------
interface Emp { id: number; branch: number; code: string; full_name: string; department: string; job_title: string; start_date: string; end_date: string | null; monthly_basic: string; is_active: boolean; component_amounts: Record<string, string> }

function NewEmployee({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/");
  const [f, setF] = useState({ branch: "", code: "", name: "", start: "", basic: "", dept: "", title: "", bank: "", account: "" });
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const set = (p: Partial<typeof f>) => setF((x) => ({ ...x, ...p }));
  const b = branches.rows.find((x) => String(x.id) === f.branch);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg(""); setBusy(true);
    try {
      await api("/payroll/employees/", { method: "POST", json: { company: b!.company, branch: Number(f.branch), code: f.code, full_name: f.name, start_date: f.start, monthly_basic: f.basic,
        department: f.dept, job_title: f.title, bank_name: f.bank, bank_account: f.account } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New employee" style={{ margin: "16px 0" }}>
      <h2>New employee</h2>
      <div className="grid">
        <div><label htmlFor="e-branch">Branch *</label><select id="e-branch" required value={f.branch} onChange={(e) => set({ branch: e.target.value })}><option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="e-code">Code *</label><input id="e-code" required value={f.code} maxLength={30} onChange={(e) => set({ code: e.target.value })} /></div>
        <div><label htmlFor="e-name">Full name *</label><input id="e-name" required value={f.name} maxLength={200} onChange={(e) => set({ name: e.target.value })} /></div>
        <div><label htmlFor="e-start">Start date *</label><input id="e-start" required type="date" value={f.start} onChange={(e) => set({ start: e.target.value })} /></div>
        <div><label htmlFor="e-basic">Monthly basic pay *</label><input id="e-basic" required inputMode="decimal" value={f.basic} onChange={(e) => set({ basic: e.target.value })} /></div>
        <div><label htmlFor="e-dept">Department</label><input id="e-dept" value={f.dept} onChange={(e) => set({ dept: e.target.value })} /></div>
        <div><label htmlFor="e-title">Job title</label><input id="e-title" value={f.title} onChange={(e) => set({ title: e.target.value })} /></div>
        <div><label htmlFor="e-bank">Bank</label><input id="e-bank" value={f.bank} onChange={(e) => set({ bank: e.target.value })} /></div>
        <div><label htmlFor="e-acct">Account number</label><input id="e-acct" value={f.account} onChange={(e) => set({ account: e.target.value })} /></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Save employee</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function EmployeesPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Emp>("/payroll/employees/");
  const [creating, setCreating] = useState(false); const [msg, setMsg] = useState("");
  async function toggle(e: Emp) {
    setMsg("");
    try { await api(`/payroll/employees/${e.id}/`, { method: "PATCH", json: { is_active: !e.is_active } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  async function newBasic(e: Emp) {
    const v = window.prompt(`New monthly basic pay for ${e.full_name}`, trimDecimal(e.monthly_basic));
    if (!v?.trim()) return;
    setMsg("");
    try { await api(`/payroll/employees/${e.id}/`, { method: "PATCH", json: { monthly_basic: v.trim() } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Employees</h1>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {creating && can("payroll.employee.manage") && <NewEmployee onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {can("payroll.employee.manage") && !creating && <p><button onClick={() => setCreating(true)}>New employee</button></p>}
      <table>
        <thead><tr><th>Code</th><th>Name</th><th>Department</th><th>Started</th><th>Monthly basic</th><th /></tr></thead>
        <tbody>
          {rows.map((e) => (
            <tr key={e.id}><td>{e.code}</td><td>{e.full_name}{e.job_title ? ` · ${e.job_title}` : ""}</td><td>{e.department}</td><td>{e.start_date}</td><td>{money(e.monthly_basic)}</td>
              <td>{can("payroll.employee.manage") && <>
                <button className="secondary" aria-label={`Change pay of ${e.code}`} onClick={() => void newBasic(e)}>Change pay</button>{" "}
                <button className="secondary" aria-label={`${e.is_active ? "Deactivate" : "Reactivate"} ${e.code}`} onClick={() => void toggle(e)}>{e.is_active ? "Deactivate" : "Reactivate"}</button></>}
                {!e.is_active && <span className="badge cancelled"> Inactive</span>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No employees yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

// ---- rule sets --------------------------------------------------------------------------------------------------
interface Comp { id: number; code: string; name: string; kind: string; calc: string; rate: string; amount: string }
interface Band { id: number; lower: string; upper: string | null; rate: string }
interface Rules { id: number; name: string; valid_from: string; valid_to: string | null; status: string; source_note: string; reviewed_by_name: string; annual_fixed_relief: string; annual_relief_percent: string; components: Comp[]; bands: Band[] }
interface CDraft { code: string; name: string; kind: string; calc: string; rate: string; amount: string; taxable: boolean; pensionable: boolean; reduces: boolean; expense: string; liability: string }
interface BDraft { lower: string; upper: string; rate: string }
const cblank = (): CDraft => ({ code: "", name: "", kind: "earning", calc: "fixed", rate: "", amount: "", taxable: false, pensionable: false, reduces: false, expense: "", liability: "" });
const CALC_LABELS: [string, string][] = [["fixed", "Fixed amount"], ["percent_of_basic", "% of basic"], ["percent_of_pensionable", "% of pensionable pay"], ["percent_of_gross", "% of gross"]];

function NewRules({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const { companyId } = useAuth();
  const accts = useList<Acct>(`/accounting/accounts/?company=${companyId}`);
  const [h, setH] = useState({ name: "", from: "", to: "", basic: "", fixed: "0", pct: "0", note: "", bt: true, bp: true });
  const [comps, setComps] = useState<CDraft[]>([]); const [bands, setBands] = useState<BDraft[]>([]);
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const setC = (i: number, p: Partial<CDraft>) => setComps((l) => l.map((c, j) => (j === i ? { ...c, ...p } : c)));
  const setB = (i: number, p: Partial<BDraft>) => setBands((l) => l.map((c, j) => (j === i ? { ...c, ...p } : c)));
  const expenses = accts.rows.filter((a) => usable(a) && a.type === "expense"); const liabilities = accts.rows.filter((a) => usable(a) && a.type === "liability");
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg(""); setBusy(true);
    try {
      await api("/payroll/rule-sets/", { method: "POST", json: { company: companyId, name: h.name, valid_from: h.from, valid_to: h.to || null, basic_account: Number(h.basic), basic_taxable: h.bt, basic_pensionable: h.bp,
        annual_fixed_relief: h.fixed || "0", annual_relief_percent: h.pct || "0", source_note: h.note,
        components: comps.map((c) => ({ code: c.code, name: c.name, kind: c.kind, calc: c.calc, rate: c.rate || "0", amount: c.amount || "0", taxable: c.taxable, pensionable: c.pensionable, reduces_taxable: c.reduces,
          expense_account: c.expense ? Number(c.expense) : null, liability_account: c.liability ? Number(c.liability) : null })),
        bands: bands.map((b) => ({ lower: b.lower, upper: b.upper || null, rate: b.rate })) } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New rule set" style={{ margin: "16px 0" }}>
      <h2>New payroll rule set</h2>
      <p className="muted">Enter the rates and bands your accountant gives you. Nothing is built in. Someone other than you must review the set before a pay run can be approved with it.</p>
      <div className="grid">
        <div><label htmlFor="r-name">Name *</label><input id="r-name" required value={h.name} onChange={(e) => setH({ ...h, name: e.target.value })} /></div>
        <div><label htmlFor="r-from">Valid from *</label><input id="r-from" required type="date" value={h.from} onChange={(e) => setH({ ...h, from: e.target.value })} /></div>
        <div><label htmlFor="r-to">Valid to</label><input id="r-to" type="date" value={h.to} onChange={(e) => setH({ ...h, to: e.target.value })} /></div>
        <div><label htmlFor="r-basic">Basic pay expense account *</label><select id="r-basic" required value={h.basic} onChange={(e) => setH({ ...h, basic: e.target.value })}><option value="">Select…</option>{expenses.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="r-fixed">Yearly fixed relief</label><input id="r-fixed" inputMode="decimal" value={h.fixed} onChange={(e) => setH({ ...h, fixed: e.target.value })} /></div>
        <div><label htmlFor="r-pct">Yearly relief, % of gross</label><input id="r-pct" inputMode="decimal" value={h.pct} onChange={(e) => setH({ ...h, pct: e.target.value })} /></div>
        <div><label htmlFor="r-note">Source of these rules *</label><input id="r-note" value={h.note} maxLength={500} onChange={(e) => setH({ ...h, note: e.target.value })} /></div>
        <div><label><input type="checkbox" checked={h.bt} onChange={(e) => setH({ ...h, bt: e.target.checked })} /> Basic pay is taxable</label><br /><label><input type="checkbox" checked={h.bp} onChange={(e) => setH({ ...h, bp: e.target.checked })} /> Basic pay is pensionable</label></div>
      </div>
      <h3>Components</h3>
      {comps.map((c, i) => (
        <div key={i} className="grid" style={{ borderTop: "1px solid #ddd", paddingTop: 8 }}>
          <div><label htmlFor={`c-code-${i}`}>Code</label><input id={`c-code-${i}`} value={c.code} onChange={(e) => setC(i, { code: e.target.value })} /></div>
          <div><label htmlFor={`c-name-${i}`}>Name</label><input id={`c-name-${i}`} value={c.name} onChange={(e) => setC(i, { name: e.target.value })} /></div>
          <div><label htmlFor={`c-kind-${i}`}>Kind</label><select id={`c-kind-${i}`} value={c.kind} onChange={(e) => setC(i, { kind: e.target.value })}><option value="earning">Earning</option><option value="deduction">Deduction from employee</option><option value="employer">Employer cost</option></select></div>
          <div><label htmlFor={`c-calc-${i}`}>Worked out as</label><select id={`c-calc-${i}`} value={c.calc} onChange={(e) => setC(i, { calc: e.target.value })}>{CALC_LABELS.filter(([v]) => c.kind !== "earning" || v === "fixed" || v === "percent_of_basic").map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
          <div><label htmlFor={`c-rate-${i}`}>Percent</label><input id={`c-rate-${i}`} inputMode="decimal" value={c.rate} onChange={(e) => setC(i, { rate: e.target.value })} /></div>
          <div><label htmlFor={`c-amt-${i}`}>Default monthly amount</label><input id={`c-amt-${i}`} inputMode="decimal" value={c.amount} onChange={(e) => setC(i, { amount: e.target.value })} /></div>
          {c.kind === "earning" && <div><label><input type="checkbox" checked={c.taxable} onChange={(e) => setC(i, { taxable: e.target.checked })} /> Taxable</label><br /><label><input type="checkbox" checked={c.pensionable} onChange={(e) => setC(i, { pensionable: e.target.checked })} /> Pensionable</label></div>}
          {c.kind === "deduction" && <div><label><input type="checkbox" checked={c.reduces} onChange={(e) => setC(i, { reduces: e.target.checked })} /> Reduces taxable pay</label></div>}
          {c.kind !== "deduction" && <div><label htmlFor={`c-exp-${i}`}>Expense account</label><select id={`c-exp-${i}`} value={c.expense} onChange={(e) => setC(i, { expense: e.target.value })}><option value="">Select…</option>{expenses.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>}
          {c.kind !== "earning" && <div><label htmlFor={`c-liab-${i}`}>Owed to (liability account)</label><select id={`c-liab-${i}`} value={c.liability} onChange={(e) => setC(i, { liability: e.target.value })}><option value="">Select…</option>{liabilities.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>}
          <div><button type="button" className="secondary" onClick={() => setComps((l) => l.filter((_, j) => j !== i))}>Remove</button></div>
        </div>))}
      <p><button type="button" className="secondary" onClick={() => setComps((l) => [...l, cblank()])}>Add component</button></p>
      <h3>Yearly income tax bands</h3>
      {bands.map((b, i) => (
        <div key={i} style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
          <div><label htmlFor={`b-lo-${i}`}>From</label><input id={`b-lo-${i}`} inputMode="decimal" value={b.lower} onChange={(e) => setB(i, { lower: e.target.value })} /></div>
          <div><label htmlFor={`b-up-${i}`}>Up to (blank: no limit)</label><input id={`b-up-${i}`} inputMode="decimal" value={b.upper} onChange={(e) => setB(i, { upper: e.target.value })} /></div>
          <div><label htmlFor={`b-rt-${i}`}>Rate %</label><input id={`b-rt-${i}`} inputMode="decimal" value={b.rate} onChange={(e) => setB(i, { rate: e.target.value })} /></div>
          <button type="button" className="secondary" onClick={() => setBands((l) => l.filter((_, j) => j !== i))}>Remove</button>
        </div>))}
      <p><button type="button" className="secondary" onClick={() => setBands((l) => [...l, { lower: l.length ? l[l.length - 1].upper : "0", upper: "", rate: "" }])}>Add band</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Save draft rule set</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function PayrollRulesPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Rules>("/payroll/rule-sets/");
  const [creating, setCreating] = useState(false); const [msg, setMsg] = useState("");
  async function review(r: Rules) {
    setMsg("");
    try { await api(`/payroll/rule-sets/${r.id}/review/`, { method: "POST", json: {} }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  async function copy(r: Rules) {
    const name = window.prompt("Name of the copy", `${r.name} (new)`); if (!name?.trim()) return;
    const from = window.prompt("Valid from (YYYY-MM-DD)"); if (!from?.trim()) return;
    setMsg("");
    try { await api(`/payroll/rule-sets/${r.id}/copy/`, { method: "POST", json: { name: name.trim(), valid_from: from.trim() } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Payroll rules</h1>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {creating && can("payroll.rules.manage") && <NewRules onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {can("payroll.rules.manage") && !creating && <p><button onClick={() => setCreating(true)}>New rule set</button></p>}
      <table>
        <thead><tr><th>Name</th><th>Valid</th><th>Status</th><th>Components</th><th>Tax bands</th><th /></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}><td>{r.name}<div className="muted">{r.source_note}</div></td><td>{r.valid_from} → {r.valid_to ?? "open"}</td>
              <td><span className={`badge ${r.status === "reviewed" ? "approved" : "draft"}`}>{r.status === "reviewed" ? "Reviewed" : "Draft"}</span>{r.reviewed_by_name && <div className="muted">by {r.reviewed_by_name}</div>}</td>
              <td>{r.components.map((c) => `${c.name} (${c.calc === "fixed" ? money(c.amount) : `${trimDecimal(c.rate)}%`})`).join(", ") || "—"}</td>
              <td>{r.bands.map((b) => `${money(b.lower)}–${b.upper ? money(b.upper) : "…"} @ ${trimDecimal(b.rate)}%`).join("; ") || "—"}</td>
              <td>{r.status === "draft" && can("payroll.rules.review") && <button className="secondary" aria-label={`Review ${r.name}`} onClick={() => void review(r)}>Mark reviewed</button>}{" "}
                {can("payroll.rules.manage") && <button className="secondary" aria-label={`Copy ${r.name}`} onClick={() => void copy(r)}>Copy</button>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No rule sets yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

// ---- pay runs ---------------------------------------------------------------------------------------------------
interface Line { kind: string; code: string; name: string; amount: string }
interface Slip { id: number; employee_code: string; employee_name: string; basic: string; gross: string; deductions: string; tax: string; net: string; employer_cost: string; lines: Line[] }
interface Run { id: number; reference: string; period_start: string; period_end: string; rule_set_name: string; rule_set_status: string; status: string; total_gross: string; total_deductions: string; total_tax: string; total_net: string; total_employer: string; reason: string; payslips: Slip[] }

function NewRun({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const branches = useList<Branch>("/branches/");
  const sets = useList<Rules>("/payroll/rule-sets/");
  const [branch, setBranch] = useState(""); const [rs, setRs] = useState(""); const [from, setFrom] = useState(""); const [to, setTo] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false); const [key] = useState(() => crypto.randomUUID());
  const b = branches.rows.find((x) => String(x.id) === branch);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg(""); setBusy(true);
    try { await api("/payroll/runs/", { method: "POST", json: { company: b!.company, branch: Number(branch), rule_set: Number(rs), period_start: from, period_end: to, client_key: key } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New pay run" style={{ margin: "16px 0" }}>
      <h2>New pay run</h2>
      <div className="grid">
        <div><label htmlFor="p-branch">Branch *</label><select id="p-branch" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="p-rs">Rules *</label><select id="p-rs" required value={rs} onChange={(e) => setRs(e.target.value)}><option value="">Select…</option>{sets.rows.map((x) => <option key={x.id} value={x.id}>{x.name}{x.status === "reviewed" ? "" : " (not reviewed)"}</option>)}</select></div>
        <div><label htmlFor="p-from">Period start *</label><input id="p-from" required type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></div>
        <div><label htmlFor="p-to">Period end *</label><input id="p-to" required type="date" value={to} onChange={(e) => setTo(e.target.value)} /></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Create pay run</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function RunDetail({ r, reload }: { r: Run; reload: () => Promise<void> }) {
  const { can, companyId } = useAuth();
  const accts = useList<Acct>(`/accounting/accounts/?company=${companyId}`);
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false); const [from, setFrom] = useState("");
  async function act(path: string, json: unknown = {}) {
    setMsg(""); setBusy(true);
    try { await api(`/payroll/runs/${r.id}/${path}/`, { method: "POST", json }); await reload(); } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  async function withReason(path: string, q: string) { const reason = window.prompt(q); if (reason?.trim()) await act(path, { reason: reason.trim() }); }
  return (
    <div className="card" style={{ margin: "8px 0" }}>
      {msg && <p role="alert" className="error">{msg}</p>}
      {r.rule_set_status !== "reviewed" && <p className="muted">These rules have not been reviewed yet, so this run cannot be approved.</p>}
      <table>
        <thead><tr><th>Employee</th><th>Gross</th><th>Deductions</th><th>Tax</th><th>Net pay</th><th>Employer cost</th></tr></thead>
        <tbody>
          {r.payslips.map((s) => (
            <Fragment key={s.id}><tr><td>{s.employee_code} {s.employee_name} <Link to={`/pay-runs/${r.id}/payslips/${s.id}/print`} aria-label={`Print payslip for ${s.employee_name}`}>Payslip</Link></td><td>{money(s.gross)}</td><td>{money(s.deductions)}</td><td>{money(s.tax)}</td><td>{money(s.net)}</td><td>{money(s.employer_cost)}</td></tr>
              <tr><td colSpan={6} className="muted">{s.lines.map((l) => `${l.name} ${money(l.amount)}`).join(" · ")}</td></tr></Fragment>))}
          <tr><th>Total</th><th>{money(r.total_gross)}</th><th>{money(r.total_deductions)}</th><th>{money(r.total_tax)}</th><th>{money(r.total_net)}</th><th>{money(r.total_employer)}</th></tr>
        </tbody>
      </table>
      {r.reason && <p className="muted">Reason: {r.reason}</p>}
      <p style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
        {["draft", "calculated"].includes(r.status) && can("payroll.run.prepare") && <button disabled={busy} onClick={() => void act("calculate")}>{r.status === "draft" ? "Calculate" : "Calculate again"}</button>}
        {r.status === "calculated" && can("payroll.run.approve") && <button disabled={busy} onClick={() => void act("approve")}>Approve</button>}
        {r.status === "approved" && can("payroll.run.post") && <button disabled={busy} onClick={() => void act("post")}>Post to ledger</button>}
        {r.status === "posted" && can("payroll.run.pay") && <>
          <span><label htmlFor={`pay-${r.id}`}>Paid from</label> <select id={`pay-${r.id}`} value={from} onChange={(e) => setFrom(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => usable(a) && a.type === "asset").map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></span>
          <button disabled={busy || !from} onClick={() => void act("pay", { from_account: Number(from) })}>Record payment</button></>}
        {["posted", "paid"].includes(r.status) && can("payroll.run.reverse") && <button className="secondary" disabled={busy} onClick={() => void withReason("reverse", `Why is ${r.reference} being reversed?`)}>Reverse</button>}
        {["draft", "calculated", "approved"].includes(r.status) && can("payroll.run.prepare") && <button className="secondary" disabled={busy} onClick={() => void withReason("cancel", `Why is ${r.reference} being cancelled?`)}>Cancel run</button>}
      </p>
    </div>
  );
}

function AccountsSetup({ onClose }: { onClose: () => void }) {
  const { companyId } = useAuth();
  const accts = useList<Acct>(`/accounting/accounts/?company=${companyId}`);
  const [net, setNet] = useState(""); const [tax, setTax] = useState(""); const [msg, setMsg] = useState("");
  useEffect(() => { api<{ net_pay_payable: number | null; tax_payable: number | null }>(`/payroll/accounts/?company=${companyId}`).then((a) => { setNet(a.net_pay_payable ? String(a.net_pay_payable) : ""); setTax(a.tax_payable ? String(a.tax_payable) : ""); }).catch(() => {}); }, [companyId]);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/payroll/accounts/", { method: "PUT", json: { company: companyId, net_pay_payable: Number(net), tax_payable: Number(tax) } }); setMsg("Saved."); } catch (x) { setMsg(errorText(x)); }
  }
  const liab = accts.rows.filter((a) => usable(a) && a.type === "liability");
  return (
    <form className="card" onSubmit={save} aria-label="Payroll accounts" style={{ margin: "16px 0" }}>
      <h2>Payroll accounts</h2>
      <div className="grid">
        <div><label htmlFor="pa-net">Net pay payable (owed to staff) *</label><select id="pa-net" required value={net} onChange={(e) => setNet(e.target.value)}><option value="">Select…</option>{liab.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="pa-tax">Income tax payable *</label><select id="pa-tax" required value={tax} onChange={(e) => setTax(e.target.value)}><option value="">Select…</option>{liab.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
      </div>
      {msg && <p role="alert" className={msg === "Saved." ? "" : "error"}>{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit">Save accounts</button><button type="button" className="secondary" onClick={onClose}>Close</button></p>
    </form>
  );
}

export function PayRunsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Run>("/payroll/runs/");
  const [creating, setCreating] = useState(false); const [setup, setSetup] = useState(false); const [openId, setOpenId] = useState<number | null>(null);
  return (
    <>
      <h1>Pay runs</h1>
      {error && <p className="error">{error}</p>}
      {creating && can("payroll.run.prepare") && <NewRun onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {setup && can("payroll.setup.manage") && <AccountsSetup onClose={() => setSetup(false)} />}
      <p style={{ display: "flex", gap: 8 }}>
        {can("payroll.run.prepare") && !creating && <button onClick={() => setCreating(true)}>New pay run</button>}
        {can("payroll.setup.manage") && !setup && <button className="secondary" onClick={() => setSetup(true)}>Accounts</button>}
      </p>
      <table>
        <thead><tr><th>Reference</th><th>Period</th><th>Rules</th><th>Status</th><th>Net pay</th><th /></tr></thead>
        <tbody>
          {rows.map((r) => (
            <Fragment key={r.id}>
              <tr><td>{r.reference}</td><td>{r.period_start} → {r.period_end}</td><td>{r.rule_set_name}</td><td><span className={`badge ${r.status}`}>{label(r.status)}</span></td><td>{money(r.total_net)}</td>
                <td><button className="secondary" aria-label={`${openId === r.id ? "Hide" : "Open"} ${r.reference}`} onClick={() => setOpenId(openId === r.id ? null : r.id)}>{openId === r.id ? "Hide" : "Open"}</button></td></tr>
              {openId === r.id && <tr><td colSpan={6}><RunDetail r={r} reload={reload} /></td></tr>}
            </Fragment>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No pay runs yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
