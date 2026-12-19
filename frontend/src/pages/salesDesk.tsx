import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

interface Cust { id: number; name: string; phone?: string }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }
const uuid = () => crypto.randomUUID();
const today = () => new Date().toISOString().slice(0, 10);

/* ---------- credit terms ---------- */
interface Terms { id: number; customer: number; credit_limit: string; terms_days: number; on_hold: boolean; hold_reason: string; exposure: string }

export function CreditTermsPage() {
  const { can, companyId } = useAuth();
  const manage = can("sales.credit.manage");
  const custs = useList<Cust>("/customers/customers/");
  const terms = useList<Terms>(`/sales/credit-terms/?company=${companyId ?? 0}`);
  const [cust, setCust] = useState(""); const [limit, setLimit] = useState("0"); const [days, setDays] = useState("0"); const [msg, setMsg] = useState("");
  const name = (id: number) => custs.rows.find((c) => c.id === id)?.name ?? `Customer ${id}`;
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/sales/credit-terms/", { method: "POST", json: { company: companyId, customer: Number(cust), credit_limit: limit, terms_days: Number(days) } }); await terms.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function hold(t: Terms, action: "hold" | "release") {
    setMsg("");
    let reason = "";
    if (action === "hold") { reason = window.prompt(`Why is ${name(t.customer)} being put on hold? No new orders or invoices are accepted until it is released.`) ?? ""; if (!reason.trim()) return; }
    try { await api(`/sales/credit-terms/${action}/`, { method: "POST", json: { company: companyId, customer: t.customer, reason: reason.trim() } }); await terms.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Customer credit</h1>
      <p className="muted">A credit limit and payment days for each customer. An order that would take the customer over the limit waits for approval; a customer on hold cannot be sold to on credit. Leave the limit at 0 for no credit.</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={save} aria-label="Set credit terms" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="ct-c">Customer *</label><select id="ct-c" required value={cust} onChange={(e) => setCust(e.target.value)}><option value="">Select…</option>{custs.rows.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
            <div><label htmlFor="ct-l">Credit limit *</label><input id="ct-l" required inputMode="decimal" value={limit} onChange={(e) => setLimit(e.target.value)} /></div>
            <div><label htmlFor="ct-d">Days to pay *</label><input id="ct-d" required inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} /></div>
          </div>
          <p><button disabled={!cust}>Save terms</button></p>
        </form>)}
      <table>
        <thead><tr><th>Customer</th><th>Limit</th><th>Days</th><th>Owes now</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {terms.rows.map((t) => (
            <tr key={t.id}><td>{name(t.customer)}</td><td>{money(t.credit_limit)}</td><td>{t.terms_days}</td><td>{money(t.exposure)}</td>
              <td>{t.on_hold ? <span className="badge cancelled" title={t.hold_reason}>On hold</span> : <span className="badge approved">Active</span>}{t.on_hold && t.hold_reason && <span className="muted"> {t.hold_reason}</span>}</td>
              <td>{manage && (t.on_hold
                ? <button className="secondary" aria-label={`Release ${name(t.customer)}`} onClick={() => void hold(t, "release")}>Release</button>
                : <button className="secondary" aria-label={`Hold ${name(t.customer)}`} onClick={() => void hold(t, "hold")}>Put on hold</button>)}</td></tr>))}
          {!terms.loading && terms.rows.length === 0 && <tr><td colSpan={6} className="muted">No credit terms set. Customers without terms are sold to on the shop&apos;s normal rules.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- delivery zones ---------- */
interface Zone { id: number; name: string; areas: string; fee: string; is_active: boolean }

export function DeliveryZonesPage() {
  const { can, companyId } = useAuth();
  const manage = can("sales.delivery.manage");
  const { rows, error, loading, reload } = useList<Zone>(`/sales/delivery-zones/?company=${companyId ?? 0}`);
  const [edit, setEdit] = useState<Zone | null>(null); const [f, setF] = useState({ name: "", areas: "", fee: "0" }); const [msg, setMsg] = useState("");
  const start = (z: Zone | null) => { setEdit(z); setF(z ? { name: z.name, areas: z.areas, fee: trimDecimal(z.fee) } : { name: "", areas: "", fee: "0" }); };
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try {
      if (edit) await api(`/sales/delivery-zones/${edit.id}/`, { method: "PUT", json: { company: companyId, ...f, is_active: edit.is_active } });
      else await api("/sales/delivery-zones/", { method: "POST", json: { company: companyId, ...f, is_active: true } });
      start(null); await reload();
    } catch (x) { setMsg(errorText(x)); }
  }
  async function toggle(z: Zone) {
    setMsg("");
    try { await api(`/sales/delivery-zones/${z.id}/`, { method: "PUT", json: { company: companyId, name: z.name, areas: z.areas, fee: z.fee, is_active: !z.is_active } }); await reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Delivery zones</h1>
      <p className="muted">The fee you type for each area is added to online orders. Once any zone is active the customer must choose one at checkout. Delivery fees carry no VAT, and need a delivery income account in Online shop.</p>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={save} aria-label="Delivery zone" style={{ marginBottom: 16 }}>
          <h2>{edit ? `Change ${edit.name}` : "Add a zone"}</h2>
          <div className="grid">
            <div><label htmlFor="z-n">Zone name *</label><input id="z-n" required maxLength={100} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="z-a">Areas covered</label><input id="z-a" maxLength={500} value={f.areas} onChange={(e) => setF({ ...f, areas: e.target.value })} /></div>
            <div><label htmlFor="z-f">Fee *</label><input id="z-f" required inputMode="decimal" value={f.fee} onChange={(e) => setF({ ...f, fee: e.target.value })} /></div>
          </div>
          <p style={{ display: "flex", gap: 8 }}><button>{edit ? "Save zone" : "Add zone"}</button>{edit && <button type="button" className="secondary" onClick={() => start(null)}>Cancel</button>}</p>
        </form>)}
      <table>
        <thead><tr><th>Zone</th><th>Areas</th><th>Fee</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((z) => (
            <tr key={z.id}><td>{z.name}</td><td>{z.areas || "—"}</td><td>{money(z.fee)}</td><td><span className={`badge ${z.is_active ? "approved" : "cancelled"}`}>{z.is_active ? "Active" : "Off"}</span></td>
              <td>{manage && <><button className="secondary" aria-label={`Edit ${z.name}`} onClick={() => start(z)}>Edit</button>{" "}
                <button className="secondary" aria-label={`${z.is_active ? "Turn off" : "Turn on"} ${z.name}`} onClick={() => void toggle(z)}>{z.is_active ? "Turn off" : "Turn on"}</button></>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={5} className="muted">No zones. Online orders then carry no delivery fee.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- sales reps and commission ---------- */
interface Rep { id: number; user: number; email: string; name: string; rate_percent: string; is_active: boolean }
interface Line { rep: number; rep_name: string; sales_base: string; returns_base: string; rate_percent: string; amount: string }
interface Run { id: number; reference: string; period_start: string; period_end: string; status: string; total: string; note: string; lines: Line[] }
const RUN: Record<string, [string, string]> = { draft: ["Draft", ""], pending_approval: ["Waiting for approval", "pending"], approved: ["Approved", "approved"], posted: ["Posted", "approved"], rejected: ["Refused", "cancelled"], cancelled: ["Cancelled", "cancelled"] };

export function CommissionPage() {
  const { can, companyId } = useAuth();
  const view = can("sales.commission.view"), manage = can("sales.commission.manage"), post = can("sales.commission.post");
  const reps = useList<Rep>(`/sales/reps/?company=${companyId ?? 0}`);
  const runs = useList<Run>(`/sales/commission-runs/?company=${companyId ?? 0}`);
  const accts = useList<Acct>(`/accounting/accounts/?company=${companyId ?? 0}`);
  const [people, setPeople] = useState<{ id: number; email: string; name: string }[]>([]);
  const [acc, setAcc] = useState<{ expense: number | null; payable: number | null }>({ expense: null, payable: null });
  const [exp, setExp] = useState(""); const [pay, setPay] = useState("");
  const [user, setUser] = useState(""); const [rate, setRate] = useState("");
  const [from, setFrom] = useState(today()); const [to, setTo] = useState(today()); const [msg, setMsg] = useState(""); const [open, setOpen] = useState<number | null>(null);
  useEffect(() => {
    if (!companyId) return;
    api<{ people?: typeof people }>(`/sales/reps/?company=${companyId}`).then((d) => setPeople(d.people ?? [])).catch(() => undefined);
    api<{ expense: number | null; payable: number | null }>(`/sales/commission-accounts/?company=${companyId}`).then((a) => { setAcc(a); setExp(a.expense ? String(a.expense) : ""); setPay(a.payable ? String(a.payable) : ""); }).catch(() => undefined);
  }, [companyId]);
  async function run<T>(fn: () => Promise<T>, after: () => Promise<void> | void = () => runs.reload()) { setMsg(""); try { await fn(); await after(); } catch (x) { setMsg(errorText(x)); } }
  const saveRep = (e: FormEvent) => { e.preventDefault(); void run(() => api("/sales/reps/", { method: "POST", json: { company: companyId, user: Number(user), rate_percent: rate, is_active: true } }), () => reps.reload()); };
  const saveAcc = (e: FormEvent) => { e.preventDefault(); void run(() => api("/sales/commission-accounts/", { method: "POST", json: { company: companyId, expense: Number(exp), payable: Number(pay) } }), () => setAcc({ expense: Number(exp), payable: Number(pay) })); };
  const calc = (e: FormEvent) => { e.preventDefault(); void run(() => api("/sales/commission-runs/", { method: "POST", json: { company: companyId, period_start: from, period_end: to, note: "" } })); };
  const act = (r: Run, a: "submit" | "post" | "cancel", reason = "") => run(() => api(`/sales/commission-runs/${r.id}/${a}/`, { method: "POST", json: { reason } }));
  function cancel(r: Run) { const reason = window.prompt(`Why is ${r.reference} being cancelled?`); if (reason?.trim()) void act(r, "cancel", reason.trim()); }
  if (!view) return <p className="muted">You do not have permission to see commission.</p>;
  return (
    <>
      <h1>Sales reps and commission</h1>
      <p className="muted">Commission is a percentage the company types for each rep, on that rep&apos;s sales in the period less completed returns. A run waits for a different person to approve it, then posting books an expense and what the company owes the rep. Posting never pays anyone.</p>
      {msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <div className="grid">
          <form className="card" onSubmit={saveRep} aria-label="Add a sales rep">
            <h2>Sales reps</h2>
            <div><label htmlFor="rp-u">Person *</label><select id="rp-u" required value={user} onChange={(e) => setUser(e.target.value)}><option value="">Select…</option>{people.map((p) => <option key={p.id} value={p.id}>{p.name || p.email}</option>)}</select></div>
            <div><label htmlFor="rp-r">Commission rate, percent *</label><input id="rp-r" required inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} /></div>
            <p><button disabled={!user || rate === ""}>Save rep</button></p>
          </form>
          <form className="card" onSubmit={saveAcc} aria-label="Commission accounts">
            <h2>Accounts</h2>
            <div><label htmlFor="ac-e">Commission expense *</label><select id="ac-e" required value={exp} onChange={(e) => setExp(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.type === "expense" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
            <div><label htmlFor="ac-p">Commission payable *</label><select id="ac-p" required value={pay} onChange={(e) => setPay(e.target.value)}><option value="">Select…</option>{accts.rows.filter((a) => a.type === "liability" && a.is_postable && a.is_active).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>
            <p><button disabled={!exp || !pay}>Save accounts</button> {acc.expense && acc.payable ? <span className="muted">Set.</span> : <span className="muted">Posting is refused until both are set.</span>}</p>
          </form>
        </div>)}
      <table style={{ marginTop: 16 }}>
        <thead><tr><th>Rep</th><th>Rate</th><th>Status</th></tr></thead>
        <tbody>{reps.rows.map((r) => <tr key={r.id}><td>{r.name || r.email}</td><td>{trimDecimal(r.rate_percent)}%</td><td>{r.is_active ? "Active" : "Off"}</td></tr>)}
          {!reps.loading && reps.rows.length === 0 && <tr><td colSpan={3} className="muted">No sales reps yet.</td></tr>}</tbody>
      </table>
      <h2 style={{ marginTop: 24 }}>Commission runs</h2>
      {manage && (
        <form className="card" onSubmit={calc} aria-label="Calculate commission" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="cr-f">From *</label><input id="cr-f" type="date" required value={from} onChange={(e) => setFrom(e.target.value)} /></div>
            <div><label htmlFor="cr-t">To *</label><input id="cr-t" type="date" required value={to} onChange={(e) => setTo(e.target.value)} /></div>
          </div>
          <p><button>Calculate</button></p>
        </form>)}
      <table>
        <thead><tr><th>Run</th><th>Period</th><th>Total</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {runs.rows.map((r) => { const [t, c] = RUN[r.status] ?? [label(r.status), ""]; return (
            <FragmentRow key={r.id}>
              <tr><td><button className="link" aria-label={`Open ${r.reference}`} onClick={() => setOpen(open === r.id ? null : r.id)}>{r.reference}</button></td><td>{r.period_start} to {r.period_end}</td><td>{money(r.total)}</td><td><span className={`badge ${c}`}>{t}</span></td>
                <td>{manage && r.status === "draft" && <button aria-label={`Send ${r.reference} for approval`} onClick={() => void act(r, "submit")}>Send for approval</button>}{" "}
                  {post && r.status === "approved" && <button aria-label={`Post ${r.reference}`} onClick={() => void act(r, "post")}>Post to the books</button>}{" "}
                  {manage && ["draft", "approved", "rejected"].includes(r.status) && <button className="secondary" aria-label={`Cancel ${r.reference}`} onClick={() => cancel(r)}>Cancel</button>}</td></tr>
              {open === r.id && <tr><td colSpan={5}><table><thead><tr><th>Rep</th><th>Sales</th><th>Returns</th><th>Rate</th><th>Commission</th></tr></thead>
                <tbody>{r.lines.map((l) => <tr key={l.rep}><td>{l.rep_name}</td><td>{money(l.sales_base)}</td><td>{money(l.returns_base)}</td><td>{trimDecimal(l.rate_percent)}%</td><td>{money(l.amount)}</td></tr>)}</tbody></table></td></tr>}
            </FragmentRow>); })}
          {!runs.loading && runs.rows.length === 0 && <tr><td colSpan={5} className="muted">No commission runs yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
function FragmentRow({ children }: { children: React.ReactNode }) { return <>{children}</>; }

/* ---------- leads ---------- */
interface Lead { id: number; name: string; phone: string; email: string; source: string; status: string; lost_reason: string; customer: number | null }
interface Match { kind: string; id: number; name: string; why: string }
const LEAD: Record<string, [string, string]> = { new: ["New", "pending"], contacted: ["Contacted", "pending"], qualified: ["Qualified", "approved"], lost: ["Lost", "cancelled"], converted: ["Converted", "approved"] };
const NEXT: Record<string, string> = { new: "contacted", contacted: "qualified" };

export function LeadsPage() {
  const { can, companyId } = useAuth();
  const manage = can("sales.crm.manage");
  const { rows, error, loading, reload } = useList<Lead>(`/sales/leads/?company=${companyId ?? 0}`);
  const [f, setF] = useState({ name: "", phone: "", email: "", source: "" }); const [dups, setDups] = useState<Match[]>([]); const [msg, setMsg] = useState("");
  async function add(e: FormEvent, confirm = false) {
    e.preventDefault(); setMsg("");
    try { await api("/sales/leads/", { method: "POST", json: { company: companyId, ...f, confirm_duplicate: confirm } }); setF({ name: "", phone: "", email: "", source: "" }); setDups([]); await reload(); }
    catch (x) {
      if (x instanceof ApiError && x.code === "duplicate_warning") setDups(((x.body as { matches?: Match[] }).matches) ?? []);
      else setMsg(errorText(x));
    }
  }
  async function act(l: Lead, a: string, json: object = {}) { setMsg(""); try { await api(`/sales/leads/${l.id}/${a}/`, { method: "POST", json }); await reload(); } catch (x) { setMsg(errorText(x)); } }
  function lose(l: Lead) { const reason = window.prompt(`Why is ${l.name} lost? The reason is kept.`); if (reason?.trim()) void act(l, "lose", { reason: reason.trim() }); }
  function convert(l: Lead) { void act(l, "convert", { title: `${l.name} – first order`, expected_value: "0" }); }
  return (
    <>
      <h1>Leads</h1>
      <p className="muted">People who may buy. Giving a phone or e-mail we already know shows a warning first. Converting a lead makes a customer and an opportunity in one step.</p>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={(e) => void add(e)} aria-label="New lead" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="l-n">Name *</label><input id="l-n" required maxLength={200} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
            <div><label htmlFor="l-p">Phone</label><input id="l-p" maxLength={40} value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></div>
            <div><label htmlFor="l-e">E-mail</label><input id="l-e" maxLength={254} value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
            <div><label htmlFor="l-s">Where they came from</label><input id="l-s" maxLength={60} value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })} /></div>
          </div>
          {dups.length > 0 && (
            <div role="alert" className="error">
              <p>This looks like someone we already know:</p>
              <ul>{dups.map((d) => <li key={`${d.kind}-${d.id}`}>{label(d.kind)}: {d.name} ({d.why})</li>)}</ul>
              <p><button type="button" aria-label="Add anyway" onClick={(e) => void add(e, true)}>Add anyway</button></p>
            </div>)}
          <p><button>Add lead</button></p>
        </form>)}
      <table>
        <thead><tr><th>Name</th><th>Contact</th><th>Source</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((l) => { const [t, c] = LEAD[l.status] ?? [label(l.status), ""]; return (
            <tr key={l.id}><td>{l.name}</td><td>{[l.phone, l.email].filter(Boolean).join(" · ")}</td><td>{l.source || "—"}</td>
              <td><span className={`badge ${c}`}>{t}</span>{l.lost_reason && <span className="muted"> {l.lost_reason}</span>}</td>
              <td>{manage && NEXT[l.status] && <button className="secondary" aria-label={`Mark ${l.name} ${NEXT[l.status]}`} onClick={() => void act(l, "advance", { to: NEXT[l.status] })}>Mark {NEXT[l.status]}</button>}{" "}
                {manage && ["new", "contacted", "qualified"].includes(l.status) && <button aria-label={`Convert ${l.name}`} onClick={() => convert(l)}>Convert</button>}{" "}
                {manage && ["new", "contacted", "qualified"].includes(l.status) && <button className="secondary" aria-label={`Lose ${l.name}`} onClick={() => lose(l)}>Lost</button>}</td></tr>); })}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={5} className="muted">No leads yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

/* ---------- opportunities ---------- */
interface Opp { id: number; title: string; customer: number; expected_value: string; status: string; lost_reason: string; quotation: number | null; quotation_reference: string | null }

function QuoteFromOpp({ opp, onDone, onCancel }: { opp: Opp; onDone: () => Promise<void>; onCancel: () => void }) {
  const { me, companyId } = useAuth();
  const branches = me?.companies.find((c) => c.id === companyId)?.branches ?? [];
  const [branch, setBranch] = useState(branches.length === 1 ? String(branches[0].id) : "");
  const [valid, setValid] = useState(""); const [v, setV] = useState<VariantOption | null>(null); const [qty, setQty] = useState("1"); const [msg, setMsg] = useState("");
  const [key] = useState(uuid); void key;
  async function go(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api(`/sales/opportunities/${opp.id}/quotation/`, { method: "POST", json: { branch: Number(branch), valid_until: valid, lines: [{ variant: v!.id, quantity: qty }] } }); await onDone(); }
    catch (x) { setMsg(errorText(x)); }
  }
  return (
    <form className="card" onSubmit={go} aria-label="Open quotation" style={{ marginBottom: 16 }}>
      <h2>Open a quotation for {opp.title}</h2>
      <div className="grid">
        <div><label htmlFor="oq-b">Branch *</label><select id="oq-b" required value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">Select…</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
        <div><label htmlFor="oq-v">Valid until *</label><input id="oq-v" type="date" required value={valid} onChange={(e) => setValid(e.target.value)} /></div>
        <div><VariantPicker id="oq-p" value={v} onChange={setV} /></div>
        <div><label htmlFor="oq-q">Quantity *</label><input id="oq-q" required inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} /></div>
      </div>
      {msg && <p role="alert" className="error">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button disabled={!branch || !valid || !v}>Open quotation</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function OpportunitiesPage() {
  const { can, companyId } = useAuth();
  const manage = can("sales.crm.manage");
  const opps = useList<Opp>(`/sales/opportunities/?company=${companyId ?? 0}`);
  const custs = useList<Cust>("/customers/customers/");
  const [f, setF] = useState({ customer: "", title: "", expected_value: "0" }); const [msg, setMsg] = useState(""); const [quoting, setQuoting] = useState<number | null>(null);
  const name = (id: number) => custs.rows.find((c) => c.id === id)?.name ?? `Customer ${id}`;
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/sales/opportunities/", { method: "POST", json: { company: companyId, customer: Number(f.customer), title: f.title, expected_value: f.expected_value } }); setF({ customer: "", title: "", expected_value: "0" }); await opps.reload(); }
    catch (x) { setMsg(errorText(x)); }
  }
  async function act(o: Opp, a: string, json: object = {}) { setMsg(""); try { await api(`/sales/opportunities/${o.id}/${a}/`, { method: "POST", json }); await opps.reload(); } catch (x) { setMsg(errorText(x)); } }
  function lose(o: Opp) { const reason = window.prompt(`Why was ${o.title} lost?`); if (reason?.trim()) void act(o, "lose", { reason: reason.trim() }); }
  const q = opps.rows.find((o) => o.id === quoting);
  return (
    <>
      <h1>Opportunities</h1>
      <p className="muted">A possible sale to a customer. A won opportunity can open a quotation, and only a won one can.</p>
      {opps.error && <p className="error">{opps.error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {manage && (
        <form className="card" onSubmit={add} aria-label="New opportunity" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="o-c">Customer *</label><select id="o-c" required value={f.customer} onChange={(e) => setF({ ...f, customer: e.target.value })}><option value="">Select…</option>{custs.rows.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
            <div><label htmlFor="o-t">What is it? *</label><input id="o-t" required maxLength={200} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></div>
            <div><label htmlFor="o-v">Expected value</label><input id="o-v" inputMode="decimal" value={f.expected_value} onChange={(e) => setF({ ...f, expected_value: e.target.value })} /></div>
          </div>
          <p><button>Add opportunity</button></p>
        </form>)}
      {q && <QuoteFromOpp opp={q} onCancel={() => setQuoting(null)} onDone={async () => { setQuoting(null); await opps.reload(); }} />}
      <table>
        <thead><tr><th>Opportunity</th><th>Customer</th><th>Expected</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {opps.rows.map((o) => (
            <tr key={o.id}><td>{o.title}</td><td>{name(o.customer)}</td><td>{money(o.expected_value)}</td>
              <td><span className={`badge ${o.status === "won" ? "approved" : o.status === "lost" ? "cancelled" : "pending"}`}>{label(o.status)}</span>{o.lost_reason && <span className="muted"> {o.lost_reason}</span>}{o.quotation_reference && <span className="muted"> Quotation {o.quotation_reference}</span>}</td>
              <td>{manage && o.status === "open" && <><button aria-label={`Win ${o.title}`} onClick={() => void act(o, "win")}>Won</button>{" "}<button className="secondary" aria-label={`Lose ${o.title}`} onClick={() => lose(o)}>Lost</button></>}
                {manage && o.status === "won" && !o.quotation && <button aria-label={`Quote ${o.title}`} onClick={() => setQuoting(o.id)}>Open quotation</button>}</td></tr>))}
          {!opps.loading && opps.rows.length === 0 && !opps.error && <tr><td colSpan={5} className="muted">No opportunities yet. Convert a lead, or add one for a customer.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
