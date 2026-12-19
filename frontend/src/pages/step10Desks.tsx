import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label } from "../lib/format";
import { useList } from "../components/useList";
import { co, Empty, Err, today, useAct, useBranches } from "./deskKit";

// ---- report builder -------------------------------------------------------------------------------------------------
interface Metric { key: string; label: string; groupings: string[] }
interface Def { id: number; name: string; metric: string; group_by: string; period_kind: string }
interface Sched { id: number; definition_name: string; frequency: string; file_format: string; next_run: string; last_run_at: string | null; last_error: string }
interface Result { label: string; date_from: string; date_to: string; total: string; rows: { label: string; value: string }[] }

export function ReportBuilderPage() {
  const { can, companyId } = useAuth(); const branches = useBranches();
  const metrics = useList<Metric>(`/reports/builder/metrics/${co(companyId)}`);
  const defs = useList<Def>(`/reports/builder/definitions/${co(companyId)}`);
  const scheds = useList<Sched>(`/reports/builder/schedules/${co(companyId)}`);
  const { act, msg } = useAct(defs.reload, scheds.reload);
  const [f, setF] = useState({ metric: "", group_by: "", period_kind: "this_month", date_from: today(), date_to: today(), branch: "" });
  const [res, setRes] = useState<Result | null>(null); const [err, setErr] = useState(""); const [name, setName] = useState("");
  const [sch, setSch] = useState({ definition: "", frequency: "monthly", first_run: today(), file_format: "xlsx" });
  const metric = metrics.rows.find((m) => m.key === f.metric);
  const manage = can("reports.builder.manage");
  const q = () => {
    const p = new URLSearchParams({ company: String(companyId ?? 0), metric: f.metric, group_by: f.group_by });
    if (f.period_kind === "custom") { p.set("date_from", f.date_from); p.set("date_to", f.date_to); }
    else { const t = new Date(); const d1 = f.period_kind === "this_month" ? new Date(t.getFullYear(), t.getMonth(), 1) : new Date(t.getTime() - 29 * 864e5); p.set("date_from", d1.toISOString().slice(0, 10)); p.set("date_to", today()); }
    if (f.branch) p.set("branch", f.branch);
    return p;
  };
  async function run(e: FormEvent) { e.preventDefault(); setErr(""); setRes(null); try { setRes(await api<Result>(`/reports/builder/run/?${q()}`)); } catch (x) { setErr(errorText(x)); } }
  async function save(e: FormEvent) {
    e.preventDefault();
    const ok = await act("/reports/builder/definitions/", "POST", { company: companyId, name, metric: f.metric, group_by: f.group_by, period_kind: f.period_kind === "custom" ? "custom" : f.period_kind, date_from: f.period_kind === "custom" ? f.date_from : null, date_to: f.period_kind === "custom" ? f.date_to : null, branch: f.branch ? Number(f.branch) : null });
    if (ok) setName("");
  }
  return (
    <>
      <h1>Report builder</h1>
      <p className="muted">Pick a measure, how to group it, and the period. Totals come from the ledger, stock and payroll records, and you only see measures you are allowed to see.</p>
      <Err msg={metrics.error || err || msg} />
      <form className="card" onSubmit={run} aria-label="Report" style={{ marginBottom: 16 }}>
        <div className="grid">
          <div><label htmlFor="rb-m">Measure *</label><select id="rb-m" required value={f.metric} onChange={(e) => setF({ ...f, metric: e.target.value, group_by: "" })}><option value="">Select…</option>{metrics.rows.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}</select></div>
          <div><label htmlFor="rb-g">Group by *</label><select id="rb-g" required value={f.group_by} onChange={(e) => setF({ ...f, group_by: e.target.value })}><option value="">Select…</option>{(metric?.groupings ?? []).map((g) => <option key={g} value={g}>{label(g)}</option>)}</select></div>
          <div><label htmlFor="rb-p">Period</label><select id="rb-p" value={f.period_kind} onChange={(e) => setF({ ...f, period_kind: e.target.value })}><option value="this_month">This month</option><option value="last_30_days">Last 30 days</option><option value="custom">Between two dates</option></select></div>
          {f.period_kind === "custom" && <><div><label htmlFor="rb-f">From</label><input id="rb-f" type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></div><div><label htmlFor="rb-t">To</label><input id="rb-t" type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></div></>}
          <div><label htmlFor="rb-b">Branch</label><select id="rb-b" value={f.branch} onChange={(e) => setF({ ...f, branch: e.target.value })}><option value="">All branches</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
        </div>
        <p><button>Run report</button></p>
      </form>
      {res && <section className="card" aria-label="Result" style={{ marginBottom: 16 }}>
        <h2>{res.label}</h2><p className="muted">{res.date_from} to {res.date_to}</p>
        <table><thead><tr><th>Group</th><th className="num">Value</th></tr></thead>
          <tbody>{res.rows.map((r) => <tr key={r.label}><td>{r.label}</td><td className="num">{r.value}</td></tr>)}<Empty show={res.rows.length === 0} cols={2} text="Nothing in this period." /></tbody>
          <tfoot><tr><th>Total</th><th className="num">{res.total}</th></tr></tfoot></table>
        <p>{["csv", "xlsx", "pdf"].map((x) => <a key={x} className="btn" href={`/api/v1/reports/builder/run/?${q()}&format=${x}`} style={{ marginRight: 8 }}>Download {x.toUpperCase()}</a>)}</p>
        {manage && <form onSubmit={save} aria-label="Save report"><label htmlFor="rb-n">Save as</label> <input id="rb-n" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /> <button>Save report</button></form>}
      </section>}
      <h2>Saved reports</h2>
      <table><thead><tr><th>Name</th><th>Measure</th><th>Grouped by</th><th>Period</th></tr></thead>
        <tbody>{defs.rows.map((d) => <tr key={d.id}><td>{d.name}</td><td>{label(d.metric)}</td><td>{label(d.group_by)}</td><td>{label(d.period_kind)}</td></tr>)}<Empty show={!defs.loading && defs.rows.length === 0} cols={4} text="No saved reports yet." /></tbody></table>
      {manage && defs.rows.length > 0 && <form className="card" aria-label="Schedule a report" style={{ margin: "16px 0" }} onSubmit={(e) => { e.preventDefault(); void act("/reports/builder/schedules/", "POST", { definition: Number(sch.definition), frequency: sch.frequency, first_run: sch.first_run, file_format: sch.file_format }); }}>
        <div className="grid">
          <div><label htmlFor="sc-d">Report *</label><select id="sc-d" required value={sch.definition} onChange={(e) => setSch({ ...sch, definition: e.target.value })}><option value="">Select…</option>{defs.rows.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></div>
          <div><label htmlFor="sc-f">How often</label><select id="sc-f" value={sch.frequency} onChange={(e) => setSch({ ...sch, frequency: e.target.value })}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></select></div>
          <div><label htmlFor="sc-r">First run</label><input id="sc-r" type="date" value={sch.first_run} onChange={(e) => setSch({ ...sch, first_run: e.target.value })} /></div>
          <div><label htmlFor="sc-x">File type</label><select id="sc-x" value={sch.file_format} onChange={(e) => setSch({ ...sch, file_format: e.target.value })}><option value="xlsx">Excel</option><option value="csv">CSV</option><option value="pdf">PDF</option></select></div>
        </div><p><button>Schedule report</button></p></form>}
      <h2>Scheduled reports</h2>
      <p className="muted">Each run is saved to the Document library under “Scheduled reports”.</p>
      <table><thead><tr><th>Report</th><th>How often</th><th>Next run</th><th>Last run</th></tr></thead>
        <tbody>{scheds.rows.map((s) => <tr key={s.id}><td>{s.definition_name}</td><td>{label(s.frequency)} ({s.file_format})</td><td>{s.next_run}</td><td>{s.last_error ? <span className="error">{s.last_error}</span> : s.last_run_at?.slice(0, 10) ?? "Not yet"}</td></tr>)}<Empty show={!scheds.loading && scheds.rows.length === 0} cols={4} text="Nothing scheduled." /></tbody></table>
    </>
  );
}

// ---- document library -----------------------------------------------------------------------------------------------
interface Doc { id: number; title: string; category: string; version: number; filename: string; size: number; retention_until: string | null; linked_type: string; linked_id: string }
interface Ver { version: number; filename: string; size: number; note: string; at: string }
interface Rule { id: number; category: string; retain_days: number }

export function DocumentLibraryPage() {
  const { can, companyId } = useAuth(); const branches = useBranches();
  const docs = useList<Doc>(`/documents/${co(companyId)}`);
  const rules = useList<Rule>(`/documents/retention/${co(companyId)}`);
  const { act, msg } = useAct(docs.reload, rules.reload);
  const [err, setErr] = useState(""); const [versions, setVersions] = useState<{ doc: Doc; rows: Ver[] } | null>(null);
  const [f, setF] = useState({ title: "", category: "", branch: "", roles: "", note: "" }); const [file, setFile] = useState<File | null>(null);
  const [rule, setRule] = useState({ category: "", retain_days: "" });
  const upload = can("documents.library.upload"); const retention = can("documents.retention.manage");
  async function send(e: FormEvent, existing?: Doc, newFile?: File | null) {
    e.preventDefault(); setErr(""); const chosen = newFile ?? file; if (!chosen) { setErr("Choose a file first."); return; }
    const fd = new FormData(); fd.set("company", String(companyId ?? 0)); fd.set("file", chosen);
    if (existing) { fd.set("document", String(existing.id)); fd.set("title", existing.title); fd.set("category", existing.category); fd.set("note", f.note); }
    else { fd.set("title", f.title); fd.set("category", f.category); fd.set("note", f.note); if (f.branch) fd.set("branch", f.branch); if (f.roles) fd.set("allowed_roles", f.roles); }
    try { await api("/documents/", { method: "POST", body: fd }); setF({ title: "", category: "", branch: "", roles: "", note: "" }); setFile(null); await docs.reload(); if (existing) setVersions(null); } catch (x) { setErr(errorText(x)); }
  }
  async function showVersions(d: Doc) { try { const r = await api<{ versions: Ver[] }>(`/documents/${d.id}/`); setVersions({ doc: d, rows: r.versions }); } catch (x) { setErr(errorText(x)); } }
  async function remove(d: Doc) { setErr(""); try { await api(`/documents/${d.id}/`, { method: "DELETE" }); await docs.reload(); } catch (x) { setErr(errorText(x)); } }
  return (
    <>
      <h1>Document library</h1>
      <p className="muted">Receipts, contracts, certificates and reports. A new upload becomes a new version; nothing is overwritten. You only see documents your role and branch allow.</p>
      <Err msg={docs.error || err || msg} />
      {upload && <form className="card" onSubmit={(e) => void send(e)} aria-label="Upload a document" style={{ marginBottom: 16 }}>
        <div className="grid">
          <div><label htmlFor="d-t">Title *</label><input id="d-t" required maxLength={200} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></div>
          <div><label htmlFor="d-c">Category *</label><input id="d-c" required maxLength={60} value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} /></div>
          <div><label htmlFor="d-b">Branch</label><select id="d-b" value={f.branch} onChange={(e) => setF({ ...f, branch: e.target.value })}><option value="">Whole company</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
          <div><label htmlFor="d-r">Only these role numbers</label><input id="d-r" placeholder="Leave empty for everyone with access" value={f.roles} onChange={(e) => setF({ ...f, roles: e.target.value })} /></div>
          <div><label htmlFor="d-f">File * (PDF, image, CSV, text, Excel, Word; up to 10 MB)</label><input id="d-f" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></div>
        </div><p><button>Upload</button></p></form>}
      <table><thead><tr><th>Title</th><th>Category</th><th>File</th><th>Version</th><th>Keep until</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{docs.rows.map((d) => <tr key={d.id}><td>{d.title}</td><td>{d.category}</td><td>{d.filename} <span className="muted">({Math.ceil(d.size / 1024)} KB)</span></td><td>{d.version}</td><td>{d.retention_until ?? "—"}</td>
          <td><a href={`/api/v1/documents/${d.id}/download/`} aria-label={`Download ${d.title}`}>Download</a> <button aria-label={`Versions of ${d.title}`} onClick={() => void showVersions(d)}>Versions</button> {upload && <button aria-label={`Delete ${d.title}`} onClick={() => void remove(d)}>Delete</button>}</td></tr>)}
          <Empty show={!docs.loading && docs.rows.length === 0} cols={6} text="No documents yet." /></tbody></table>
      {versions && <section className="card" aria-label="Versions" style={{ marginTop: 16 }}>
        <h2>{versions.doc.title}: versions</h2>
        <table><thead><tr><th>Version</th><th>File</th><th>Note</th><th>Added</th><th><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{versions.rows.map((v) => <tr key={v.version}><td>{v.version}</td><td>{v.filename}</td><td>{v.note}</td><td>{v.at.slice(0, 10)}</td><td><a href={`/api/v1/documents/${versions.doc.id}/download/?version=${v.version}`} aria-label={`Download version ${v.version}`}>Download</a></td></tr>)}</tbody></table>
        {upload && <form onSubmit={(e) => void send(e, versions.doc)} aria-label="Upload a new version"><label htmlFor="nv-f">New version</label> <input id="nv-f" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /> <input aria-label="Version note" placeholder="What changed" value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /> <button>Upload new version</button></form>}
      </section>}
      <h2>How long to keep documents</h2>
      <p className="muted">You decide the number of days for each category. Nothing is built in, and a document cannot be deleted before its keep-until date.</p>
      <table><thead><tr><th>Category</th><th>Keep for (days)</th></tr></thead><tbody>{rules.rows.map((r) => <tr key={r.id}><td>{r.category}</td><td>{r.retain_days}</td></tr>)}<Empty show={!rules.loading && rules.rows.length === 0} cols={2} text="No retention rules yet." /></tbody></table>
      {retention && <form className="card" aria-label="Retention rule" onSubmit={(e) => { e.preventDefault(); void act("/documents/retention/", "POST", { company: companyId, category: rule.category, retain_days: Number(rule.retain_days) }).then((ok) => ok && setRule({ category: "", retain_days: "" })); }}>
        <div className="grid"><div><label htmlFor="rr-c">Category *</label><input id="rr-c" required value={rule.category} onChange={(e) => setRule({ ...rule, category: e.target.value })} /></div>
          <div><label htmlFor="rr-d">Keep for (days) *</label><input id="rr-d" required inputMode="numeric" value={rule.retain_days} onChange={(e) => setRule({ ...rule, retain_days: e.target.value })} /></div></div>
        <p><button>Save rule</button></p></form>}
    </>
  );
}

