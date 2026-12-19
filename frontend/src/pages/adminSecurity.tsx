import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";

interface Role { id: number; name: string; permissions: string[] }

// ---------------------------------------------------------------- Permission matrix
/** Roles across, permissions down. Read-only: edit a role on the Roles screen. */
export function PermissionMatrixPage() {
  const [roles, setRoles] = useState<Role[]>([]); const [cat, setCat] = useState<Record<string, string>>({}); const [err, setErr] = useState("");
  const [q, setQ] = useState("");
  useEffect(() => {
    api<{ results: Role[] }>("/roles/?page_size=200").then((r) => setRoles(r.results)).catch((x) => setErr(errorText(x)));
    api<{ permissions: Record<string, string> }>("/meta/permissions/").then((r) => setCat(r.permissions)).catch((x) => setErr(errorText(x)));
  }, []);
  const perms = useMemo(() => Object.keys(cat).sort().filter((p) => !q || p.includes(q.toLowerCase()) || cat[p].toLowerCase().includes(q.toLowerCase())), [cat, q]);
  const has = (r: Role, p: string) => r.permissions.includes("*") || r.permissions.includes(p);
  return (
    <>
      <h1>Permission matrix</h1>
      <p className="muted">Which role can do what. To change a role, use the Roles screen; every change is kept in its history.</p>
      {err && <p role="alert" className="error">{err}</p>}
      <p><label htmlFor="pm-q">Find a permission</label>{" "}<input id="pm-q" value={q} onChange={(e) => setQ(e.target.value)} /></p>
      <div className="card table-wrap">
        <table aria-label="Permission matrix">
          <thead><tr><th>Permission</th>{roles.map((r) => <th key={r.id}>{r.name}</th>)}</tr></thead>
          <tbody>
            {perms.map((p) => (
              <tr key={p}><td title={cat[p]}>{p}<br /><span className="muted">{cat[p]}</span></td>
                {roles.map((r) => <td key={r.id} aria-label={`${r.name} ${p}`}>{has(r, p) ? "Yes" : "–"}</td>)}</tr>))}
            {perms.length === 0 && <tr><td colSpan={roles.length + 1} className="muted">No permission matches.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- Access review + temporary access
interface Held { assignment: number; role: string; branch: string | null; temporary: boolean; expires_at: string | null; expired: boolean; delegated_by: string | null; reason: string }
interface Person { user: number; email: string; full_name: string; is_active: boolean; mfa_enabled: boolean; locked: boolean; last_seen_at: string | null; roles: Held[] }

export function AccessReviewPage() {
  const { companyId, can } = useAuth();
  const [rows, setRows] = useState<Person[]>([]); const [msg, setMsg] = useState(""); const [good, setGood] = useState(false);
  const [roles, setRoles] = useState<Role[]>([]);
  const [f, setF] = useState({ user: "", role: "", expires: "", reason: "" });
  const load = useCallback(async () => {
    try { setRows((await api<{ results: Person[] }>(`/access-review/?company=${companyId}`)).results); } catch (x) { setGood(false); setMsg(errorText(x)); }
  }, [companyId]);
  useEffect(() => { void load(); api<{ results: Role[] }>("/roles/?page_size=200").then((r) => setRoles(r.results)).catch(() => undefined); }, [load]);
  async function act(path: string, done: string) {
    setMsg("");
    try { await api(path, { method: "POST" }); setGood(true); setMsg(done); await load(); } catch (x) { setGood(false); setMsg(errorText(x)); }
  }
  async function lend(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try {
      await api("/role-assignments/delegate/", { method: "POST", json: { user: Number(f.user), role: Number(f.role), company: companyId, branch: null, expires_at: new Date(f.expires).toISOString(), reason: f.reason } });
      setGood(true); setMsg("Temporary access given. It stops by itself at the end time."); setF({ user: "", role: "", expires: "", reason: "" }); await load();
    } catch (x) { setGood(false); setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Access review</h1>
      <p className="muted">Everyone with access, what they hold, where, and when temporary access ends. Check it on a regular schedule.</p>
      {msg && <p role={good ? "status" : "alert"} className={good ? "muted" : "error"}>{msg}</p>}
      {can("core.assignment.delegate") && (
        <form className="card" onSubmit={lend} aria-label="Give temporary access" style={{ margin: "12px 0" }}>
          <h2>Give temporary access</h2>
          <p className="muted">Lend a role you hold to a colleague, for up to 90 days. You can only lend what you hold yourself.</p>
          <div className="grid">
            <div><label htmlFor="ta-user">Person *</label><select id="ta-user" required value={f.user} onChange={(e) => setF({ ...f, user: e.target.value })}><option value="">Select…</option>{rows.map((r) => <option key={r.user} value={r.user}>{r.email}</option>)}</select></div>
            <div><label htmlFor="ta-role">Role *</label><select id="ta-role" required value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}><option value="">Select…</option>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></div>
            <div><label htmlFor="ta-end">Ends *</label><input id="ta-end" type="datetime-local" required value={f.expires} onChange={(e) => setF({ ...f, expires: e.target.value })} /></div>
            <div><label htmlFor="ta-why">Why *</label><input id="ta-why" required maxLength={300} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></div>
          </div>
          <p><button type="submit">Give access</button></p>
        </form>)}
      <div className="card table-wrap">
        <table aria-label="Access review">
          <thead><tr><th>Person</th><th>Roles</th><th>Two-step</th><th>Last seen</th><th /></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.user}>
                <td>{p.email}{!p.is_active && <span className="muted"> (disabled)</span>}{p.locked && <strong> · locked</strong>}</td>
                <td>{p.roles.map((r) => (
                  <div key={r.assignment}>{r.role}{r.branch ? ` at ${r.branch}` : ""}
                    {r.temporary && <em>{r.expired ? " · ended" : ` · until ${r.expires_at?.slice(0, 16).replace("T", " ")}`}{r.delegated_by ? ` · lent by ${r.delegated_by}` : ""}</em>}</div>))}</td>
                <td>{p.mfa_enabled ? "On" : "Off"}</td>
                <td>{p.last_seen_at ? p.last_seen_at.slice(0, 10) : "Never"}</td>
                <td style={{ display: "flex", gap: 6 }}>
                  {can("core.session.manage") && p.locked && <button className="secondary" aria-label={`Unlock ${p.email}`} onClick={() => void act(`/users/${p.user}/unlock/`, "Unlocked.")}>Unlock</button>}
                  {can("core.session.manage") && <button className="secondary" aria-label={`Sign out ${p.email}`} onClick={() => void act(`/users/${p.user}/sign-out/`, "Signed out everywhere.")}>Sign out everywhere</button>}
                </td>
              </tr>))}
            {rows.length === 0 && <tr><td colSpan={5} className="muted">Nobody has access yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- Backups
interface Backup { id: number; file_name: string; size_bytes: number; status: string; error: string; created_at: string; tested: boolean; tested_at: string | null; test_ok: boolean | null; test_result: string }
interface Restore { id: number; file_name: string; reason: string; status: string; requested_by: string; decided_by: string | null; backup: number }
interface Sys { email_provider_connected: boolean; sms_provider_connected: boolean; never_tested: boolean }

export function BackupsPage() {
  const { can } = useAuth();
  const [b, setB] = useState<Backup[]>([]); const [r, setR] = useState<Restore[]>([]); const [sys, setSys] = useState<Sys | null>(null);
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [asking, setAsking] = useState<Backup | null>(null); const [why, setWhy] = useState("");
  const load = useCallback(async () => {
    try {
      setB((await api<{ results: Backup[] }>("/backups/")).results);
      setR((await api<{ results: Restore[] }>("/restore-requests/")).results);
      setSys(await api<Sys>("/system/status/"));
    } catch (x) { setGood(false); setMsg(errorText(x)); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function post(path: string, json: unknown, done: string) {
    setMsg("");
    try { await api(path, { method: "POST", json }); setGood(true); setMsg(done); await load(); } catch (x) { setGood(false); setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Backups</h1>
      <p className="muted">A backup you have never test-restored is marked “Never tested”. Restoring needs a reason and a second person to approve.</p>
      {msg && <p role={good ? "status" : "alert"} className={good ? "muted" : "error"}>{msg}</p>}
      {sys && (
        <p className="muted">Email: {sys.email_provider_connected ? "connected" : "not connected (alerts show inside the app only)"} · SMS: {sys.sms_provider_connected ? "connected" : "not connected"}</p>)}
      {sys?.never_tested && <p role="alert" className="error">No backup has been test-restored yet. Test one before you rely on it.</p>}
      {can("core.backup.manage") && <p><button onClick={() => void post("/backups/", {}, "Backup taken.")}>Take a backup now</button></p>}
      <div className="card table-wrap">
        <table aria-label="Backups">
          <thead><tr><th>When</th><th>Size</th><th>State</th><th /></tr></thead>
          <tbody>
            {b.map((x) => (
              <tr key={x.id}><td>{x.created_at.slice(0, 16).replace("T", " ")}</td><td>{Math.round(x.size_bytes / 1024)} KB</td>
                <td>{x.status !== "ok" ? `Failed: ${x.error}` : !x.tested ? "Never tested" : x.test_ok ? `Tested OK (${x.tested_at?.slice(0, 10)})` : `Test FAILED: ${x.test_result}`}</td>
                <td style={{ display: "flex", gap: 6 }}>
                  {can("core.backup.manage") && x.status === "ok" && <button className="secondary" aria-label={`Test restore ${x.id}`} onClick={() => void post(`/backups/${x.id}/test-restore/`, {}, "Test restore finished.")}>Test restore</button>}
                  {can("core.backup.manage") && x.status === "ok" && <button className="secondary" aria-label={`Ask to restore ${x.id}`} onClick={() => setAsking(x)}>Ask to restore</button>}
                </td></tr>))}
            {b.length === 0 && <tr><td colSpan={4} className="muted">No backups yet.</td></tr>}
          </tbody>
        </table>
      </div>
      {asking && (
        <form className="card" aria-label="Ask to restore" style={{ margin: "12px 0" }} onSubmit={(e) => { e.preventDefault(); void post("/restore-requests/", { backup: asking.id, reason: why }, "Restore requested. A second person must approve it."); setAsking(null); setWhy(""); }}>
          <label htmlFor="rr-why">Why do you need this restore? *</label><input id="rr-why" required maxLength={500} value={why} onChange={(e) => setWhy(e.target.value)} />
          <p><button type="submit">Send request</button> <button type="button" className="secondary" onClick={() => setAsking(null)}>Cancel</button></p>
        </form>)}
      <h2>Restore requests</h2>
      <div className="card table-wrap">
        <table aria-label="Restore requests">
          <thead><tr><th>Backup</th><th>Reason</th><th>Asked by</th><th>State</th><th /></tr></thead>
          <tbody>
            {r.map((x) => (
              <tr key={x.id}><td>{x.file_name}</td><td>{x.reason}</td><td>{x.requested_by}</td><td>{x.status}{x.decided_by ? ` by ${x.decided_by}` : ""}</td>
                <td style={{ display: "flex", gap: 6 }}>
                  {can("core.backup.approve") && x.status === "pending" && <>
                    <button aria-label={`Approve restore ${x.id}`} onClick={() => void post(`/restore-requests/${x.id}/decide/`, { approve: true }, "Approved. Run the restore from the server command.")}>Approve</button>
                    <button className="secondary" aria-label={`Reject restore ${x.id}`} onClick={() => void post(`/restore-requests/${x.id}/decide/`, { approve: false }, "Rejected.")}>Reject</button></>}
                </td></tr>))}
            {r.length === 0 && <tr><td colSpan={5} className="muted">No restore requests.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
