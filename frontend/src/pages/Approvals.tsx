import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import type { Page } from "../lib/api";
import { useAuth } from "../lib/auth";

type View = "pending" | "mine" | "delegated" | "overdue";
const VIEWS: { id: View; label: string }[] = [
  { id: "pending", label: "Pending" }, { id: "mine", label: "Mine to decide" }, { id: "delegated", label: "Delegated to me" }, { id: "overdue", label: "Overdue" },
];

interface Row {
  id: number; reference: string; doc_type: string; doc_id: string; summary: string; amount: string; currency: string; requested_by: string;
  branch: string | null; step: number | null; step_name: string; waiting_hours: number; overdue: boolean; escalated: boolean;
  can_decide: boolean; on_behalf_of: string | null; effect: string; no_approver: boolean;
}
interface Hist { id: number; from: string; to: string; by: string | null; reason: string; at: string }
interface Deleg { id: number; delegator: string; delegate: string; starts_at: string; ends_at: string; reason: string; revoked: boolean; active: boolean }
interface Person { id: number; email: string; full_name: string }

const money = (a: string, c: string) => Number(a).toLocaleString("en-NG", { style: "currency", currency: c });

export default function Approvals() {
  const { can, companyId } = useAuth();
  const [view, setView] = useState<View>("pending");
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [history, setHistory] = useState<{ ref: string; rows: Hist[] } | null>(null);

  const load = useCallback(async () => {
    if (!companyId) return;
    setError("");
    try { setRows((await api<{ results: Row[] }>(`/approvals-centre/?company=${companyId}&view=${view}`)).results); }
    catch (e) { setRows([]); setError(e instanceof Error ? e.message : "Failed"); }
  }, [companyId, view]);
  useEffect(() => { void load(); }, [load]);

  async function act(id: number, verb: "approve" | "reject") {
    setMsg(""); setError("");
    try { await api(`/approvals/${id}/${verb}/`, { method: "POST", json: {} }); setMsg(verb === "approve" ? "Approved." : "Rejected."); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "Failed"); }
  }
  async function showHistory(r: Row) {
    try {
      const h = await api<{ results: Hist[] }>(`/workflow/history/?doc_type=${encodeURIComponent(r.doc_type)}&doc_id=${encodeURIComponent(r.doc_id)}`);
      setHistory({ ref: r.reference, rows: h.results });
    } catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); }
  }

  return (
    <>
      <h1>Approvals</h1>
      <div role="tablist" aria-label="Approval views" className="tabs">
        {VIEWS.map((v) => (
          <button key={v.id} role="tab" aria-selected={view === v.id} className={view === v.id ? "" : "secondary"} onClick={() => setView(v.id)}>{v.label}</button>
        ))}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {msg && <p role="status">{msg}</p>}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Document</th><th>Amount</th><th>Requested by</th><th>Waiting</th><th>If approved</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.reference}<div className="muted">{r.doc_type} · {r.summary}</div>
                  {r.step_name && <div className="muted">Step {r.step}: {r.step_name}</div>}</td>
                <td>{money(r.amount, r.currency)}</td>
                <td>{r.requested_by}</td>
                <td>
                  {r.waiting_hours} h
                  {r.overdue && <> <span className="badge rejected">Overdue</span></>}
                  {r.escalated && <> <span className="badge pending">Escalated</span></>}
                  {r.no_approver && <div className="error" role="alert">No one can approve this step. Administrators have been told.</div>}
                </td>
                <td>{r.effect}</td>
                <td>
                  {r.can_decide && can("core.approval.decide") && (
                    <>
                      {r.on_behalf_of && <div className="muted">On behalf of {r.on_behalf_of}</div>}
                      <button className="ok" aria-label={`Approve ${r.reference}`} onClick={() => void act(r.id, "approve")}>Approve</button>{" "}
                      <button className="danger" aria-label={`Reject ${r.reference}`} onClick={() => void act(r.id, "reject")}>Reject</button>{" "}
                    </>
                  )}
                  <button className="secondary" aria-label={`History of ${r.reference}`} onClick={() => void showHistory(r)}>History</button>
                </td>
              </tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={6} className="muted">Nothing here.</td></tr>}
          </tbody>
        </table>
      </div>
      {history && (
        <div className="card" aria-label="Status history">
          <h2>History of {history.ref}</h2>
          <div className="table-wrap"><table>
            <thead><tr><th>When</th><th>From</th><th>To</th><th>By</th><th>Reason</th></tr></thead>
            <tbody>
              {history.rows.map((h) => (
                <tr key={h.id}><td>{new Date(h.at).toLocaleString()}</td><td>{h.from}</td><td>{h.to}</td><td>{h.by ?? "not recorded"}</td><td>{h.reason}</td></tr>
              ))}
              {history.rows.length === 0 && <tr><td colSpan={5} className="muted">No changes recorded.</td></tr>}
            </tbody>
          </table></div>
          <button className="secondary" onClick={() => setHistory(null)}>Close</button>
        </div>
      )}
      {companyId && can("core.approval.decide", companyId) && <Delegations companyId={companyId} />}
      {companyId && can("core.company.manage", companyId) && <Escalation companyId={companyId} />}
    </>
  );
}

