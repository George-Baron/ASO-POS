import { useState, type FormEvent } from "react";
import { ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Login() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [otp, setOtp] = useState("");
  const [needOtp, setNeedOtp] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const recovery = otp.includes("-") ? otp : undefined;
      await login(email, password, recovery ? undefined : otp || undefined, recovery);
    } catch (err) {
      if (err instanceof ApiError && err.code === "mfa_required") setNeedOtp(true);
      else setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally { setBusy(false); }
  }

  return (
    <div className="center">
      <form className="card auth-card" onSubmit={submit}>
        <h1>Sign in to Aso ERP</h1>
        <label htmlFor="email">Email</label>
        <input id="email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} style={{ width: "100%" }} />
        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} style={{ width: "100%" }} />
        {needOtp && (
          <>
            <label htmlFor="otp">Verification code (or recovery code)</label>
            <input id="otp" inputMode="numeric" autoComplete="one-time-code" autoFocus required value={otp} onChange={(e) => setOtp(e.target.value)} style={{ width: "100%" }} />
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <p><button disabled={busy} type="submit">{needOtp ? "Verify" : "Sign in"}</button></p>
        <p className="muted">Accounts are created by invitation only.</p>
      </form>
    </div>
  );
}
