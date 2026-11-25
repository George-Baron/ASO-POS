import { useEffect, useState, type FormEvent } from "react";
import { api, type Page } from "../lib/api";
import { errorText } from "../lib/errors";
import { useAuth } from "../lib/auth";
import { useList } from "../components/useList";
import MasterData, { type Field } from "./MasterData";

const active = (r: Record<string, unknown>) => (r.is_active ? "Yes" : "No");
const ACCOUNT_TYPES = ["asset", "liability", "equity", "income", "expense"].map((v) => ({ value: v, label: v }));

function useCompanies() {
  const { me } = useAuth();
  return (me?.companies ?? []).map((c) => ({ value: c.id, label: `${c.code} ${c.name}` }));
}

/** A small panel with a message line, shared by the setup forms below. */
function Msg({ text, ok }: { text: string; ok?: boolean }) {
  return text ? <p role={ok ? "status" : "alert"} className={ok ? "muted" : "error"}>{text}</p> : null;
}

// ---------------------------------------------------------------- chart of accounts
function ImportChart({ companyId, onDone }: { companyId: number; onDone: () => void }) {
  const { can } = useAuth();
  const [csv, setCsv] = useState("");
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  if (!can("accounting.account.manage")) return null;
  async function load(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const r = await api<Record<string, number>>("/accounting/accounts/import/", { method: "POST", json: { company: companyId, csv } });
      setGood(true); setMsg(`Chart loaded: ${Object.entries(r).map(([k, v]) => `${v} ${k}`).join(", ") || "done"}.`); setCsv(""); onDone();
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={load} aria-label="Load chart from CSV" style={{ marginBottom: 16 }}>
      <h2>Load a chart of accounts</h2>
      <p className="muted">Paste a CSV with the columns <code>code,name,type,parent_code</code> (and optionally <code>postable</code>). Type is asset, liability, equity, income or expense.
        The whole file is checked first; if anything is wrong nothing is loaded. Loading the same file again changes nothing.</p>
      <label htmlFor="chart-csv">CSV</label>
      <textarea id="chart-csv" rows={6} value={csv} onChange={(e) => setCsv(e.target.value)} placeholder={"code,name,type,parent_code\n1000,Current assets,asset,\n1100,Cash,asset,1000"} />
      <Msg text={msg} ok={good} />
      <p><button type="submit" disabled={busy || !csv.trim()}>{busy ? "Loading…" : "Load chart"}</button></p>
    </form>
  );
}

export function ChartOfAccountsPage() {
  const companies = useCompanies();
  const { companyId } = useAuth();
  const [n, setN] = useState(0);
  return (
    <>
      {companyId != null && <ImportChart companyId={companyId} onDone={() => setN((x) => x + 1)} />}
      <MasterData key={n} title="Chart of accounts" noun="account" path="/accounting/accounts/" managePerm="accounting.account.manage"
        emptyHint="Load your chart above, or use “New account” to add accounts one at a time. Nothing is pre-loaded: your accountant decides the chart."
        fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options: companies, default: companies.length === 1 ? companies[0].value : "" },
          { name: "code", label: "Code", required: true, createOnly: true }, { name: "name", label: "Name", required: true },
          { name: "type", label: "Type", type: "select", required: true, createOnly: true, options: ACCOUNT_TYPES },
          { name: "parent", label: "Parent account", type: "select", createOnly: true, optionsFrom: { path: "/accounting/accounts/?page_size=200", label: (r) => `${r.code} ${r.name}` } },
          { name: "is_active", label: "Active", type: "boolean", default: "true" } as Field]}
        columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) }, { header: "Type", cell: (r) => String(r.type) },
          { header: "Posts", cell: (r) => (r.is_postable ? "Yes" : "Group") }, { header: "Active", cell: active }]} />
    </>
  );
}