function Delegations({ companyId }: { companyId: number }) {
  const [list, setList] = useState<Deleg[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [msg, setMsg] = useState("");
  const [f, setF] = useState({ delegate: "", ends: "", reason: "" });

  const load = useCallback(async () => {
    try { setList((await api<{ results: Deleg[] }>(`/approval-delegations/?company=${companyId}`)).results); } catch { setList([]); }
  }, [companyId]);
  useEffect(() => {
    void load();
    api<Page<Person>>("/users/").then((p) => setPeople(p.results)).catch(() => setPeople([]));
  }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setMsg("");
    try {
      await api("/approval-delegations/", { method: "POST", json: { company: companyId, delegate: Number(f.delegate), ends_at: new Date(f.ends).toISOString(), reason: f.reason } });
      setF({ delegate: "", ends: "", reason: "" }); setMsg("Delegation saved."); await load();
    } catch (er) { setMsg(er instanceof Error ? er.message : "Failed"); }
  }
  async function revoke(id: number) {
    try { await api(`/approval-delegations/${id}/revoke/`, { method: "POST", json: {} }); await load(); }
    catch (er) { setMsg(er instanceof Error ? er.message : "Failed"); }
  }

  return (
    <div className="card">
      <h2>Delegate my approvals</h2>
      <p className="muted">A stand-in can decide for you until the end date. They can never approve something you created.</p>
      <form onSubmit={(e) => void add(e)} className="grid">
        <label>Stand-in *
          <select required value={f.delegate} onChange={(e) => setF({ ...f, delegate: e.target.value })}>
            <option value="">Choose a person</option>
            {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
          </select>
        </label>
        <label>Until *<input type="datetime-local" required value={f.ends} onChange={(e) => setF({ ...f, ends: e.target.value })} /></label>
        <label>Reason *<input required maxLength={300} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
        <button type="submit">Save delegation</button>
      </form>
      {msg && <p role="status">{msg}</p>}
      <div className="table-wrap"><table>
        <thead><tr><th>From</th><th>To</th><th>Until</th><th>Reason</th><th>State</th><th /></tr></thead>
        <tbody>
          {list.map((d) => (
            <tr key={d.id}>
              <td>{d.delegator}</td><td>{d.delegate}</td><td>{new Date(d.ends_at).toLocaleString()}</td><td>{d.reason}</td>
              <td>{d.revoked ? "Revoked" : d.active ? "Active" : "Not active"}</td>
              <td>{!d.revoked && <button className="secondary" aria-label={`Revoke delegation to ${d.delegate}`} onClick={() => void revoke(d.id)}>Revoke</button>}</td>
            </tr>
          ))}
          {list.length === 0 && <tr><td colSpan={6} className="muted">No delegations.</td></tr>}
        </tbody>
      </table></div>
    </div>
  );
}

function Escalation({ companyId }: { companyId: number }) {
  const [hours, setHours] = useState("");
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api<{ approval_escalation_hours: number | null }>(`/companies/${companyId}/`).then((c) => setHours(c.approval_escalation_hours?.toString() ?? "")).catch(() => setHours(""));
  }, [companyId]);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setMsg("");
    try {
      await api(`/companies/${companyId}/`, { method: "PATCH", json: { approval_escalation_hours: hours === "" ? null : Number(hours) } });
      setMsg(hours === "" ? "Escalation is off." : "Saved.");
    } catch (er) { setMsg(er instanceof Error ? er.message : "Failed"); }
  }
  return (
    <form className="card" onSubmit={(e) => void save(e)}>
      <h2>Escalation</h2>
      <p className="muted">Remind approvers and administrators when a step has waited this long. Leave empty to switch it off.</p>
      <label>Hours a step may wait<input type="number" min={1} value={hours} onChange={(e) => setHours(e.target.value)} /></label>{" "}
      <button type="submit">Save</button>
      {msg && <p role="status">{msg}</p>}
    </form>
  );
}
