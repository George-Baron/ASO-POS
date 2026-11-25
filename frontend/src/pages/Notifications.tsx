import { useState } from "react";
import { api } from "../lib/api";
import { useList } from "../components/useList";

interface N { id: number; title: string; body: string; link: string; created_at: string; read_at: string | null }

export default function Notifications() {
  const { rows, error, loading, reload } = useList<N>("/notifications/");
  const [msg, setMsg] = useState("");
  async function run(path: string) {
    try { await api(path, { method: "POST" }); await reload(); } catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); }
  }
  return (
    <>
      <h1>Notifications</h1>
      <p><button className="secondary" onClick={() => void run("/notifications/read-all/")} disabled={rows.every((r) => r.read_at)}>Mark all read</button></p>
      {(error || msg) && <p className="error" role="alert">{error || msg}</p>}
      <div className="card">
        {rows.map((n) => (
          <div key={n.id} className="note" style={{ opacity: n.read_at ? 0.6 : 1 }}>
            <strong>{n.title}</strong>
            <div className="muted">{n.body}</div>
            <div className="muted">{new Date(n.created_at).toLocaleString()} {n.link && <a href={n.link}>Open</a>}</div>
            {!n.read_at && <button className="secondary" onClick={() => void run(`/notifications/${n.id}/read/`)}>Mark read</button>}
          </div>
        ))}
        {!loading && rows.length === 0 && <p className="muted">You have no notifications.</p>}
      </div>
    </>
  );
}