// ---------------------------------------------------------------- fiscal periods
export function FiscalPeriodsPage() {
  const { companyId, can } = useAuth();
  const companies = useCompanies();
  const [year, setYear] = useState(String(new Date().getFullYear()));
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false); const [n, setN] = useState(0);
  async function gen(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const r = await api<unknown[]>("/accounting/periods/generate/", { method: "POST", json: { company: companyId, year: Number(year) } });
      setGood(true); setMsg(`Created ${r.length} monthly periods for ${year}.`); setN((x) => x + 1);
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  return (
    <>
      {can("accounting.period.manage") && companyId != null && (
        <form className="card" onSubmit={gen} aria-label="Generate fiscal year" style={{ marginBottom: 16 }}>
          <h2>Create a year of monthly periods</h2>
          <p className="muted">Sales can only be posted into an open period. Create the year you are trading in.</p>
          <label htmlFor="fy">Year</label>
          <input id="fy" type="number" value={year} onChange={(e) => setYear(e.target.value)} />
          <Msg text={msg} ok={good} />
          <p><button type="submit" disabled={busy || !year}>{busy ? "Creating…" : "Create 12 periods"}</button></p>
        </form>
      )}
      <MasterData key={n} title="Fiscal periods" noun="period" path="/accounting/periods/" managePerm="accounting.period.manage" noEdit
        emptyHint="Use “Create 12 periods” above."
        fields={[{ name: "company", label: "Company", type: "select", required: true, options: companies, default: companies.length === 1 ? companies[0].value : "" },
          { name: "name", label: "Name", required: true }, { name: "start_date", label: "Starts (YYYY-MM-DD)", required: true }, { name: "end_date", label: "Ends (YYYY-MM-DD)", required: true }]}
        columns={[{ header: "Name", cell: (r) => String(r.name) }, { header: "From", cell: (r) => String(r.start_date) }, { header: "To", cell: (r) => String(r.end_date) }, { header: "Status", cell: (r) => String(r.status) }]} />
    </>
  );
}

// ---------------------------------------------------------------- which accounts a sale posts to
interface Opt { id: number; code: string; name: string }
interface PostingView { complete: boolean; roles: Record<string, { type: string; account: Opt | null; options: Opt[] }> }
const ROLE_LABELS: Record<string, string> = { cash: "Cash received", bank: "Card and transfer receipts (bank)", revenue: "Sales revenue", vat_payable: "VAT payable", cogs: "Cost of goods sold", inventory: "Inventory (stock value)" };

export function SalesAccountsPage() {
  const { companyId, can } = useAuth();
  const [view, setView] = useState<PostingView | null>(null);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const canSet = can("sales.setup.manage");
  const fromServer = (v: PostingView) => Object.fromEntries(Object.entries(v.roles).map(([k, r]) => [k, r.account ? String(r.account.id) : ""]));
  function apply(v: PostingView) { setView(v); setPick(fromServer(v)); }
  useEffect(() => {  // a late or repeated first load must never overwrite what the person has already picked
    if (companyId == null) return;
    api<PostingView>(`/sales/posting-accounts/?company=${companyId}`).then((v) => { setView(v); setPick((p) => (Object.keys(p).length ? p : fromServer(v))); }).catch((e) => { setGood(false); setMsg(errorText(e)); });
  }, [companyId]);
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const body: Record<string, number> = { company: companyId! };
      for (const [k, v] of Object.entries(pick)) body[k] = Number(v);
      apply(await api<PostingView>("/sales/posting-accounts/", { method: "PUT", json: body }));
      setGood(true); setMsg("Saved. Till sales can now post to the ledger.");
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  const empty = view && Object.values(view.roles).every((r) => r.options.length === 0);
  return (
    <>
      <h1>Sales accounts</h1>
      <p className="muted">Which ledger accounts a till sale posts to. Until all six are chosen, every till sale is refused (it waits under “Refused till sales”).</p>
      {view && !view.complete && <p role="status">Not set up yet.</p>}
      {empty && <p className="error">There are no accounts to choose from. Load your chart of accounts first.</p>}
      {view && (
        <form className="card" onSubmit={save} aria-label="Sales accounts">
          <div className="grid">
            {Object.entries(view.roles).map(([role, r]) => (
              <div key={role}>
                <label htmlFor={`pa-${role}`}>{ROLE_LABELS[role] ?? role} ({r.type})</label>
                <select id={`pa-${role}`} value={pick[role] ?? ""} disabled={!canSet} required onChange={(e) => setPick((p) => ({ ...p, [role]: e.target.value }))}>
                  <option value="">Select…</option>
                  {r.options.map((o) => <option key={o.id} value={o.id}>{o.code} {o.name}</option>)}
                </select>
              </div>
            ))}
          </div>
          <Msg text={msg} ok={good} />
          {canSet && <p><button type="submit" disabled={busy || Object.values(pick).some((v) => !v)}>{busy ? "Saving…" : "Save"}</button></p>}
        </form>
      )}
      {!view && <Msg text={msg} ok={good} />}
    </>
  );
}

