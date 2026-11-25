import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { errorText } from "../lib/errors";
import { useAuth } from "../lib/auth";
import { useList } from "../components/useList";

const DOC_TYPES: [string, string][] = [["stock_adjustment", "Stock adjustments"], ["price_list", "Price lists"], ["purchase_order", "Purchase orders"], ["sale_return", "Refunds and returns"]];
const docLabel = (v: string) => DOC_TYPES.find(([k]) => k === v)?.[1] ?? v;
interface Step { order: number; name: string; approver_role: number }
interface Policy { id: number; doc_type: string; name: string; min_amount: string; max_amount: string | null; is_active: boolean; creator_cannot_approve: boolean; steps: Step[] }
interface Role { id: number; name: string }

/** Which documents need approval, up to what amount, and by which role. Nothing is approvable until a rule exists. */
export default function ApprovalRulesPage() {
  const { companyId, can } = useAuth();
  const policies = useList<Policy>("/approval-policies/");
  const roles = useList<Role>("/roles/");
  const manage = can("core.approvalpolicy.manage");
  const [f, setF] = useState({ doc_type: "stock_adjustment", name: "", min_amount: "0", max_amount: "", role: "", self_ok: false });
  const [quick, setQuick] = useState({ role: "", second: "", limit: "", self_ok: false });
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const roleName = (id: number) => roles.rows.find((r) => r.id === id)?.name ?? `#${id}`;

  async function post(body: object) {
    await api("/approval-policies/", { method: "POST", json: body });
  }
  async function add(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      await post({ company: companyId, doc_type: f.doc_type, name: f.name, min_amount: f.min_amount || "0", max_amount: f.max_amount || null, creator_cannot_approve: !f.self_ok, poster_cannot_approve: !f.self_ok, steps: [{ order: 1, name: "Approval", approver_role: Number(f.role) }] });
      setGood(true); setMsg("Rule added."); setF({ ...f, name: "" }); await policies.reload();
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  async function quickStart(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const have = new Set(policies.rows.map((p) => p.doc_type));
      for (const [type, label] of DOC_TYPES) {
        if (have.has(type)) continue;
        const strict = { creator_cannot_approve: !quick.self_ok, poster_cannot_approve: !quick.self_ok };
        const first = { order: 1, name: "Approval", approver_role: Number(quick.role) };
        if (quick.second) { // two levels: under the limit one approver, from the limit up a second one as well
          await post({ company: companyId, doc_type: type, name: `${label}: under the limit`, min_amount: "0", max_amount: quick.limit, ...strict, steps: [first] });
          await post({ company: companyId, doc_type: type, name: `${label}: limit and above`, min_amount: quick.limit, max_amount: null, ...strict, steps: [first, { order: 2, name: "Second approval", approver_role: Number(quick.second) }] });
        } else await post({ company: companyId, doc_type: type, name: `${label}: any amount`, min_amount: "0", max_amount: null, ...strict, steps: [first] });
      }
      setGood(true); setMsg("Rules added for every document type that had none."); await policies.reload();
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  const missing = DOC_TYPES.filter(([k]) => !policies.rows.some((p) => p.doc_type === k && p.is_active));
  return (
    <>
      <h1>Approval rules</h1>
      <p className="muted">A document that needs approval cannot be sent until a rule covers it (“no approval policy”). A rule says which role approves, for amounts from–to. By default the person who created a document cannot approve it, and the person who posts it cannot be its approver.</p>
      {policies.error && <p className="error">{policies.error}</p>}
      {missing.length > 0 && <p role="status">No active rule yet for: {missing.map(([, l]) => l).join(", ")}.</p>}
      {manage && missing.length > 0 && (
        <form className="card" onSubmit={quickStart} aria-label="Quick start" style={{ marginBottom: 16 }}>
          <h2>Quick start</h2>
          <p className="muted">One approving role for any amount, or two levels: a manager approves everything and a second role also approves from an amount you choose.</p>
          <label htmlFor="q-role">Approving role *</label>
          <select id="q-role" required value={quick.role} onChange={(e) => setQuick({ ...quick, role: e.target.value })}>
            <option value="">Select…</option>{roles.rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
          <label htmlFor="q-second">Second approving role (optional, for larger amounts)</label>
          <select id="q-second" value={quick.second} onChange={(e) => setQuick({ ...quick, second: e.target.value })}>
            <option value="">None: one approver for any amount</option>{roles.rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
          {quick.second && (<><label htmlFor="q-limit">Amount from which the second approver is also needed *</label>
            <input id="q-limit" inputMode="decimal" required value={quick.limit} onChange={(e) => setQuick({ ...quick, limit: e.target.value })} />
            <p className="muted">You choose this amount; none is assumed.</p></>)}
          <p><label><input type="checkbox" checked={quick.self_ok} onChange={(e) => setQuick({ ...quick, self_ok: e.target.checked })} /> I am the only person who works here: let the same person create, approve and post their own documents</label></p>
          {quick.self_ok && <p className="muted">This removes a safeguard: one person can create, approve and post the same document. Switch it off here again once you have a second person.</p>}
          <p><button type="submit" disabled={busy || !quick.role || (!!quick.second && !(Number(quick.limit) > 0))}>Add rules</button></p>
        </form>
      )}
      {manage && (
        <form className="card" onSubmit={add} aria-label="New approval rule" style={{ marginBottom: 16 }}>
          <h2>New rule</h2>
          <div className="grid">
            <div><label htmlFor="a-type">Document *</label>
              <select id="a-type" value={f.doc_type} onChange={(e) => setF({ ...f, doc_type: e.target.value })}>{DOC_TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
            <div><label htmlFor="a-name">Rule name *</label><input id="a-name" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="a-min">From amount</label><input id="a-min" type="number" step="any" min="0" value={f.min_amount} onChange={(e) => setF({ ...f, min_amount: e.target.value })} /></div>
            <div><label htmlFor="a-max">Up to (blank = no limit)</label><input id="a-max" type="number" step="any" min="0" value={f.max_amount} onChange={(e) => setF({ ...f, max_amount: e.target.value })} /></div>
            <div><label htmlFor="a-role">Approving role *</label>
              <select id="a-role" required value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>
                <option value="">Select…</option>{roles.rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select></div>
          </div>
          <p><label><input type="checkbox" checked={f.self_ok} onChange={(e) => setF({ ...f, self_ok: e.target.checked })} /> The same person may create, approve and post</label></p>
          <p><button type="submit" disabled={busy || !f.role}>Add rule</button></p>
        </form>
      )}
      {msg && <p role={good ? "status" : "alert"} className={good ? "muted" : "error"}>{msg}</p>}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Document</th><th>Rule</th><th>Amount</th><th>Approved by</th><th>Creator may approve</th><th>Active</th></tr></thead>
          <tbody>
            {policies.rows.map((p) => (
              <tr key={p.id}><td>{docLabel(p.doc_type)}</td><td>{p.name}</td><td>{p.min_amount} – {p.max_amount ?? "no limit"}</td>
                <td>{p.steps.map((s) => roleName(s.approver_role)).join(" → ")}</td><td>{p.creator_cannot_approve ? "No" : "Yes"}</td><td>{p.is_active ? "Yes" : "No"}</td></tr>
            ))}
            {policies.rows.length === 0 && <tr><td colSpan={6} className="muted">No rules yet. Until you add one, nothing can be sent for approval.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