// ---- API keys, webhooks, log ----------------------------------------------------------------------------------------
interface Key { id: number; name: string; prefix: string; scopes: string[]; rate_per_minute: number; revoked_at: string | null; last_used_at: string | null }
export function ApiKeysPage() {
  const { companyId, can, me } = useAuth();
  const keys = useList<Key>(`/integration/keys/${co(companyId)}`);
  const { act, msg } = useAct(keys.reload);
  const [f, setF] = useState({ name: "", scopes: "", rate: "60" }); const [shown, setShown] = useState(""); const [err, setErr] = useState("");
  const mine = [...new Set((me?.permissions ?? []).filter((p) => p.company_id === companyId).map((p) => p.permission))].sort();
  async function create(e: FormEvent) {
    e.preventDefault(); setErr(""); setShown("");
    try { const r = await api<{ secret: string }>("/integration/keys/", { method: "POST", json: { company: companyId, name: f.name, scopes: f.scopes.split(/[\s,]+/).filter(Boolean), rate_per_minute: Number(f.rate) } }); setShown(r.secret); setF({ name: "", scopes: "", rate: "60" }); await keys.reload(); }
    catch (x) { setErr(errorText(x)); }
  }
  return (
    <>
      <h1>API keys</h1>
      <p className="muted">Let another system read your data. A key can only do what you choose for it, and never more than you can do yourself. Revoking a key stops it on its next request.</p>
      <Err msg={keys.error || err || msg} />
      {shown && <div className="card" role="status"><p><strong>Copy this key now. It is not shown again.</strong></p><code>{shown}</code></div>}
      {can("integration.apikey.manage") && <form className="card" onSubmit={create} aria-label="New API key" style={{ margin: "16px 0" }}>
        <div className="grid">
          <div><label htmlFor="k-n">Name *</label><input id="k-n" required maxLength={100} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
          <div><label htmlFor="k-s">Permissions it may use * (separate with commas)</label><input id="k-s" required list="k-s-list" value={f.scopes} onChange={(e) => setF({ ...f, scopes: e.target.value })} /><datalist id="k-s-list">{mine.map((p) => <option key={p} value={p} />)}</datalist></div>
          <div><label htmlFor="k-r">Requests per minute</label><input id="k-r" inputMode="numeric" value={f.rate} onChange={(e) => setF({ ...f, rate: e.target.value })} /></div>
        </div><p><button>Create key</button></p></form>}
      <table><thead><tr><th>Name</th><th>Key starts with</th><th>Permissions</th><th>Last used</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{keys.rows.map((k) => <tr key={k.id}><td>{k.name}</td><td>{k.prefix}</td><td>{k.scopes.join(", ")}</td><td>{k.last_used_at?.slice(0, 10) ?? "Never"}</td><td>{k.revoked_at ? "Revoked" : "Active"}</td>
          <td>{!k.revoked_at && <button aria-label={`Revoke ${k.name}`} onClick={() => void act(`/integration/keys/${k.id}/revoke/`, "POST")}>Revoke</button>}</td></tr>)}
          <Empty show={!keys.loading && keys.rows.length === 0} cols={6} text="No API keys yet." /></tbody></table>
    </>
  );
}