// ---------------------------------------------------------------- terminals
export function TerminalsPage() {
  const companies = useCompanies();
  return (
    <MasterData title="Terminals" noun="terminal" path="/sales/terminals/" managePerm="sales.terminal.manage" noEdit
      emptyHint="A terminal is a till position in one branch. Create a branch and a location for its stock first, then use “New terminal”."
      fields={[{ name: "company", label: "Company", type: "select", required: true, options: companies, default: companies.length === 1 ? companies[0].value : "" },
        { name: "branch", label: "Branch", type: "select", required: true, optionsFrom: { path: "/branches/", label: (r) => `${r.code} ${r.name}` } },
        { name: "stock_location", label: "Stock location the till sells from", type: "select", required: true, optionsFrom: { path: "/locations/?page_size=200", label: (r) => `${r.code} ${r.name}` } },
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) }, { header: "Active", cell: active }]} />
  );
}

// ---------------------------------------------------------------- devices (tills) and their tokens
interface Device { id: number; terminal_code: string; kind: string; name: string; status: string; token_prefix: string; last_seen_at: string | null; app_version: string }
interface Terminal { id: number; code: string; name: string }

export function DevicesPage() {
  const { can } = useAuth();
  const { rows, error, reload } = useList<Device>("/sales/devices/");
  const terminals = useList<Terminal>("/sales/terminals/");
  const [form, setForm] = useState({ terminal: "", kind: "terminal", name: "" });
  const [token, setToken] = useState<{ name: string; value: string } | null>(null);
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const manage = can("sales.device.manage");
  async function register(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const r = await api<Device & { token: string }>("/sales/devices/", { method: "POST", json: { terminal: Number(form.terminal), kind: form.kind, name: form.name } });
      setToken({ name: r.name, value: r.token }); setForm({ terminal: "", kind: "terminal", name: "" }); await reload();
    } catch (err) { setMsg(errorText(err)); } finally { setBusy(false); }
  }
  async function rotate(d: Device) {
    setMsg("");
    try { const r = await api<{ token: string }>(`/sales/devices/${d.id}/rotate-token/`, { method: "POST", json: {} }); setToken({ name: d.name, value: r.token }); await reload(); }
    catch (err) { setMsg(errorText(err)); }
  }
  async function revoke(d: Device) {
    const reason = window.prompt(`Why is “${d.name}” being revoked?`);
    if (!reason) return;
    setMsg("");
    try { await api(`/sales/devices/${d.id}/revoke/`, { method: "POST", json: { reason } }); await reload(); } catch (err) { setMsg(errorText(err)); }
  }
  return (
    <>
      <h1>Tills and displays</h1>
      {error && <p className="error">{error}</p>}
      {token && (
        <div className="card" role="status" aria-label="New token">
          <h2>Token for “{token.name}”</h2>
          <p><strong>Copy it now. It is shown only once.</strong> Open <code>/till</code> on that device and paste it.</p>
          <p><input readOnly aria-label="Device token" value={token.value} onFocus={(e) => e.currentTarget.select()} style={{ width: "100%", fontFamily: "monospace" }} /></p>
          <button className="secondary" onClick={() => setToken(null)}>I have copied it</button>
        </div>
      )}
      {manage && (
        <form className="card" onSubmit={register} aria-label="Register device" style={{ margin: "16px 0" }}>
          <h2>Register a device</h2>
          <div className="grid">
            <div><label htmlFor="d-term">Terminal *</label>
              <select id="d-term" required value={form.terminal} onChange={(e) => setForm({ ...form, terminal: e.target.value })}>
                <option value="">Select…</option>{terminals.rows.map((t) => <option key={t.id} value={t.id}>{t.code} {t.name}</option>)}
              </select></div>
            <div><label htmlFor="d-kind">Kind *</label>
              <select id="d-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
                <option value="terminal">Till (can record sales)</option><option value="display">Customer display (read only)</option>
              </select></div>
            <div><label htmlFor="d-name">Name *</label><input id="d-name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
          </div>
          <Msg text={msg} />
          <p><button type="submit" disabled={busy}>Register</button></p>
        </form>
      )}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Terminal</th><th>Name</th><th>Kind</th><th>Status</th><th>Token starts</th><th>Last seen</th>{manage && <th />}</tr></thead>
          <tbody>
            {rows.map((d) => (
              <tr key={d.id}><td>{d.terminal_code}</td><td>{d.name}</td><td>{d.kind}</td><td>{d.status}</td><td><code>{d.token_prefix || "—"}</code></td><td>{d.last_seen_at ?? "never"}</td>
                {manage && <td>{d.status === "active" && <><button className="secondary" onClick={() => void rotate(d)}>New token</button>{" "}<button className="secondary" onClick={() => void revoke(d)}>Revoke</button></>}</td>}</tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={manage ? 7 : 6} className="muted">No devices yet. Create a terminal first, then register a till for it.</td></tr>}
          </tbody>
        </table>
      </div>
      {!manage && <Msg text={msg} />}
    </>
  );
}

// ---------------------------------------------------------------- cashier PINs
interface Pin { user: number; name: string; set_at: string; locked: boolean }
interface UserRow { id: number; email: string; full_name: string; is_active: boolean }

export function CashierPinsPage() {
  const { companyId, can } = useAuth();
  const [pins, setPins] = useState<Pin[]>([]);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [user, setUser] = useState(""); const [pin, setPin] = useState("");
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const manage = can("sales.device.manage");
  async function load() {
    if (companyId == null) return;
    try {
      setPins(await api<Pin[]>(`/sales/cashiers/?company=${companyId}`));
      setUsers((await api<Page<UserRow>>("/users/?page_size=200")).results.filter((u) => u.is_active));
    } catch (e) { setGood(false); setMsg(errorText(e)); }
  }
  useEffect(() => { void load(); }, [companyId]); // eslint-disable-line react-hooks/exhaustive-deps
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try { await api("/sales/cashiers/set-pin/", { method: "POST", json: { company: companyId, user: Number(user), pin } }); setPin(""); setUser(""); setGood(true); setMsg("PIN saved."); await load(); }
    catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  async function remove(p: Pin) {
    setMsg("");
    try { await api("/sales/cashiers/remove-pin/", { method: "POST", json: { company: companyId, user: p.user } }); setGood(true); setMsg(`${p.name} can no longer sign in at a till.`); await load(); }
    catch (err) { setGood(false); setMsg(errorText(err)); }
  }
  return (
    <>
      <h1>Cashier PINs</h1>
      <p className="muted">A cashier signs in at the till with a PIN. A PIN is stored only as a hash and can never be read back; set a new one to replace it. The person must also have permission to sell at the till's branch.</p>
      {manage && (
        <form className="card" onSubmit={save} aria-label="Set cashier PIN" style={{ marginBottom: 16 }}>
          <div className="grid">
            <div><label htmlFor="c-user">Person *</label>
              <select id="c-user" required value={user} onChange={(e) => setUser(e.target.value)}>
                <option value="">Select…</option>{users.map((u) => <option key={u.id} value={u.id}>{u.full_name || u.email}</option>)}
              </select></div>
            <div><label htmlFor="c-pin">PIN *</label>
              <input id="c-pin" type="password" inputMode="numeric" autoComplete="new-password" required value={pin} onChange={(e) => setPin(e.target.value)} /></div>
          </div>
          <p><button type="submit" disabled={busy || !user || !pin}>Set PIN</button></p>
        </form>
      )}
      <Msg text={msg} ok={good} />
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Cashier</th><th>PIN set</th><th>Status</th>{manage && <th />}</tr></thead>
          <tbody>
            {pins.map((p) => (
              <tr key={p.user}><td>{p.name}</td><td>{p.set_at}</td><td>{p.locked ? "Locked (too many wrong tries)" : "Ready"}</td>
                {manage && <td><button className="secondary" onClick={() => void remove(p)}>Remove PIN</button></td>}</tr>
            ))}
            {pins.length === 0 && <tr><td colSpan={manage ? 4 : 3} className="muted">No cashiers have a PIN yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- till rules
export function TillRulesPage() {
  const { companyId, can } = useAuth();
  const [v, setV] = useState({ max_discount_percent: "0", receipt_header: "", receipt_footer: "", vat_enabled: false, vat_rate: "7.5" });
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const manage = can("sales.setup.manage");
  useEffect(() => {
    if (companyId == null) return;
    api<typeof v>(`/sales/settings/?company=${companyId}`).then((r) => setV({ max_discount_percent: String(r.max_discount_percent), receipt_header: r.receipt_header, receipt_footer: r.receipt_footer, vat_enabled: !!r.vat_enabled, vat_rate: String(Number(r.vat_rate ?? 7.5)) }))
      .catch((e) => { setGood(false); setMsg(errorText(e)); });
  }, [companyId]);
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try { await api("/sales/settings/", { method: "PUT", json: { company: companyId, ...v } }); setGood(true); setMsg("Saved. Tills pick this up the next time they sync."); }
    catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  return (
    <>
      <h1>Till rules and receipt</h1>
      <form className="card" onSubmit={save} aria-label="Till rules">
        <label htmlFor="r-disc">Largest discount a cashier may give on one line (%)</label>
        <input id="r-disc" type="number" step="any" min="0" max="100" disabled={!manage} value={v.max_discount_percent} onChange={(e) => setV({ ...v, max_discount_percent: e.target.value })} />
        <p className="muted">0 switches discounts off at the till.</p>
        <label><input type="checkbox" disabled={!manage} checked={v.vat_enabled} onChange={(e) => setV({ ...v, vat_enabled: e.target.checked })} /> Charge VAT on till sales</label>
        <label htmlFor="r-vat">VAT rate (%)</label>
        <input id="r-vat" type="number" step="any" min="0" max="100" disabled={!manage || !v.vat_enabled} value={v.vat_rate} onChange={(e) => setV({ ...v, vat_rate: e.target.value })} />
        <p className="muted">The rate is 7.5% under the Nigeria Tax Act from 1 January 2026 (public sources; confirm with your accountant). Prices are entered without VAT and VAT is added. Each product has a VAT class (standard, zero-rated or exempt); only standard products are charged. A small business under the turnover threshold may not need to charge VAT.</p>
        <label htmlFor="r-head">Receipt header (shop name, address, phone)</label>
        <textarea id="r-head" rows={3} maxLength={300} disabled={!manage} value={v.receipt_header} onChange={(e) => setV({ ...v, receipt_header: e.target.value })} />
        <label htmlFor="r-foot">Receipt footer (thank-you, return policy)</label>
        <textarea id="r-foot" rows={3} maxLength={300} disabled={!manage} value={v.receipt_footer} onChange={(e) => setV({ ...v, receipt_footer: e.target.value })} />
        <Msg text={msg} ok={good} />
        {manage && <p><button type="submit" disabled={busy}>Save</button></p>}
      </form>
    </>
  );
}

// ---------------------------------------------------------------- which accounts stock adjustments post to
export function InventoryAccountsPage() {
  const { companyId, can } = useAuth();
  const [view, setView] = useState<PostingView | null>(null);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const canSet = can("inventory.setup.manage");
  const fromServer = (v: PostingView) => Object.fromEntries(Object.entries(v.roles).map(([k, r]) => [k, r.account ? String(r.account.id) : ""]));
  function apply(v: PostingView) { setView(v); setPick(fromServer(v)); }
  useEffect(() => {  // a late or repeated first load must never overwrite what the person has already picked
    if (companyId == null) return;
    api<PostingView>(`/inventory/accounts/?company=${companyId}`).then((v) => { setView(v); setPick((p) => (Object.keys(p).length ? p : fromServer(v))); }).catch((e) => { setGood(false); setMsg(errorText(e)); });
  }, [companyId]);
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      apply(await api<PostingView>("/inventory/accounts/", { method: "PUT", json: { company: companyId, inventory: Number(pick.inventory), adjustment: Number(pick.adjustment) } }));
      setGood(true); setMsg("Saved. Approved stock adjustments can now be posted.");
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  const labels: Record<string, string> = { inventory: "Inventory (stock value)", adjustment: "Stock adjustment gains and losses" };
  return (
    <>
      <h1>Inventory accounts</h1>
      <p className="muted">Which ledger accounts stock adjustments post to. Until both are chosen, an approved adjustment cannot be posted.</p>
      {view && !view.complete && <p role="status">Not set up yet.</p>}
      {view && (
        <form className="card" onSubmit={save} aria-label="Inventory accounts">
          <div className="grid">
            {Object.entries(view.roles).map(([role, r]) => (
              <div key={role}>
                <label htmlFor={`ia-${role}`}>{labels[role] ?? role} ({r.type})</label>
                <select id={`ia-${role}`} value={pick[role] ?? ""} disabled={!canSet} required onChange={(e) => setPick((p) => ({ ...p, [role]: e.target.value }))}>
                  <option value="">Select…</option>{r.options.map((o) => <option key={o.id} value={o.id}>{o.code} {o.name}</option>)}
                </select>
              </div>
            ))}
          </div>
          {Object.values(view.roles).every((r) => r.options.length === 0) && <p className="error">There are no accounts to choose from. Load your chart of accounts first.</p>}
          <Msg text={msg} ok={good} />
          {canSet && <p><button type="submit" disabled={busy || Object.values(pick).some((v) => !v)}>{busy ? "Saving…" : "Save"}</button></p>}
        </form>
      )}
      {!view && <Msg text={msg} ok={good} />}
    </>
  );
}

// ---------------------------------------------------------------- loyalty points earned at the till
export function LoyaltyRulePage() {
  const { companyId, can } = useAuth();
  const [pts, setPts] = useState("0"); const [per, setPer] = useState("0");
  const [msg, setMsg] = useState(""); const [good, setGood] = useState(false); const [busy, setBusy] = useState(false);
  const manage = can("customers.loyalty.manage");
  useEffect(() => {
    if (companyId == null) return;
    api<{ earn_points: number; per_amount: string }>(`/customers/loyalty-rule/?company=${companyId}`)
      .then((r) => { setPts(String(r.earn_points)); setPer(String(Number(r.per_amount))); }).catch((e) => { setGood(false); setMsg(errorText(e)); });
  }, [companyId]);
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg("");
    try {
      const r = await api<{ earn_points: number; per_amount: string }>("/customers/loyalty-rule/", { method: "PUT", json: { company: companyId, earn_points: Number(pts), per_amount: per || "0" } });
      setPts(String(r.earn_points)); setPer(String(Number(r.per_amount))); setGood(true);
      setMsg(r.earn_points === 0 ? "Saved. Customers earn no points." : "Saved. Tills pick this up the next time they sync.");
    } catch (err) { setGood(false); setMsg(errorText(err)); } finally { setBusy(false); }
  }
  const on = Number(pts) > 0;
  return (
    <>
      <h1>Loyalty points</h1>
      <form className="card" onSubmit={save} aria-label="Loyalty rule">
        <p className="muted">When a cashier names a customer on a sale, that customer earns points. Set to 0 points to switch this off. Points are whole steps only: spending less than one full step earns nothing. Spending points on a sale is not available yet.</p>
        <label htmlFor="l-pts">Points earned</label>
        <input id="l-pts" type="number" min="0" step="1" disabled={!manage} value={pts} onChange={(e) => setPts(e.target.value)} />
        <label htmlFor="l-per">For every amount spent</label>
        <input id="l-per" type="number" min="0" step="any" disabled={!manage || !on} value={per} onChange={(e) => setPer(e.target.value)} />
        {on && Number(per) > 0 && <p className="muted">A customer earns {pts} point(s) for every {per} spent.</p>}
        <Msg text={msg} ok={good} />
        {manage && <p><button type="submit" disabled={busy}>Save</button></p>}
      </form>
    </>
  );
}
