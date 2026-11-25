import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useList } from "../components/useList";

interface Sess { id: number; ip: string | null; user_agent: string; last_seen_at: string; current: boolean }

export default function Account() {
  const { me } = useAuth();
  const { rows, error, reload } = useList<Sess>("/auth/sessions/");
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function revoke(id: number) {
    try { await api(`/auth/sessions/${id}/`, { method: "DELETE" }); await reload(); }
    catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : "Failed" }); }
  }
  async function changePassword(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/auth/password/", { method: "POST", json: { current_password: cur, new_password: next } });
      setCur(""); setNext(""); setMsg({ ok: true, text: "Password changed. Your other sessions were signed out." }); await reload();
    } catch (err) { setMsg({ ok: false, text: err instanceof Error ? err.message : "Failed" }); }
  }
  return (
    <>
      <h1>My account</h1>
      <div className="card"><p><strong>{me?.email}</strong> · Two-step verification: {me?.mfa_enabled ? "On" : "Off"}</p></div>
      <h2 style={{ marginTop: 20 }}>Active sessions</h2>
      {error && <p className="error">{error}</p>}
      <div className="card table-wrap"><table>
        <thead><tr><th>Device</th><th>IP</th><th>Last seen</th><th /></tr></thead>
        <tbody>{rows.map((s) => (
          <tr key={s.id}><td>{s.user_agent || "Unknown"}{s.current && <> <span className="badge approved">this device</span></>}</td>
            <td>{s.ip ?? "—"}</td><td>{new Date(s.last_seen_at).toLocaleString()}</td>
            <td>{!s.current && <button className="danger" onClick={() => void revoke(s.id)}>Sign out</button>}</td></tr>))}
        </tbody></table></div>
      <h2 style={{ marginTop: 20 }}>Change password</h2>
      <form className="card" onSubmit={changePassword} style={{ maxWidth: 420 }}>
        <label htmlFor="cur">Current password</label>
        <input id="cur" type="password" autoComplete="current-password" required value={cur} onChange={(e) => setCur(e.target.value)} style={{ width: "100%" }} />
        <label htmlFor="new">New password (12+ characters)</label>
        <input id="new" type="password" autoComplete="new-password" required minLength={12} value={next} onChange={(e) => setNext(e.target.value)} style={{ width: "100%" }} />
        {msg && <p className={msg.ok ? "muted" : "error"} role={msg.ok ? "status" : "alert"}>{msg.text}</p>}
        <p><button type="submit">Change password</button></p>
      </form>
    </>
  );
}