interface Hook { id: number; url: string; event_types: string[]; active: boolean; failed: number; pending: number }
interface Delivery { id: number; event_type: string; event_id: string; status: string; attempts: number; next_attempt_at: string; last_error: string }
export function WebhooksPage() {
  const { companyId, can } = useAuth();
  const hooks = useList<Hook>(`/integration/webhooks/${co(companyId)}`);
  const del = useList<Delivery>(`/integration/deliveries/${co(companyId)}`);
  const { act, msg } = useAct(hooks.reload, del.reload);
  const [f, setF] = useState({ url: "", events: "" }); const [shown, setShown] = useState(""); const [err, setErr] = useState("");
  async function create(e: FormEvent) {
    e.preventDefault(); setErr(""); setShown("");
    try { const r = await api<{ secret: string }>("/integration/webhooks/", { method: "POST", json: { company: companyId, url: f.url, event_types: f.events.split(/[\s,]+/).filter(Boolean) } }); setShown(r.secret); setF({ url: "", events: "" }); await hooks.reload(); }
    catch (x) { setErr(errorText(x)); }
  }
  const manage = can("integration.webhook.manage");
  return (
    <>
      <h1>Webhooks</h1>
      <p className="muted">Tell another system when something happens, for example when an approval is decided. Each message is signed, retried with growing gaps, and carries an event id so the receiver can ignore repeats.</p>
      <Err msg={hooks.error || err || msg} />
      {shown && <div className="card" role="status"><p><strong>Copy this signing secret now. It is not shown again.</strong></p><code>{shown}</code></div>}
      {manage && <form className="card" onSubmit={create} aria-label="New webhook" style={{ margin: "16px 0" }}>
        <div className="grid"><div><label htmlFor="h-u">Address (https) *</label><input id="h-u" required type="url" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} /></div>
          <div><label htmlFor="h-e">Events (empty for all)</label><input id="h-e" placeholder="approval.approved, approval.rejected" value={f.events} onChange={(e) => setF({ ...f, events: e.target.value })} /></div></div>
        <p><button>Add webhook</button></p></form>}
      <table><thead><tr><th>Address</th><th>Events</th><th>Waiting</th><th>Failed</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{hooks.rows.map((h) => <tr key={h.id}><td>{h.url}</td><td>{h.event_types.join(", ") || "All"}</td><td>{h.pending}</td><td>{h.failed}</td><td>{h.active ? "On" : "Off"}</td>
          <td>{manage && <button aria-label={`${h.active ? "Turn off" : "Turn on"} ${h.url}`} onClick={() => void act(`/integration/webhooks/${h.id}/active/`, "POST", { active: !h.active })}>{h.active ? "Turn off" : "Turn on"}</button>}</td></tr>)}
          <Empty show={!hooks.loading && hooks.rows.length === 0} cols={6} text="No webhooks yet." /></tbody></table>
      <h2>Recent deliveries</h2>
      <table><thead><tr><th>Event</th><th>Status</th><th>Tries</th><th>Problem</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{del.rows.map((d) => <tr key={d.id}><td>{d.event_type} <span className="muted">{d.event_id}</span></td><td>{label(d.status)}</td><td>{d.attempts}</td><td>{d.last_error}</td>
          <td>{manage && d.status !== "delivered" && <button aria-label={`Send ${d.event_id} again`} onClick={() => void act(`/integration/deliveries/${d.id}/retry/`, "POST")}>Send again</button>}</td></tr>)}
          <Empty show={!del.loading && del.rows.length === 0} cols={5} text="Nothing has been sent yet." /></tbody></table>
    </>
  );
}

