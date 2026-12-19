import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { money } from "../lib/format";
import { useList } from "../components/useList";

interface Period { id: number; name: string; start_date: string; end_date: string; status: string }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
interface Row { code: string; name: string; amount: string }
interface Income { income: Row[]; expenses: Row[]; total_income: string; total_expenses: string; net_income: string }
interface Balance { assets: Row[]; liabilities: Row[]; equity: Row[]; current_earnings: string; total_assets: string; total_liabilities: string; total_equity: string; balanced: boolean }
interface Checks { can_close: boolean; blockers: { code: string; message: string }[] }
const today = () => new Date().toISOString().slice(0, 10);
const monthStart = () => `${today().slice(0, 8)}01`;

function Section({ title, rows, total }: { title: string; rows: Row[]; total?: string }) {
  return (
    <>
      <tr><th colSpan={2} style={{ textAlign: "left", paddingTop: 12 }}>{title}</th></tr>
      {rows.map((r) => <tr key={r.code}><td>{r.code} {r.name}</td><td style={{ textAlign: "right" }}>{money(r.amount)}</td></tr>)}
      {total != null && <tr><td><strong>Total {title.toLowerCase()}</strong></td><td style={{ textAlign: "right" }}><strong>{money(total)}</strong></td></tr>}
    </>
  );
}

