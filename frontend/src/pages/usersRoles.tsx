import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { errorText } from "../lib/errors";
import { useAuth } from "../lib/auth";
import { useList } from "../components/useList";

interface User { id: number; email: string; full_name: string; is_active: boolean; mfa_enabled: boolean }
interface Role { id: number; name: string; description: string; permissions: string[]; requires_mfa: boolean; is_system: boolean }
interface Assignment { id: number; user: number; role: number; company: number; branch: number | null }
interface Invitation { id: number; email: string; expires_at: string; accepted_at: string | null; revoked_at: string | null }
interface Branch { id: number; code: string; name: string }

function Msg({ text, ok }: { text: string; ok?: boolean }) {
  return text ? <p role={ok ? "status" : "alert"} className={ok ? "muted" : "error"}>{text}</p> : null;
}

/** People who can sign in, what they may do and where; plus invitations. */
export function UsersPage() {
  const { companyId, can } = useAuth();
  const users = useList<User>("/users/?page_size=200");
  const roles = useList<Role>("/roles/?page_size=200");
  const assignments = useList<Assignment>("/role-assignments/?page_size=200");
  const branches = useList<Branch>("/branches/?page_size=200");
  const invites = useList<Invitation>("/invitations/");
  const [inv, setInv] = useState({ email: "", role: "", branch: "" });
  const [asg, setAsg] = useState({ user: "", role: "", branch: "" });
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [link, setLink] = useState("");
  const canInvite = can("core.user.invite"), canManage = can("core.user.manage"), canAssign = can("core.assignment.manage");
  const roleName = (id: number) => roles.rows.find((r) => r.id === id)?.name ?? `#${id}`;
  const branchName = (id: number | null) => (id == null ? "All branches" : branches.rows.find((b) => b.id === id)?.name ?? `#${id}`);
  const fail = (e: unknown) => { setGood(false); setMsg(errorText(e)); };

  async function invite(e: FormEvent) {
    e.preventDefault(); setMsg(""); setLink("");
    try {
      const r = await api<{ accept_link?: string }>("/invitations/", { method: "POST", json: { email: inv.email, assignments: [{ role: Number(inv.role), company: companyId, branch: inv.branch ? Number(inv.branch) : null }] } });
      setGood(true); setMsg(`Invitation created for ${inv.email}.`); setLink(r.accept_link ?? ""); setInv({ email: "", role: "", branch: "" }); await invites.reload();
    } catch (err) { fail(err); }
  }
  async function toggle(u: User) {
    setMsg("");
    try { await api(`/users/${u.id}/`, { method: "PATCH", json: { is_active: !u.is_active } }); setGood(true); setMsg(`${u.email} is now ${u.is_active ? "deactivated and signed out everywhere" : "active"}.`); await users.reload(); }
    catch (err) { fail(err); }
  }
  async function assign(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/role-assignments/", { method: "POST", json: { user: Number(asg.user), role: Number(asg.role), company: companyId, branch: asg.branch ? Number(asg.branch) : null } }); setGood(true); setMsg("Role assigned."); await assignments.reload(); }
    catch (err) { fail(err); }
  }
  async function unassign(a: Assignment) {
    setMsg("");
    try { await api(`/role-assignments/${a.id}/`, { method: "DELETE" }); setGood(true); setMsg("Role removed."); await assignments.reload(); } catch (err) { fail(err); }
  }
  async function revoke(i: Invitation) {
    setMsg("");
    try { await api(`/invitations/${i.id}/revoke/`, { method: "POST", json: {} }); await invites.reload(); } catch (err) { fail(err); }
  }
  const pending = invites.rows.filter((i) => !i.accepted_at && !i.revoked_at);
  return (
    <>
      <h1>Users</h1>
      <p className="muted">Nobody can sign up on their own. Invite a person, they choose a password from the link, then they enrol two-step verification. A role gives permissions; a branch limits where.</p>
      {[users.error, roles.error].filter(Boolean).map((e) => <p key={e} className="error">{e}</p>)}
      <Msg text={msg} ok={good} />
      {link && <p role="status"><strong>Local use:</strong> email is not sent from this computer. Give this link to the person: <input readOnly aria-label="Invitation link" value={link} onFocus={(e) => e.currentTarget.select()} style={{ width: "100%", fontFamily: "monospace" }} /></p>}
      {canInvite && (
        <form className="card" onSubmit={invite} aria-label="Invite user" style={{ marginBottom: 16 }}>
          <h2>Invite a person</h2>
          <div className="grid">
            <div><label htmlFor="i-email">Email *</label><input id="i-email" type="email" required value={inv.email} onChange={(e) => setInv({ ...inv, email: e.target.value })} /></div>
            <div><label htmlFor="i-role">Role *</label>
              <select id="i-role" required value={inv.role} onChange={(e) => setInv({ ...inv, role: e.target.value })}><option value="">Select…</option>{roles.rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></div>
            <div><label htmlFor="i-branch">Branch</label>
              <select id="i-branch" value={inv.branch} onChange={(e) => setInv({ ...inv, branch: e.target.value })}><option value="">All branches</option>{branches.rows.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
          </div>
          <p><button type="submit" disabled={!inv.email || !inv.role}>Send invitation</button></p>
        </form>
      )}
      {pending.length > 0 && (
        <div className="card table-wrap" style={{ marginBottom: 16 }}>
          <h2>Waiting to accept</h2>
          <table><thead><tr><th>Email</th><th>Expires</th>{canInvite && <th />}</tr></thead><tbody>
            {pending.map((i) => <tr key={i.id}><td>{i.email}</td><td>{i.expires_at}</td>{canInvite && <td><button className="secondary" onClick={() => void revoke(i)}>Revoke</button></td>}</tr>)}
          </tbody></table>
        </div>
      )}
      <div className="card table-wrap" style={{ marginBottom: 16 }}>
        <table>
          <thead><tr><th>Person</th><th>Roles</th><th>Two-step</th><th>Active</th>{canManage && <th />}</tr></thead>
          <tbody>
            {users.rows.map((u) => (
              <tr key={u.id}><td>{u.full_name || "—"}<br /><span className="muted">{u.email}</span></td>
                <td>{assignments.rows.filter((a) => a.user === u.id).map((a) => (
                  <div key={a.id}>{roleName(a.role)} · {branchName(a.branch)}{canAssign && <> <button className="secondary" aria-label={`Remove ${roleName(a.role)} from ${u.email}`} onClick={() => void unassign(a)}>Remove</button></>}</div>
                ))}</td>
                <td>{u.mfa_enabled ? "On" : "Not set up"}</td><td>{u.is_active ? "Yes" : "No"}</td>
                {canManage && <td><button className="secondary" onClick={() => void toggle(u)}>{u.is_active ? "Deactivate" : "Reactivate"}</button></td>}</tr>
            ))}
            {users.rows.length === 0 && <tr><td colSpan={5} className="muted">No users.</td></tr>}
          </tbody>
        </table>
      </div>
      {canAssign && (
        <form className="card" onSubmit={assign} aria-label="Assign role">
          <h2>Give an existing person a role</h2>
          <div className="grid">
            <div><label htmlFor="a-user">Person *</label>
              <select id="a-user" required value={asg.user} onChange={(e) => setAsg({ ...asg, user: e.target.value })}><option value="">Select…</option>{users.rows.map((u) => <option key={u.id} value={u.id}>{u.full_name || u.email}</option>)}</select></div>
            <div><label htmlFor="a-role">Role *</label>
              <select id="a-role" required value={asg.role} onChange={(e) => setAsg({ ...asg, role: e.target.value })}><option value="">Select…</option>{roles.rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></div>
            <div><label htmlFor="a-branch">Branch</label>
              <select id="a-branch" value={asg.branch} onChange={(e) => setAsg({ ...asg, branch: e.target.value })}><option value="">All branches</option>{branches.rows.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
          </div>
          <p><button type="submit" disabled={!asg.user || !asg.role}>Assign</button></p>
        </form>
      )}
    </>
  );
}

/** Roles are bundles of permissions. Only a platform administrator can define or change them. */
export function RolesPage() {
  const { me } = useAuth();
  const roles = useList<Role>("/roles/?page_size=200");
  const [catalogue, setCatalogue] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<{ id: number | null; name: string; description: string; requires_mfa: boolean; permissions: Set<string> } | null>(null);
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false);
  const admin = !!me?.is_platform_admin;
  useEffect(() => { api<{ permissions: Record<string, string> }>("/meta/permissions/").then((r) => setCatalogue(r.permissions)).catch(() => undefined); }, []);
  const groups = Object.entries(catalogue).reduce<Record<string, [string, string][]>>((acc, [code, label]) => { (acc[code.split(".")[0]] ??= []).push([code, label]); return acc; }, {});
  const start = (r?: Role) => setEditing({ id: r?.id ?? null, name: r?.name ?? "", description: r?.description ?? "", requires_mfa: r?.requires_mfa ?? true, permissions: new Set(r?.permissions ?? []) });
  async function save(e: FormEvent) {
    e.preventDefault(); if (!editing) return; setMsg("");
    const body = { name: editing.name, description: editing.description, requires_mfa: editing.requires_mfa, permissions: [...editing.permissions].sort() };
    try {
      await api(editing.id == null ? "/roles/" : `/roles/${editing.id}/`, { method: editing.id == null ? "POST" : "PATCH", json: body });
      setGood(true); setMsg("Role saved."); setEditing(null); await roles.reload();
    } catch (err) { setGood(false); setMsg(errorText(err)); }
  }
  const toggle = (code: string) => setEditing((c) => { if (!c) return c; const p = new Set(c.permissions); if (p.has(code)) p.delete(code); else p.add(code); return { ...c, permissions: p }; });
  return (
    <>
      <h1>Roles</h1>
      <p className="muted">{admin ? "Roles are shared by every company. Changing one changes what everyone holding it may do." : "You can see the roles. Only a platform administrator can change them."}</p>
      {roles.error && <p className="error">{roles.error}</p>}
      <Msg text={msg} ok={good} />
      {admin && !editing && <p><button onClick={() => start()}>New role</button></p>}
      {editing && (
        <form className="card" onSubmit={save} aria-label={editing.id == null ? "New role" : "Edit role"} style={{ marginBottom: 16 }}>
          <label htmlFor="r-name">Name *</label><input id="r-name" required value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
          <label htmlFor="r-desc">Description</label><input id="r-desc" value={editing.description} onChange={(e) => setEditing({ ...editing, description: e.target.value })} />
          <p><label><input type="checkbox" checked={editing.requires_mfa} onChange={(e) => setEditing({ ...editing, requires_mfa: e.target.checked })} /> Requires two-step verification</label></p>
          {Object.entries(groups).map(([g, items]) => (
            <fieldset key={g}><legend>{g}</legend>
              {items.map(([code, label]) => <label key={code} style={{ display: "block" }}><input type="checkbox" checked={editing.permissions.has(code)} onChange={() => toggle(code)} /> {label} <span className="muted">({code})</span></label>)}
            </fieldset>
          ))}
          <p><button type="submit" disabled={!editing.name}>Save role</button> <button type="button" className="secondary" onClick={() => setEditing(null)}>Cancel</button></p>
        </form>
      )}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Role</th><th>What it allows</th><th>Two-step</th>{admin && <th />}</tr></thead>
          <tbody>
            {roles.rows.map((r) => (
              <tr key={r.id}><td>{r.name}{r.is_system && <span className="muted"> (built in)</span>}<br /><span className="muted">{r.description}</span></td>
                <td>{r.permissions.includes("*") ? "Everything" : `${r.permissions.length} permissions`}</td><td>{r.requires_mfa ? "Required" : "Optional"}</td>
                {admin && <td><button className="secondary" onClick={() => start(r)}>Edit</button></td>}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
