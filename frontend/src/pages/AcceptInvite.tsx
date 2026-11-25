import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../lib/api";

export default function AcceptInvite() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [name, setName] = useState("");
  const [pw, setPw] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    try { await api("/auth/accept-invitation/", { method: "POST", json: { token, password: pw, full_name: name } }); setDone(true); }
    catch (err) { setError(err instanceof Error ? err.message : "Could not accept the invitation"); }
  }
  if (!token) return <div className="center"><div className="card auth-card"><h1>Invitation link incomplete</h1><p className="muted">Open the full link from your invitation email.</p></div></div>;
  if (done) return <div className="center"><div className="card auth-card"><h1>Account created</h1><p><a href="/">Continue to sign in</a></p></div></div>;
  return (
    <div className="center">
      <form className="card auth-card" onSubmit={submit}>
        <h1>Accept your invitation</h1>
        <label htmlFor="name">Full name</label>
        <input id="name" required value={name} onChange={(e) => setName(e.target.value)} style={{ width: "100%" }} />
        <label htmlFor="pw">Choose a password (12+ characters)</label>
        <input id="pw" type="password" autoComplete="new-password" required minLength={12} value={pw} onChange={(e) => setPw(e.target.value)} style={{ width: "100%" }} />
        {error && <p className="error" role="alert">{error}</p>}
        <p><button type="submit">Create account</button></p>
      </form>
    </div>
  );
}