interface LogRow { id: number; direction: string; request_id: string; subject: string; action: string; status_code: number; detail: string; at: string }
export function IntegrationLogPage() {
  const { companyId } = useAuth();
  const log = useList<LogRow>(`/integration/log/${co(companyId)}`);
  return (
    <>
      <h1>Integration log</h1>
      <p className="muted">Every call made with an API key and every webhook sent. Quote the request id when asking for support.</p>
      <Err msg={log.error} />
      <table><thead><tr><th>When</th><th>Direction</th><th>Who or where</th><th>What</th><th>Result</th><th>Request id</th></tr></thead>
        <tbody>{log.rows.map((r) => <tr key={r.id}><td>{r.at.slice(0, 19).replace("T", " ")}</td><td>{r.direction === "in" ? "Received" : "Sent"}</td><td>{r.subject}</td><td>{r.action}</td><td>{r.status_code || "No answer"} {r.detail}</td><td>{r.request_id}</td></tr>)}
          <Empty show={!log.loading && log.rows.length === 0} cols={6} text="No integration activity yet." /></tbody></table>
    </>
  );
}

// ---- import / export ------------------------------------------------------------------------------------------------
interface Job { id: number; kind: string; filename: string; total: number; created: number; skipped: number; errors: number; at: string }
interface RowErr { row: number; code: string; message: string }
export function DataJobsPage() {
  const { companyId, can } = useAuth();
  const jobs = useList<Job>(`/datajobs/imports/${co(companyId)}`);
  const [kind, setKind] = useState("customers"); const [file, setFile] = useState<File | null>(null); const [err, setErr] = useState("");
  const [rows, setRows] = useState<{ job: Job; errs: RowErr[] } | null>(null);
  async function run(e: FormEvent) {
    e.preventDefault(); setErr(""); setRows(null); if (!file) { setErr("Choose a CSV file first."); return; }
    const fd = new FormData(); fd.set("company", String(companyId ?? 0)); fd.set("kind", kind); fd.set("file", file);
    try { const j = await api<Job>("/datajobs/imports/", { method: "POST", body: fd }); await jobs.reload(); await showErrors(j); } catch (x) { setErr(errorText(x)); }
  }
  async function showErrors(j: Job) { try { const r = await api<{ results: RowErr[] }>(`/datajobs/imports/${j.id}/errors/`); setRows({ job: j, errs: r.results }); } catch (x) { setErr(errorText(x)); } }
  return (
    <>
      <h1>Import and export</h1>
      <p className="muted">Bring in customers, suppliers and products from a CSV file. Rows that already exist are skipped, so running the same file twice creates nothing twice. Problem rows are listed with the reason.</p>
      <Err msg={jobs.error || err} />
      {can("datajobs.import.run") && <form className="card" onSubmit={run} aria-label="Import" style={{ marginBottom: 16 }}>
        <div className="grid">
          <div><label htmlFor="i-k">What to import</label><select id="i-k" value={kind} onChange={(e) => setKind(e.target.value)}><option value="customers">Customers</option><option value="suppliers">Suppliers</option><option value="products">Products (needs the unit created first)</option></select></div>
          <div><label htmlFor="i-f">CSV file *</label><input id="i-f" type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></div>
        </div>
        <p><button>Import file</button> <a href={`/api/v1/datajobs/template/?company=${companyId ?? 0}&kind=${kind}`}>Download the {kind} template</a></p></form>}
      {rows && <section className="card" aria-label="Import result" style={{ marginBottom: 16 }}>
        <h2>{rows.job.filename}</h2><p>{rows.job.created} created, {rows.job.skipped} already there, {rows.job.errors} with a problem, out of {rows.job.total} rows.</p>
        {rows.errs.length > 0 && <table><thead><tr><th>Row</th><th>Problem</th></tr></thead><tbody>{rows.errs.map((e) => <tr key={e.row}><td>{e.row}</td><td>{e.message}</td></tr>)}</tbody></table>}
      </section>}
      <h2>Earlier imports</h2>
      <table><thead><tr><th>File</th><th>Kind</th><th>Created</th><th>Skipped</th><th>Problems</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{jobs.rows.map((j) => <tr key={j.id}><td>{j.filename}</td><td>{label(j.kind)}</td><td>{j.created}</td><td>{j.skipped}</td><td>{j.errors}</td><td>{j.errors > 0 && <button aria-label={`Problems in ${j.filename}`} onClick={() => void showErrors(j)}>See problems</button>}</td></tr>)}
          <Empty show={!jobs.loading && jobs.rows.length === 0} cols={6} text="No imports yet." /></tbody></table>
      {can("datajobs.export.run") && <><h2>Export</h2><p>{["customers", "suppliers", "products"].map((k) => <a key={k} className="btn" style={{ marginRight: 8 }} href={`/api/v1/datajobs/export/?company=${companyId ?? 0}&kind=${k}`}>Export {k}</a>)}</p></>}
    </>
  );
}

