import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { money } from "../lib/format";
import { useList } from "../components/useList";
import { parseStatement } from "../lib/bankParse";

const uuid = () => crypto.randomUUID();
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
interface Line { id: number; line_no: number; txn_date: string; description: string; reference: string; amount: string; matched_journal_line: number | null }
interface Statement { id: number; company: number; account: number; account_code: string; account_name: string; reference: string; period_start: string; period_end: string; opening_balance: string; closing_balance: string; status: string; lines_total: number; lines_matched: number; lines: Line[] }
interface Summary { cleared_book_balance: string; book_balance: string; difference: string; outstanding_total: string; lines_unmatched: number; outstanding_in_books: { journal_line: number; date: string; reference: string; description: string; amount: string }[] }
interface Cand { journal_line: number; date: string; reference: string; description: string; amount: string }

function NewStatement({ company, onDone, onCancel }: { company: number; onDone: () => Promise<void>; onCancel: () => void }) {
  const accts = useList<Acct>(`/accounting/accounts/?company=${company}`);
  const [account, setAccount] = useState(""); const [ref, setRef] = useState(""); const [start, setStart] = useState(""); const [end, setEnd] = useState("");
  const [opening, setOpening] = useState("0"); const [closing, setClosing] = useState(""); const [text, setText] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(uuid);
  async function submit(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const p = parseStatement(text);
    if (p.error) { setMsg(p.error); return; }
    setBusy(true);
    try { await api("/accounting/bank-statements/", { method: "POST", json: { company, account: Number(account), reference: ref, period_start: start, period_end: end, opening_balance: opening, closing_balance: closing, client_key: key, lines: p.lines } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={submit} aria-label="New bank statement" style={{ marginBottom: 16 }}>
      <h2>Enter a bank statement</h2>
      <p className="muted">One bank account, one period. The lines must add up to the closing balance less the opening balance. Statements go in order, and the opening balance must equal the last closing balance.</p>
      <div className="grid">
        <div><label htmlFor="b-acct">Bank account *</label><select id="b-acct" required value={account} onChange={(e) => setAccount(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.type === "asset" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
        <div><label htmlFor="b-ref">Reference *</label><input id="b-ref" required maxLength={100} value={ref} placeholder="GTB November" onChange={(e) => setRef(e.target.value)} /></div>
        <div><label htmlFor="b-start">From *</label><input id="b-start" type="date" required value={start} onChange={(e) => setStart(e.target.value)} /></div>
        <div><label htmlFor="b-end">To *</label><input id="b-end" type="date" required value={end} onChange={(e) => setEnd(e.target.value)} /></div>
        <div><label htmlFor="b-open">Opening balance *</label><input id="b-open" required inputMode="decimal" value={opening} onChange={(e) => setOpening(e.target.value)} /></div>
        <div><label htmlFor="b-close">Closing balance *</label><input id="b-close" required inputMode="decimal" value={closing} onChange={(e) => setClosing(e.target.value)} /></div>
      </div>
      <label htmlFor="b-lines">Statement lines *</label>
      <textarea id="b-lines" rows={7} required value={text} placeholder={"2026-11-05, Transfer from Ada Stores, 100000\n2026-11-28, SMS alert charge, -25"} onChange={(e) => setText(e.target.value)} style={{ width: "100%" }} />
      <p className="muted">One row per line: date, description, amount. Money out has a minus sign. Do not put commas inside amounts.</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy || !account}>Save statement</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function Reconcile({ id, onBack }: { id: number; onBack: () => Promise<void> }) {
  const { can } = useAuth();
  const [st, setSt] = useState<Statement | null>(null); const [sum, setSum] = useState<Summary | null>(null); const [msg, setMsg] = useState("");
  const [find, setFind] = useState<{ line: Line; cands: Cand[] } | null>(null); const [booking, setBooking] = useState<Line | null>(null);
  const [counter, setCounter] = useState(""); const [memo, setMemo] = useState("");
  const accts = useList<Acct>(st ? `/accounting/accounts/?company=${st.company}` : "/accounting/accounts/?company=0");
  const load = useCallback(async () => {
    const [a, b] = await Promise.all([api<Statement>(`/accounting/bank-statements/${id}/`), api<Summary>(`/accounting/bank-statements/${id}/summary/`)]);
    setSt(a); setSum(b);
  }, [id]);
  useEffect(() => { load().catch((x) => setMsg(errorText(x))); }, [load]);
  const post = async (verb: string, json?: object) => { setMsg(""); try { await api(`/accounting/bank-statements/${id}/${verb}/`, { method: "POST", json: json ?? {} }); setFind(null); setBooking(null); await load(); } catch (x) { setMsg(errorText(x)); } };
  async function openFind(line: Line) { setMsg(""); setBooking(null); try { setFind({ line, cands: await api<Cand[]>(`/accounting/bank-statements/${id}/candidates/?line=${line.id}`) }); } catch (x) { setMsg(errorText(x)); } }
  if (!st) return <p>{msg || "Loading…"}</p>;
  const manage = can("accounting.bank.reconcile") && st.status === "open";
  return (
    <>
      <p><button className="secondary" onClick={() => void onBack()}>Back to statements</button></p>
      <h1>{st.reference}</h1>
      <p className="muted">{st.account_code} {st.account_name}, {st.period_start} to {st.period_end}. Opening {money(st.opening_balance)}, closing {money(st.closing_balance)}. {st.status === "reconciled" ? "Reconciled." : `${st.lines_matched} of ${st.lines_total} lines matched.`}</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {sum && st.status === "open" && (
        <div className="card" aria-label="Reconciliation check" style={{ marginBottom: 16 }}>
          <p>Books (cleared): <strong>{money(sum.cleared_book_balance)}</strong> · Bank closing: <strong>{money(st.closing_balance)}</strong> · Difference: <strong>{money(sum.difference)}</strong></p>
          <p className="muted">In the books but not at the bank yet: {money(sum.outstanding_total)} ({sum.outstanding_in_books.length} items).</p>
          {manage && <p style={{ display: "flex", gap: 8 }}><button className="secondary" onClick={() => void post("auto-match", { days: 7 })}>Auto-match obvious ones</button>
            <button onClick={() => void post("finish")}>Finish reconciliation</button></p>}
        </div>)}
      <table>
        <thead><tr><th>Date</th><th>Description</th><th>Amount</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{st.lines.map((l) => (
          <tr key={l.id}><td>{l.txn_date}</td><td>{l.description}</td><td>{money(l.amount)}</td><td>{l.matched_journal_line ? <span className="badge approved">Matched</span> : <span className="badge pending">To match</span>}</td>
            <td>{manage && (l.matched_journal_line
              ? <button className="secondary" aria-label={`Unmatch line ${l.line_no}`} onClick={() => void post("unmatch", { line: l.id })}>Unmatch</button>
              : <><button className="secondary" aria-label={`Find match for line ${l.line_no}`} onClick={() => void openFind(l)}>Find match</button>{" "}
                <button className="secondary" aria-label={`Book line ${l.line_no}`} onClick={() => { setFind(null); setBooking(l); setMemo(l.description); }}>Book it</button></>)}</td></tr>))}</tbody>
      </table>
      {find && (
        <div className="card" aria-label="Matching ledger lines" style={{ marginTop: 16 }}>
          <h2>Ledger lines for {money(find.line.amount)}</h2>
          {find.cands.length === 0 ? <p className="muted">The books have no unmatched line with exactly this amount. If the bank charged or paid something not yet recorded, use Book it.</p>
            : <table><thead><tr><th>Date</th><th>Entry</th><th>Description</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{find.cands.map((c) => <tr key={c.journal_line}><td>{c.date}</td><td>{c.reference}</td><td>{c.description}</td><td><button aria-label={`Match to ${c.reference}`} onClick={() => void post("match", { line: find.line.id, journal_line: c.journal_line })}>Match</button></td></tr>)}</tbody></table>}
        </div>)}
      {booking && (
        <form className="card" aria-label="Book statement line" style={{ marginTop: 16 }} onSubmit={(e) => { e.preventDefault(); void post("book", { line: booking.id, account: Number(counter), memo }); }}>
          <h2>Book {money(booking.amount)} from the statement</h2>
          <p className="muted">This posts a journal entry on the bank account against the account you choose (for example bank charges or interest income) and matches it.</p>
          <div className="grid">
            <div><label htmlFor="k-acct">Other account *</label><select id="k-acct" required value={counter} onChange={(e) => setCounter(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.is_postable && a.is_active && a.id !== st.account).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
            <div><label htmlFor="k-memo">Memo</label><input id="k-memo" value={memo} maxLength={200} onChange={(e) => setMemo(e.target.value)} /></div>
          </div>
          <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={!counter}>Post and match</button><button type="button" className="secondary" onClick={() => setBooking(null)}>Cancel</button></p>
        </form>)}
    </>
  );
}

export function BankReconciliationPage() {
  const { can, companyId } = useAuth();
  const { rows, error, loading, reload } = useList<Statement>(companyId ? `/accounting/bank-statements/?company=${companyId}` : "/accounting/bank-statements/");
  const [view, setView] = useState<"" | "new" | number>("");
  const back = async () => { setView(""); await reload(); };
  if (typeof view === "number") return <Reconcile id={view} onBack={back} />;
  return (
    <>
      <h1>Bank reconciliation</h1>
      {error && <p className="error">{error}</p>}
      {view === "new" && companyId != null && <NewStatement company={companyId} onDone={back} onCancel={() => setView("")} />}
      {can("accounting.bank.reconcile") && view === "" && <p><button onClick={() => setView("new")}>Enter a statement</button></p>}
      <table>
        <thead><tr><th>Statement</th><th>Account</th><th>Period</th><th>Closing</th><th>Matched</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.id}><td>{s.reference}</td><td>{s.account_code} {s.account_name}</td><td>{s.period_start} to {s.period_end}</td><td>{money(s.closing_balance)}</td><td>{s.lines_matched}/{s.lines_total}</td>
              <td><span className={`badge ${s.status === "reconciled" ? "approved" : "pending"}`}>{s.status === "reconciled" ? "Reconciled" : "Open"}</span></td>
              <td><button className="secondary" aria-label={`Open ${s.reference}`} onClick={() => setView(s.id)}>{s.status === "open" && can("accounting.bank.reconcile") ? "Reconcile" : "View"}</button></td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={7} className="muted">No bank statements yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
