import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";

interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
interface Period { id: number; name: string; start_date: string; end_date: string; status: string }
const today = () => new Date().toISOString().slice(0, 10);
const uuid = () => crypto.randomUUID();
const co = (id: number | null) => `?company=${id ?? 0}`;

function useAccounts() {
  const { companyId } = useAuth();
  const a = useList<Acct>(`/accounting/accounts/?company=${companyId ?? 0}`);
  const pick = (type: string) => (a.rows ?? []).filter((x) => x.type === type && x.is_postable && x.is_active);
  return { pick, all: a.rows ?? [] };
}
function Opts({ rows }: { rows: Acct[] }) { return <>{rows.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</>; }

/* ---------- tax rule sets ---------- */
interface Rule { id: number; kind: string; name: string; rate_percent: string; effective_from: string; source_note: string; status: string; created_by: number }

export function TaxRulesPage() {
  const { can, companyId, me } = useAuth();
  const manage = can("accounting.taxrule.manage"), reviewer = can("accounting.taxrule.review");
  const rules = useList<Rule>(`/accounting/tax-rules/${co(companyId)}`);
  const acc = useAccounts();
  const [f, setF] = useState({ kind: "wht", name: "", rate_percent: "", effective_from: today(), source_note: "", account: "" }); const [msg, setMsg] = useState("");
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/accounting/tax-rules/", { method: "POST", json: { company: companyId, ...f, account: f.account ? Number(f.account) : null } }); setF({ ...f, name: "", rate_percent: "", source_note: "" }); await rules.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function review(r: Rule) { setMsg(""); try { await api(`/accounting/tax-rules/${r.id}/review/`, { method: "POST", json: {} }); await rules.reload(); } catch (x) { setMsg(errorText(x)); } }
  return (
    <>
      <h1>Tax rules</h1>
      <p className="muted">Every rate is typed in here from your accountant, with the date it starts and where it came from. A different person reviews it before anything can use it. A reviewed rule is never edited: to change a rate, add a new version with a later start date, so earlier months keep the rate they used.</p>
      {rules.error && <p className="error">{rules.error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={add} aria-label="New tax rule" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="t-k">Kind *</label><select id="t-k" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="wht">Withholding tax</option><option value="vat">VAT</option><option value="income_tax">Income tax</option><option value="other">Other</option></select></div>
            <div><label htmlFor="t-n">Name *</label><input id="t-n" required maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="t-r">Rate, percent *</label><input id="t-r" required inputMode="decimal" value={f.rate_percent} onChange={(e) => setF({ ...f, rate_percent: e.target.value })} /></div>
            <div><label htmlFor="t-d">Starts on *</label><input id="t-d" type="date" required value={f.effective_from} onChange={(e) => setF({ ...f, effective_from: e.target.value })} /></div>
            <div><label htmlFor="t-s">Where this rate came from *</label><input id="t-s" required maxLength={500} value={f.source_note} onChange={(e) => setF({ ...f, source_note: e.target.value })} /></div>
            <div><label htmlFor="t-a">Tax account (liability)</label><select id="t-a" value={f.account} onChange={(e) => setF({ ...f, account: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("liability")} /></select></div>
          </div>
          <p><button>Save as draft</button></p>
        </form>)}
      <table>
        <thead><tr><th>Rule</th><th>Kind</th><th>Rate</th><th>From</th><th>Source</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rules.rows.map((r) => (
            <tr key={r.id}><td>{r.name}</td><td>{label(r.kind)}</td><td>{trimDecimal(r.rate_percent)}%</td><td>{r.effective_from}</td><td>{r.source_note}</td>
              <td><span className={`badge ${r.status === "reviewed" ? "approved" : "pending"}`}>{r.status === "reviewed" ? "Reviewed" : "Draft"}</span></td>
              <td>{reviewer && r.status === "draft" && r.created_by !== me?.id && <button aria-label={`Review ${r.name} from ${r.effective_from}`} onClick={() => void review(r)}>Review</button>}
                {r.status === "draft" && r.created_by === me?.id && <span className="muted">Waiting for someone else</span>}</td></tr>))}
          {!rules.loading && rules.rows.length === 0 && !rules.error && <tr><td colSpan={7} className="muted">No rules yet. Withholding tax cannot be taken on an expense until a reviewed rule is in force.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- expenses ---------- */
interface Exp { id: number; reference: string; expense_date: string; payee: string; account_code: string; amount: string; wht_amount: string; receipt_ref: string; no_receipt_reason: string; status: string; note: string }
interface Fund { id: number; name: string; float_amount: string; balance: string; custodian_name: string }
const EXP: Record<string, [string, string]> = { draft: ["Draft", ""], pending_approval: ["Waiting for approval", "pending"], approved: ["Approved", "approved"], posted: ["Posted", "approved"], rejected: ["Refused", "cancelled"], cancelled: ["Cancelled", "cancelled"] };

export function ExpensesPage() {
  const { can, companyId } = useAuth();
  const create = can("accounting.expense.create"), post = can("accounting.expense.post");
  const ex = useList<Exp>(`/accounting/expenses/${co(companyId)}`);
  const funds = useList<Fund>(`/accounting/petty-funds/${co(companyId)}`);
  const rules = useList<Rule>(can("accounting.taxrule.view") ? `/accounting/tax-rules/${co(companyId)}` : "/accounting/tax-rules/?company=0");
  const acc = useAccounts();
  const [f, setF] = useState({ expense_date: today(), payee: "", description: "", account: "", amount: "", source: "", receipt_ref: "", no_receipt_reason: "", wht_rule: "" }); const [msg, setMsg] = useState("");
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg("");
    const fund = f.source.startsWith("f") ? Number(f.source.slice(1)) : null;
    try {
      await api("/accounting/expenses/", { method: "POST", json: { company: companyId, expense_date: f.expense_date, payee: f.payee, description: f.description, account: Number(f.account), amount: f.amount,
        pay_from: f.source.startsWith("a") ? Number(f.source.slice(1)) : null, petty_fund: fund, receipt_ref: f.receipt_ref, no_receipt_reason: f.no_receipt_reason, wht_rule: f.wht_rule ? Number(f.wht_rule) : null } });
      setF({ ...f, payee: "", description: "", amount: "", receipt_ref: "", no_receipt_reason: "" }); await ex.reload();
    } catch (x) { setMsg(errorText(x)); }
  }
  async function act(e: Exp, a: string, json: object = {}) { setMsg(""); try { await api(`/accounting/expenses/${e.id}/${a}/`, { method: "POST", json }); await ex.reload(); await funds.reload(); } catch (x) { setMsg(errorText(x)); } }
  function cancel(e: Exp) { const reason = window.prompt(`Why is ${e.reference} being cancelled?`); if (reason?.trim()) void act(e, "cancel", { reason: reason.trim() }); }
  return (
    <>
      <h1>Expenses</h1>
      <p className="muted">Enter what was spent with the receipt number, or say why there is none. A different person approves it, then it is posted. Withholding tax is taken only from a reviewed rule.</p>
      {ex.error && <p className="error">{ex.error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {create && (
        <form className="card" onSubmit={add} aria-label="New expense" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="x-d">Date *</label><input id="x-d" type="date" required value={f.expense_date} onChange={(e) => setF({ ...f, expense_date: e.target.value })} /></div>
            <div><label htmlFor="x-p">Paid to *</label><input id="x-p" required maxLength={200} value={f.payee} onChange={(e) => setF({ ...f, payee: e.target.value })} /></div>
            <div><label htmlFor="x-a">Expense account *</label><select id="x-a" required value={f.account} onChange={(e) => setF({ ...f, account: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("expense")} /></select></div>
            <div><label htmlFor="x-m">Amount *</label><input id="x-m" required inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></div>
            <div><label htmlFor="x-s">Paid from *</label><select id="x-s" required value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })}><option value="">Select…</option>
              <optgroup label="Bank or cash">{acc.pick("asset").map((a) => <option key={a.id} value={`a${a.id}`}>{a.code} {a.name}</option>)}</optgroup>
              <optgroup label="Petty cash">{funds.rows.map((x) => <option key={x.id} value={`f${x.id}`}>{x.name} (holds {money(x.balance)})</option>)}</optgroup></select></div>
            <div><label htmlFor="x-r">Receipt number</label><input id="x-r" maxLength={100} value={f.receipt_ref} onChange={(e) => setF({ ...f, receipt_ref: e.target.value })} /></div>
            <div><label htmlFor="x-n">Why no receipt</label><input id="x-n" maxLength={300} value={f.no_receipt_reason} onChange={(e) => setF({ ...f, no_receipt_reason: e.target.value })} /></div>
            <div><label htmlFor="x-w">Withholding tax rule</label><select id="x-w" value={f.wht_rule} onChange={(e) => setF({ ...f, wht_rule: e.target.value })}><option value="">None</option>{rules.rows.filter((r) => r.kind === "wht").map((r) => <option key={r.id} value={r.id}>{r.name} from {r.effective_from}{r.status === "reviewed" ? "" : " (not reviewed)"}</option>)}</select></div>
          </div>
          <p><button>Save expense</button></p>
        </form>)}
      <table>
        <thead><tr><th>Ref</th><th>Date</th><th>Paid to</th><th>Account</th><th>Amount</th><th>Receipt</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {ex.rows.map((e) => { const [t, c] = EXP[e.status] ?? [label(e.status), ""]; return (
            <tr key={e.id}><td>{e.reference}</td><td>{e.expense_date}</td><td>{e.payee}</td><td>{e.account_code}</td><td>{money(e.amount)}{Number(e.wht_amount) > 0 && <span className="muted"> (tax withheld {money(e.wht_amount)})</span>}</td>
              <td>{e.receipt_ref || <span className="muted">None: {e.no_receipt_reason}</span>}</td><td><span className={`badge ${c}`}>{t}</span></td>
              <td>{create && e.status === "draft" && <button aria-label={`Send ${e.reference} for approval`} onClick={() => void act(e, "submit")}>Send for approval</button>}{" "}
                {post && e.status === "approved" && <button aria-label={`Post ${e.reference}`} onClick={() => void act(e, "post")}>Post</button>}{" "}
                {create && ["draft", "rejected"].includes(e.status) && <button className="secondary" aria-label={`Cancel ${e.reference}`} onClick={() => cancel(e)}>Cancel</button>}</td></tr>); })}
          {!ex.loading && ex.rows.length === 0 && !ex.error && <tr><td colSpan={8} className="muted">No expenses yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- petty cash ---------- */
export function PettyCashPage() {
  const { can, companyId, me } = useAuth();
  const manage = can("accounting.pettycash.manage");
  const funds = useList<Fund & { account: number }>(`/accounting/petty-funds/${co(companyId)}`);
  const acc = useAccounts();
  const [f, setF] = useState({ name: "", account: "", float_amount: "" }); const [src, setSrc] = useState<Record<number, string>>({}); const [msg, setMsg] = useState("");
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/accounting/petty-funds/", { method: "POST", json: { company: companyId, name: f.name, account: Number(f.account), custodian: me?.id, float_amount: f.float_amount } }); setF({ name: "", account: "", float_amount: "" }); await funds.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function top(x: Fund) {
    setMsg("");
    try { await api(`/accounting/petty-funds/${x.id}/replenish/`, { method: "POST", json: { from_account: Number(src[x.id]), entry_date: today() } }); await funds.reload(); }
    catch (e) { setMsg(errorText(e)); }
  }
  return (
    <>
      <h1>Petty cash</h1>
      <p className="muted">A fund has a float and its own account. Spending comes out of it through approved expenses. Topping up puts back exactly what is missing, worked out from the books.</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={add} aria-label="New petty cash fund" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="p-n">Fund name *</label><input id="p-n" required maxLength={100} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="p-a">Its own asset account *</label><select id="p-a" required value={f.account} onChange={(e) => setF({ ...f, account: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("asset")} /></select></div>
            <div><label htmlFor="p-f">Float *</label><input id="p-f" required inputMode="decimal" value={f.float_amount} onChange={(e) => setF({ ...f, float_amount: e.target.value })} /></div>
          </div>
          <p>You become the custodian. <button>Add fund</button></p>
        </form>)}
      <table>
        <thead><tr><th>Fund</th><th>Custodian</th><th>Float</th><th>Holds now</th><th>Top up from</th></tr></thead>
        <tbody>
          {funds.rows.map((x) => (
            <tr key={x.id}><td>{x.name}</td><td>{x.custodian_name}</td><td>{money(x.float_amount)}</td><td>{money(x.balance)}</td>
              <td>{manage && <><select aria-label={`Top up ${x.name} from`} value={src[x.id] ?? ""} onChange={(e) => setSrc({ ...src, [x.id]: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("asset").filter((a) => a.id !== (x as { account: number }).account)} /></select>{" "}
                <button aria-label={`Top up ${x.name}`} disabled={!src[x.id]} onClick={() => void top(x)}>Top up to float</button></>}</td></tr>))}
          {!funds.loading && funds.rows.length === 0 && <tr><td colSpan={5} className="muted">No petty cash funds.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- fixed assets ---------- */
interface Asset { id: number; code: string; name: string; cost: string; salvage_value: string; life_months: number; in_service_date: string; accumulated: string; book_value: string; monthly: string; status: string; created_by: number }
interface Run { id: number; period_name: string; total: string }

export function FixedAssetsPage() {
  const { can, companyId, me } = useAuth();
  const manage = can("accounting.asset.manage"), reviewer = can("accounting.asset.review"), dep = can("accounting.asset.depreciate");
  const list = useList<Asset>(`/accounting/assets/${co(companyId)}`);
  const runs = useList<Run>(`/accounting/depreciation/${co(companyId)}`);
  const periods = useList<Period>(`/accounting/periods/?company=${companyId ?? 0}`);
  const acc = useAccounts();
  const [f, setF] = useState({ code: "", name: "", cost: "", salvage_value: "0", life_months: "", in_service_date: today(), asset_account: "", accumulated_account: "", expense_account: "" });
  const [per, setPer] = useState(""); const [msg, setMsg] = useState("");
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/accounting/assets/", { method: "POST", json: { company: companyId, ...f, life_months: Number(f.life_months), asset_account: Number(f.asset_account), accumulated_account: Number(f.accumulated_account), expense_account: Number(f.expense_account) } }); setF({ ...f, code: "", name: "", cost: "", life_months: "" }); await list.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function review(a: Asset) { setMsg(""); try { await api(`/accounting/assets/${a.id}/review/`, { method: "POST", json: {} }); await list.reload(); } catch (x) { setMsg(errorText(x)); } }
  function retire(a: Asset) { const reason = window.prompt(`Why is ${a.name} being retired? It stops depreciating.`); if (!reason?.trim()) return; setMsg(""); void api(`/accounting/assets/${a.id}/retire/`, { method: "POST", json: { on: today(), reason: reason.trim() } }).then(() => list.reload()).catch((x) => setMsg(errorText(x))); }
  async function run(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/accounting/depreciation/", { method: "POST", json: { company: companyId, period: Number(per) } }); await runs.reload(); await list.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Fixed assets</h1>
      <p className="muted">Straight line, over the life in months you type for each asset. A different person reviews an asset before it starts to depreciate. Each month is one run, one balanced journal, and a closed period refuses it.</p>
      {list.error && <p className="error">{list.error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={add} aria-label="New asset" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="a-c">Code *</label><input id="a-c" required maxLength={40} value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></div>
            <div><label htmlFor="a-n">Name *</label><input id="a-n" required maxLength={200} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="a-k">Cost *</label><input id="a-k" required inputMode="decimal" value={f.cost} onChange={(e) => setF({ ...f, cost: e.target.value })} /></div>
            <div><label htmlFor="a-v">Salvage value</label><input id="a-v" inputMode="decimal" value={f.salvage_value} onChange={(e) => setF({ ...f, salvage_value: e.target.value })} /></div>
            <div><label htmlFor="a-l">Life in months *</label><input id="a-l" required inputMode="numeric" value={f.life_months} onChange={(e) => setF({ ...f, life_months: e.target.value })} /></div>
            <div><label htmlFor="a-d">In service from *</label><input id="a-d" type="date" required value={f.in_service_date} onChange={(e) => setF({ ...f, in_service_date: e.target.value })} /></div>
            <div><label htmlFor="a-1">Asset account *</label><select id="a-1" required value={f.asset_account} onChange={(e) => setF({ ...f, asset_account: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("asset")} /></select></div>
            <div><label htmlFor="a-2">Accumulated depreciation account *</label><select id="a-2" required value={f.accumulated_account} onChange={(e) => setF({ ...f, accumulated_account: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("asset")} /></select></div>
            <div><label htmlFor="a-3">Depreciation expense account *</label><select id="a-3" required value={f.expense_account} onChange={(e) => setF({ ...f, expense_account: e.target.value })}><option value="">Select…</option><Opts rows={acc.pick("expense")} /></select></div>
          </div>
          <p><button>Save as draft</button></p>
        </form>)}
      <table>
        <thead><tr><th>Asset</th><th>Cost</th><th>Life</th><th>Per month</th><th>Depreciated</th><th>Book value</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {list.rows.map((a) => (
            <tr key={a.id}><td>{a.code} {a.name}</td><td>{money(a.cost)}</td><td>{a.life_months} months</td><td>{money(a.monthly)}</td><td>{money(a.accumulated)}</td><td>{money(a.book_value)}</td>
              <td><span className={`badge ${a.status === "active" ? "approved" : a.status === "draft" ? "pending" : "cancelled"}`}>{a.status === "active" ? "Depreciating" : a.status === "draft" ? "Draft" : "Retired"}</span></td>
              <td>{reviewer && a.status === "draft" && a.created_by !== me?.id && <button aria-label={`Review ${a.code}`} onClick={() => void review(a)}>Review</button>}{" "}
                {manage && a.status !== "retired" && <button className="secondary" aria-label={`Retire ${a.code}`} onClick={() => retire(a)}>Retire</button>}</td></tr>))}
          {!list.loading && list.rows.length === 0 && !list.error && <tr><td colSpan={8} className="muted">No fixed assets yet.</td></tr>}
        </tbody>
      </table>
      <h2 style={{ marginTop: 24 }}>Monthly depreciation</h2>
      {dep && (
        <form className="card" onSubmit={run} aria-label="Run depreciation" style={{ marginBottom: 16 }}>
          <label htmlFor="r-p">Period *</label>
          <select id="r-p" required value={per} onChange={(e) => setPer(e.target.value)}><option value="">Select…</option>{periods.rows.filter((p) => p.status === "open").map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
          <p><button disabled={!per}>Run depreciation</button></p>
        </form>)}
      <table>
        <thead><tr><th>Period</th><th>Total</th></tr></thead>
        <tbody>{runs.rows.map((r) => <tr key={r.id}><td>{r.period_name}</td><td>{money(r.total)}</td></tr>)}
          {!runs.loading && runs.rows.length === 0 && <tr><td colSpan={2} className="muted">No depreciation runs yet.</td></tr>}</tbody>
      </table>
    </>
  );
}

/* ---------- budgets ---------- */
interface Bud { id: number; name: string; start_date: string; end_date: string; status: string; created_by: number }
interface BLine { account: number; account_code: string; account_name: string; type: string; period_name: string; budget: string; actual: string; variance: string }
interface BReport { lines: BLine[]; totals: Record<string, { budget: string; actual: string }> }

export function BudgetsPage() {
  const { can, companyId, me } = useAuth();
  const manage = can("accounting.budget.manage"), reviewer = can("accounting.budget.review");
  const list = useList<Bud>(`/accounting/budgets/${co(companyId)}`);
  const periods = useList<Period>(`/accounting/periods/?company=${companyId ?? 0}`);
  const acc = useAccounts();
  const [f, setF] = useState({ name: "", start_date: today(), end_date: today() }); const [open, setOpen] = useState<Bud | null>(null); const [rep, setRep] = useState<BReport | null>(null);
  const [draft, setDraft] = useState<{ account: string; period: string; amount: string }[]>([]); const [msg, setMsg] = useState("");
  async function add(e: FormEvent) { e.preventDefault(); setMsg(""); try { await api("/accounting/budgets/", { method: "POST", json: { company: companyId, ...f } }); setF({ ...f, name: "" }); await list.reload(); } catch (x) { setMsg(errorText(x)); } }
  async function show(b: Bud) { setMsg(""); setOpen(b); try { const r = await api<BReport>(`/accounting/budgets/${b.id}/`); setRep(r); setDraft(r.lines.map((l) => ({ account: String(l.account), period: String(periods.rows.find((p) => p.name === l.period_name)?.id ?? ""), amount: l.budget }))); } catch (x) { setMsg(errorText(x)); } }
  async function save() {
    if (!open) return; setMsg("");
    try { await api(`/accounting/budgets/${open.id}/`, { method: "PUT", json: { lines: draft.filter((d) => d.account && d.period).map((d) => ({ account: Number(d.account), period: Number(d.period), amount: d.amount || "0" })) } }); await show(open); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function approve(b: Bud) { setMsg(""); try { await api(`/accounting/budgets/${b.id}/`, { method: "POST", json: {} }); await list.reload(); if (open?.id === b.id) setOpen({ ...b, status: "approved" }); } catch (x) { setMsg(errorText(x)); } }
  const range = open ? periods.rows.filter((p) => p.start_date >= open.start_date && p.end_date <= open.end_date) : [];
  return (
    <>
      <h1>Budgets</h1>
      <p className="muted">A budget gives an amount for an income or expense account in a period. A different person approves it, and then it is locked. Actual comes only from posted journals.</p>
      {list.error && <p className="error">{list.error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={add} aria-label="New budget" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="b-n">Name *</label><input id="b-n" required maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="b-s">From *</label><input id="b-s" type="date" required value={f.start_date} onChange={(e) => setF({ ...f, start_date: e.target.value })} /></div>
            <div><label htmlFor="b-e">To *</label><input id="b-e" type="date" required value={f.end_date} onChange={(e) => setF({ ...f, end_date: e.target.value })} /></div>
          </div>
          <p><button>Add budget</button></p>
        </form>)}
      <table>
        <thead><tr><th>Budget</th><th>From</th><th>To</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {list.rows.map((b) => (
            <tr key={b.id}><td>{b.name}</td><td>{b.start_date}</td><td>{b.end_date}</td><td><span className={`badge ${b.status === "approved" ? "approved" : "pending"}`}>{b.status === "approved" ? "Approved" : "Draft"}</span></td>
              <td><button className="secondary" aria-label={`Open ${b.name}`} onClick={() => void show(b)}>Open</button>{" "}
                {reviewer && b.status === "draft" && b.created_by !== me?.id && <button aria-label={`Approve ${b.name}`} onClick={() => void approve(b)}>Approve</button>}</td></tr>))}
          {!list.loading && list.rows.length === 0 && !list.error && <tr><td colSpan={5} className="muted">No budgets yet.</td></tr>}
        </tbody>
      </table>
      {open && rep && (
        <div className="card" aria-label={`Budget ${open.name}`} style={{ marginTop: 16 }}>
          <h2>{open.name}: budget against actual</h2>
          <table>
            <thead><tr><th>Account</th><th>Period</th><th>Budget</th><th>Actual</th><th>Over (+) or under (−)</th></tr></thead>
            <tbody>{rep.lines.map((l, i) => <tr key={i}><td>{l.account_code} {l.account_name}</td><td>{l.period_name}</td><td>{money(l.budget)}</td><td>{money(l.actual)}</td><td>{money(l.variance)}</td></tr>)}
              {rep.lines.length === 0 && <tr><td colSpan={5} className="muted">No lines yet.</td></tr>}</tbody>
          </table>
          <p className="muted">Income: budget {money(rep.totals.income.budget)}, actual {money(rep.totals.income.actual)}. Expense: budget {money(rep.totals.expense.budget)}, actual {money(rep.totals.expense.actual)}.</p>
          {manage && open.status === "draft" && (
            <>
              <h3>Lines</h3>
              {draft.map((d, i) => (
                <div key={i} className="grid">
                  <select aria-label={`Line ${i + 1} account`} value={d.account} onChange={(e) => setDraft(draft.map((x, j) => (j === i ? { ...x, account: e.target.value } : x)))}><option value="">Account…</option><Opts rows={[...acc.pick("income"), ...acc.pick("expense")]} /></select>
                  <select aria-label={`Line ${i + 1} period`} value={d.period} onChange={(e) => setDraft(draft.map((x, j) => (j === i ? { ...x, period: e.target.value } : x)))}><option value="">Period…</option>{range.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
                  <input aria-label={`Line ${i + 1} amount`} inputMode="decimal" value={d.amount} onChange={(e) => setDraft(draft.map((x, j) => (j === i ? { ...x, amount: e.target.value } : x)))} />
                </div>))}
              <p style={{ display: "flex", gap: 8 }}><button type="button" className="secondary" onClick={() => setDraft([...draft, { account: "", period: "", amount: "" }])}>Add a line</button><button type="button" onClick={() => void save()}>Save lines</button></p>
            </>)}
        </div>)}
    </>
  );
}

/* ---------- journals: type one in, reverse one ---------- */
interface JLine { account: number; account_code: string; account_name: string; debit: string; credit: string }
interface Entry { id: number; reference: string; entry_date: string; source_type: string; memo: string; total_debit: string; reverses: number | null; reversed_by: number | null; lines: JLine[] }
const cents = (v: string) => Math.round(Number(v || 0) * 10000);

export function JournalsPage() {
  const { can, companyId } = useAuth();
  const post = can("accounting.journal.post"), rev = can("accounting.journal.reverse");
  const list = useList<Entry>(`/accounting/journal/${co(companyId)}`);
  const acc = useAccounts();
  const blank = () => ({ account: "", debit: "", credit: "" });
  const [lines, setLines] = useState([blank(), blank()]); const [date, setDate] = useState(today()); const [memo, setMemo] = useState(""); const [key, setKey] = useState(uuid); const [msg, setMsg] = useState("");
  const dr = lines.reduce((s, l) => s + cents(l.debit), 0), cr = lines.reduce((s, l) => s + cents(l.credit), 0);
  const balanced = dr > 0 && dr === cr;
  const set = (i: number, k: "account" | "debit" | "credit", v: string) => setLines(lines.map((l, j) => (j === i ? { ...l, [k]: v } : l)));
  async function submit(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try {
      await api("/accounting/manual-journal/", { method: "POST", json: { company: companyId, entry_date: date, memo, client_key: key, lines: lines.filter((l) => l.account).map((l) => ({ account: Number(l.account), debit: l.debit || "0", credit: l.credit || "0" })) } });
      setLines([blank(), blank()]); setMemo(""); setKey(uuid()); await list.reload();
    } catch (x) { setMsg(errorText(x)); }
  }
  async function reverse(en: Entry) {
    const reason = window.prompt(`Why is ${en.reference} being reversed? The original stays; an opposite entry is added.`);
    if (!reason?.trim()) return; setMsg("");
    try { await api(`/accounting/journal/${en.id}/reverse/`, { method: "POST", json: { reason: reason.trim() } }); await list.reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Journals</h1>
      <p className="muted">A journal you type in must balance and say why. Entries are never edited or deleted: a mistake is reversed, which adds an opposite entry and leaves the original as it was. A closed period refuses both.</p>
      {list.error && <p className="error">{list.error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {post && (
        <form className="card" onSubmit={submit} aria-label="New journal" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="j-d">Date *</label><input id="j-d" type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></div>
            <div><label htmlFor="j-m">Why *</label><input id="j-m" required maxLength={500} value={memo} onChange={(e) => setMemo(e.target.value)} /></div>
          </div>
          {lines.map((l, i) => (
            <div key={i} className="grid">
              <select aria-label={`Line ${i + 1} account`} value={l.account} onChange={(e) => set(i, "account", e.target.value)}><option value="">Account…</option><Opts rows={acc.all.filter((a) => a.is_postable && a.is_active)} /></select>
              <input aria-label={`Line ${i + 1} debit`} inputMode="decimal" placeholder="Debit" value={l.debit} onChange={(e) => set(i, "debit", e.target.value)} />
              <input aria-label={`Line ${i + 1} credit`} inputMode="decimal" placeholder="Credit" value={l.credit} onChange={(e) => set(i, "credit", e.target.value)} />
            </div>))}
          <p role="status">Debits {money(dr / 10000)} · Credits {money(cr / 10000)} · {balanced ? "Balanced" : "Not balanced yet"}</p>
          <p style={{ display: "flex", gap: 8 }}><button type="button" className="secondary" onClick={() => setLines([...lines, blank()])}>Add a line</button><button disabled={!balanced || !memo.trim()}>Post journal</button></p>
        </form>)}
      <table>
        <thead><tr><th>Entry</th><th>Date</th><th>From</th><th>Memo</th><th>Amount</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {list.rows.map((en) => (
            <tr key={en.id}><td>{en.reference}</td><td>{en.entry_date}</td><td>{label(en.source_type)}</td><td>{en.memo}{en.reversed_by && <span className="muted"> (reversed)</span>}{en.reverses && <span className="muted"> (reverses another entry)</span>}</td><td>{money(en.total_debit)}</td>
              <td>{rev && !en.reversed_by && !en.reverses && <button className="secondary" aria-label={`Reverse ${en.reference}`} onClick={() => void reverse(en)}>Reverse</button>}</td></tr>))}
          {!list.loading && list.rows.length === 0 && !list.error && <tr><td colSpan={6} className="muted">No journal entries yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- accountant review of the chart ---------- */
export function ChartReviewPage() {
  const { can, companyId } = useAuth();
  const manage = can("accounting.account.manage");
  const [cur, setCur] = useState<{ reviewed: boolean; reviewer_name: string; reviewed_on: string | null; note: string } | null>(null);
  const [f, setF] = useState({ reviewer_name: "", reviewed_on: today(), note: "" }); const [msg, setMsg] = useState("");
  const load = () => api<NonNullable<typeof cur>>(`/accounting/chart-review/${co(companyId)}`).then(setCur).catch((x) => setMsg(errorText(x)));
  const [started, setStarted] = useState(false);
  if (!started && companyId) { setStarted(true); void load(); }
  async function rec(e: FormEvent) { e.preventDefault(); setMsg(""); try { await api("/accounting/chart-review/", { method: "POST", json: { company: companyId, ...f } }); await load(); } catch (x) { setMsg(errorText(x)); } }
  return (
    <>
      <h1>Accountant review of the chart</h1>
      <p className="muted">Your accountant reviews the chart of accounts before go-live, and that review blocks release. Record it here once it has happened. This only records it; it does not check anything.</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {cur && (cur.reviewed
        ? <p role="status">Reviewed by <strong>{cur.reviewer_name}</strong> on {cur.reviewed_on}.{cur.note && ` ${cur.note}`}</p>
        : <p role="status">No review recorded yet. Release stays blocked until one is.</p>)}
      {manage && (
        <form className="card" onSubmit={rec} aria-label="Record the review">
          <div className="grid">
            <div><label htmlFor="cr-n">Accountant&apos;s name *</label><input id="cr-n" required maxLength={200} value={f.reviewer_name} onChange={(e) => setF({ ...f, reviewer_name: e.target.value })} /></div>
            <div><label htmlFor="cr-d">Reviewed on *</label><input id="cr-d" type="date" required value={f.reviewed_on} onChange={(e) => setF({ ...f, reviewed_on: e.target.value })} /></div>
            <div><label htmlFor="cr-t">Note</label><input id="cr-t" maxLength={500} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></div>
          </div>
          <p><button>Record the review</button></p>
        </form>)}
    </>
  );
}