// ---- go-live readiness ---------------------------------------------------------------------------------------------
interface Ready { items: { key: string; title: string; status: "ok" | "open" | "person"; detail: string }[]; ok: number; open: number; person: number; ready: boolean }
export function ReleaseCheckPage() {
  const { companyId } = useAuth();
  const [r, setR] = useState<Ready | null>(null); const [err, setErr] = useState("");
  async function load() { setErr(""); try { setR(await api<Ready>(`/reports/release-check/${co(companyId)}`)); } catch (x) { setErr(errorText(x)); } }
  const words = { ok: "Done", open: "Open", person: "Needs a signature" } as const;
  return (
    <>
      <h1>Go-live check</h1>
      <p className="muted">What the system can prove from its own records, and what only a person can confirm. Nothing is ticked for you.</p>
      <Err msg={err} />
      <p><button onClick={() => void load()}>Check now</button></p>
      {r && <>
        <p role="status">{r.ok} done, {r.open} open, {r.person} need a person's signature. {r.ready ? "Ready to go live." : "Not ready to go live."}</p>
        <table><thead><tr><th>Item</th><th>Status</th><th>Detail</th></tr></thead>
          <tbody>{r.items.map((i) => <tr key={i.key}><td>{i.title}</td><td>{words[i.status]}</td><td>{i.detail}</td></tr>)}</tbody></table></>}
    </>
  );
}
