import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

/** Shown instead of the app while a role that requires MFA is held and MFA is not enrolled. */
export default function MfaEnrol() {
  const { refresh, logout } = useAuth();
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState("");

  async function start() {
    try { setSetup(await api("/auth/mfa/enrol/", { method: "POST" })); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "Failed"); }
  }
  async function confirm(e: FormEvent) {
    e.preventDefault();
    try { setCodes((await api<{ recovery_codes: string[] }>("/auth/mfa/confirm/", { method: "POST", json: { code } })).recovery_codes); setError(""); }
    catch (err) { setError(err instanceof Error ? err.message : "Invalid code"); }
  }

  return (
    <div className="center">
      <div className="card auth-card">
        <h1>Set up two-step verification</h1>
        {codes ? (
          <>
            <p>Save these recovery codes somewhere safe. Each works once and they will not be shown again.</p>
            <pre>{codes.join("\n")}</pre>
            <button onClick={() => void refresh()}>I have saved them — continue</button>
          </>
        ) : !setup ? (
          <>
            <p>Your role requires an authenticator app (TOTP) before you can continue.</p>
            <button onClick={() => void start()}>Begin setup</button>
          </>
        ) : (
          <form onSubmit={confirm}>
            <p>Add this key to your authenticator app, then enter the 6-digit code.</p>
            <p><code>{setup.secret}</code></p>
            <label htmlFor="code">6-digit code</label>
            <input id="code" inputMode="numeric" value={code} onChange={(e) => setCode(e.target.value)} required />
            <p><button type="submit">Confirm</button></p>
          </form>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <p><button className="secondary" onClick={() => void logout()}>Sign out</button></p>
      </div>
    </div>
  );
}