function Periods() {
  const { can, companyId } = useAuth();
  const { rows, error, reload } = useList<Period>(companyId ? `/accounting/periods/?company=${companyId}` : "/accounting/periods/");
  const [checks, setChecks] = useState<{ id: number; c: Checks } | null>(null); const [msg, setMsg] = useState("");
  async function check(p: Period) { setMsg(""); try { setChecks({ id: p.id, c: await api<Checks>(`/accounting/periods/${p.id}/checks/`) }); } catch (x) { setMsg(errorText(x)); } }
  async function close(p: Period) { setMsg(""); try { await api(`/accounting/periods/${p.id}/close/`, { method: "POST", json: {} }); setChecks(null); await reload(); } catch (x) { setMsg(errorText(x)); } }
  async function reopen(p: Period) {
    const reason = window.prompt(`Why reopen ${p.name}? Entries can be posted into it again.`);
    if (!reason?.trim()) return;
    setMsg(""); try { await api(`/accounting/periods/${p.id}/reopen/`, { method: "POST", json: { reason: reason.trim() } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  async function ask(p: Period) {
    const reason = window.prompt(`Why should ${p.name} be reopened? A different person must approve before it can be.`);
    if (!reason?.trim()) return;
    setMsg(""); try { await api(`/accounting/periods/${p.id}/request-reopen/`, { method: "POST", json: { reason: reason.trim() } }); setMsg(`Asked to reopen ${p.name}. It waits in Approvals.`); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <p className="muted">Periods close in order. A period cannot close while an earlier one is open or a bank statement ending in it is not reconciled. A closed period reopens only after you ask, with a reason, and a different person approves.</p>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      <table>
        <thead><tr><th>Period</th><th>From</th><th>To</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{rows.map((p) => (
          <tr key={p.id}><td>{p.name}</td><td>{p.start_date}</td><td>{p.end_date}</td><td><span className={`badge ${p.status === "open" ? "pending" : "approved"}`}>{p.status === "open" ? "Open" : "Closed"}</span></td>
            <td>{p.status === "open" && can("accounting.period.manage") && <><button className="secondary" aria-label={`Check ${p.name}`} onClick={() => void check(p)}>Check</button>{" "}
              <button aria-label={`Close ${p.name}`} onClick={() => void close(p)}>Close</button></>}
              {p.status === "closed" && can("accounting.period.manage") && <button className="secondary" aria-label={`Ask to reopen ${p.name}`} onClick={() => void ask(p)}>Ask to reopen</button>}{" "}
              {p.status === "closed" && can("accounting.period.reopen") && <button className="secondary" aria-label={`Reopen ${p.name}`} onClick={() => void reopen(p)}>Reopen</button>}</td></tr>))}</tbody>
      </table>
      {checks && <div className="card" aria-label="Close check" style={{ marginTop: 16 }}>{checks.c.can_close ? <p>Nothing stops this period from closing.</p> : <><p>This period cannot close yet:</p><ul>{checks.c.blockers.map((b, i) => <li key={i}>{b.message}</li>)}</ul></>}</div>}
    </>
  );
}

function IncomeStatement({ company }: { company: number }) {
  const [start, setStart] = useState(monthStart()); const [end, setEnd] = useState(today()); const [d, setD] = useState<Income | null>(null); const [msg, setMsg] = useState("");
  async function run(e: FormEvent) { e.preventDefault(); setMsg(""); try { setD(await api<Income>(`/accounting/statements/income/?company=${company}&start=${start}&end=${end}`)); } catch (x) { setMsg(errorText(x)); } }
  return (
    <>
      <form onSubmit={run} aria-label="Income statement range" style={{ display: "flex", gap: 8, alignItems: "end" }}>
        <div><label htmlFor="is-start">From</label><input id="is-start" type="date" required value={start} onChange={(e) => setStart(e.target.value)} /></div>
        <div><label htmlFor="is-end">To</label><input id="is-end" type="date" required value={end} onChange={(e) => setEnd(e.target.value)} /></div>
        <button type="submit">Show</button>
      </form>
      {msg && <p role="alert" className="error">{msg}</p>}
      {d && <table aria-label="Income statement"><tbody>
        <Section title="Income" rows={d.income} total={d.total_income} />
        <Section title="Expenses" rows={d.expenses} total={d.total_expenses} />
        <tr><td><strong>{Number(d.net_income) >= 0 ? "Net profit" : "Net loss"}</strong></td><td style={{ textAlign: "right" }}><strong>{money(d.net_income)}</strong></td></tr></tbody></table>}
    </>
  );
}

function BalanceSheet({ company }: { company: number }) {
  const [asOf, setAsOf] = useState(today()); const [d, setD] = useState<Balance | null>(null); const [msg, setMsg] = useState("");
  async function run(e: FormEvent) { e.preventDefault(); setMsg(""); try { setD(await api<Balance>(`/accounting/statements/balance-sheet/?company=${company}&as_of=${asOf}`)); } catch (x) { setMsg(errorText(x)); } }
  return (
    <>
      <form onSubmit={run} aria-label="Balance sheet date" style={{ display: "flex", gap: 8, alignItems: "end" }}>
        <div><label htmlFor="bs-date">As at</label><input id="bs-date" type="date" required value={asOf} onChange={(e) => setAsOf(e.target.value)} /></div>
        <button type="submit">Show</button>
      </form>
      {msg && <p role="alert" className="error">{msg}</p>}
      {d && <>
        {!d.balanced && <p role="alert" className="error">The balance sheet does not balance. Tell the accountant before using it.</p>}
        <table aria-label="Balance sheet"><tbody>
          <Section title="Assets" rows={d.assets} total={d.total_assets} />
          <Section title="Liabilities" rows={d.liabilities} total={d.total_liabilities} />
          <Section title="Equity" rows={[...d.equity, ...(Number(d.current_earnings) !== 0 ? [{ code: "", name: "Current earnings (not yet closed)", amount: d.current_earnings }] : [])]} total={d.total_equity} /></tbody></table></>}
    </>
  );
}

function YearEnd({ company }: { company: number }) {
  const { can } = useAuth();
  const accts = useList<Acct>(`/accounting/accounts/?company=${company}`);
  const [start, setStart] = useState(""); const [end, setEnd] = useState(""); const [ra, setRa] = useState(""); const [msg, setMsg] = useState(""); const [done, setDone] = useState(false);
  async function run(e: FormEvent) {
    e.preventDefault(); setMsg(""); setDone(false);
    if (!window.confirm(`Close the year ${start} to ${end}? Income and expenses are moved to retained earnings by one journal entry dated ${end}.`)) return;
    try { await api("/accounting/year-end-close/", { method: "POST", json: { company, start_date: start, end_date: end, retained_earnings: Number(ra) } }); setDone(true); } catch (x) { setMsg(errorText(x)); }
  }
  if (!can("accounting.period.manage")) return <p className="muted">You do not have permission to close a year.</p>;
  return (
    <form className="card" onSubmit={run} aria-label="Year-end close">
      <h2>Close the year</h2>
      <p className="muted">Moves the year&apos;s income and expenses into retained earnings with one journal entry on the last day. The period holding that date must be open. It can be undone by reversing the entry. The income statement still shows a closed year&apos;s profit.</p>
      <div className="grid">
        <div><label htmlFor="ye-start">Year starts *</label><input id="ye-start" type="date" required value={start} onChange={(e) => setStart(e.target.value)} /></div>
        <div><label htmlFor="ye-end">Year ends *</label><input id="ye-end" type="date" required value={end} onChange={(e) => setEnd(e.target.value)} /></div>
        <div><label htmlFor="ye-ra">Retained earnings account *</label><select id="ye-ra" required value={ra} onChange={(e) => setRa(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.type === "equity" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
      </div>
      {msg && <p role="alert" className="error">{msg}</p>}{done && <p role="status">The year is closed.</p>}
      <p><button type="submit" disabled={!ra}>Close the year</button></p>
    </form>
  );
}

export function FinancialStatementsPage() {
  const { companyId } = useAuth();
  const [tab, setTab] = useState<"periods" | "income" | "balance" | "year">("periods");
  useEffect(() => { document.title = "Period close and statements"; }, []);
  const tabs: [typeof tab, string][] = [["periods", "Period close"], ["income", "Income statement"], ["balance", "Balance sheet"], ["year", "Year-end close"]];
  return (
    <>
      <h1>Period close and statements</h1>
      <p role="tablist" style={{ display: "flex", gap: 8 }}>{tabs.map(([k, t]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "" : "secondary"} onClick={() => setTab(k)}>{t}</button>)}</p>
      {companyId == null ? <p className="muted">Choose a company first.</p> : tab === "periods" ? <Periods /> : tab === "income" ? <IncomeStatement company={companyId} /> : tab === "balance" ? <BalanceSheet company={companyId} /> : <YearEnd company={companyId} />}
    </>
  );
}
