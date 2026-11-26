import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { useList } from "../components/useList";
import MasterData from "./MasterData";

// --- customers -------------------------------------------------------------------------------------------
export function CustomersPage() {
  const { me } = useAuth();
  const options = (me?.companies ?? []).map((c) => ({ value: c.id, label: `${c.code} ${c.name}` }));
  const only = options.length === 1 ? options[0].value : "";
  return (
    <MasterData title="Customers" noun="customer" path="/customers/customers/" managePerm="customers.customer.create"
      emptyHint="Add the people who buy from you. A phone number lets the till find them and award loyalty points."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "name", label: "Name", required: true }, { name: "phone", label: "Phone" }, { name: "email", label: "Email" },
        { name: "is_active", label: "Active", type: "boolean", default: "true" }]}
      columns={[{ header: "Name", cell: (r) => String(r.name) }, { header: "Phone", cell: (r) => String(r.phone || "—") },
        { header: "Email", cell: (r) => String(r.email || "—") },
        { header: "Points", cell: (r) => <Link to={`/customers/${r.id}/loyalty`}>{String(r.loyalty_balance ?? 0)}</Link> },
        { header: "Active", cell: (r) => (r.is_active ? "Yes" : "No") }]} />
  );
}

// --- one customer's points history, with a manual correction ----------------------------------------------
interface Entry { id: number; kind: string; points: number; balance_after: number; source_type: string; memo: string; created_at: string }
const KIND: Record<string, string> = { earn: "Earned", redeem: "Spent", adjust: "Adjusted", reversal: "Taken back" };

export function CustomerLoyaltyPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const entries = useList<Entry>(`/customers/customers/${id}/loyalty/`);
  const [name, setName] = useState("");
  const [points, setPoints] = useState(""); const [memo, setMemo] = useState("");
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(() => crypto.randomUUID());
  useEffect(() => { api<{ name: string }>(`/customers/customers/${id}/`).then((c) => setName(c.name)).catch(() => undefined); }, [id]);
  async function adjust(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      await api(`/customers/customers/${id}/loyalty-adjust/`, { method: "POST", json: { points: Number(points), memo, key } });
      setGood(true); setMsg("Points adjusted."); setPoints(""); setMemo(""); setKey(crypto.randomUUID()); await entries.reload();
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  return (
    <>
      <p><Link to="/customers">← Customers</Link></p>
      <h1>Loyalty points{name ? `: ${name}` : ""}</h1>
      {entries.error && <p className="error">{entries.error}</p>}
      {can("customers.loyalty.post") && (
        <form className="card" onSubmit={adjust} aria-label="Adjust points" style={{ marginBottom: 16 }}>
          <h2>Correct the balance</h2>
          <p className="muted">Use a negative number to take points away. Every change is recorded with your name and the reason.</p>
          <label htmlFor="lp-points">Points (+ or −)</label>
          <input id="lp-points" type="number" step="1" required value={points} onChange={(e) => setPoints(e.target.value)} />
          <label htmlFor="lp-memo">Reason</label>
          <input id="lp-memo" required maxLength={200} value={memo} onChange={(e) => setMemo(e.target.value)} />
          {msg && <p role="status" className={good ? "ok" : "error"}>{msg}</p>}
          <p><button type="submit" disabled={busy || !Number(points) || !memo.trim()}>Adjust points</button></p>
        </form>)}
      <table>
        <thead><tr><th>When</th><th>What</th><th>Points</th><th>Balance</th><th>Note</th></tr></thead>
        <tbody>{entries.rows.map((e) => (
          <tr key={e.id}><td>{new Date(e.created_at).toLocaleString()}</td><td>{KIND[e.kind] ?? e.kind}</td><td>{e.points > 0 ? `+${e.points}` : e.points}</td><td>{e.balance_after}</td><td>{e.memo}</td></tr>))}
          {entries.rows.length === 0 && !entries.error && <tr><td colSpan={5} className="muted">No points yet.</td></tr>}</tbody>
      </table>
    </>
  );
}
