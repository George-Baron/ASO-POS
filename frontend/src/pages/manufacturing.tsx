import { Fragment, useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";
import { useList } from "../components/useList";
import VariantPicker, { type VariantOption } from "../components/VariantPicker";

interface Branch { id: number; company: number; name: string }
interface Loc { id: number; code: string; branch: number | null }
interface Acct { id: number; code: string; name: string; type: string; is_postable: boolean; is_active: boolean }

// ---- recipes ----------------------------------------------------------------------------------------------------
interface BomRow { id: number; code: string; name: string; output_sku: string; output_quantity: string; requires_quality_check: boolean; is_active: boolean; components: { id: number; sku: string; quantity: string; scrap_percent: string }[] }
interface CDraft { variant: VariantOption | null; qty: string; scrap: string }
const cblank = (): CDraft => ({ variant: null, qty: "", scrap: "0" });

function NewBom({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const { companyId } = useAuth();
  const [code, setCode] = useState(""); const [name, setName] = useState(""); const [out, setOut] = useState<VariantOption | null>(null); const [outQty, setOutQty] = useState("1");
  const [qc, setQc] = useState(false); const [lines, setLines] = useState<CDraft[]>([cblank()]); const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const set = (i: number, p: Partial<CDraft>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)));
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    if (!out) { setMsg("Choose the product this recipe makes."); return; }
    if (lines.some((l) => !l.variant || !(Number(l.qty) > 0))) { setMsg("Every material needs a product and a quantity above zero."); return; }
    setBusy(true);
    try {
      await api("/manufacturing/boms/", { method: "POST", json: { company: companyId, code, name, output_variant: out.id, output_quantity: outQty, requires_quality_check: qc,
        components: lines.map((l) => ({ variant: l.variant!.id, quantity: l.qty, scrap_percent: l.scrap || "0" })) } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New recipe" style={{ margin: "16px 0" }}>
      <h2>New recipe</h2>
      <p className="muted">What goes into one run of a product. Scrap is the extra of a material you expect to lose, in percent.</p>
      <div className="grid">
        <div><label htmlFor="b-code">Code *</label><input id="b-code" required value={code} maxLength={30} onChange={(e) => setCode(e.target.value)} /></div>
        <div><label htmlFor="b-name">Name *</label><input id="b-name" required value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></div>
        <div><label>Makes</label><VariantPicker id="b-out" label="Finished product" value={out} onChange={setOut} /></div>
        <div><label htmlFor="b-outqty">Quantity made per run *</label><input id="b-outqty" required inputMode="decimal" value={outQty} onChange={(e) => setOutQty(e.target.value)} /></div>
        <div><label><input type="checkbox" checked={qc} onChange={(e) => setQc(e.target.checked)} /> Needs a passed quality check before completion</label></div>
      </div>
      <table className="lines" style={{ marginTop: 12 }}>
        <thead><tr><th>Material</th><th>Quantity per run</th><th>Scrap %</th><th /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td><VariantPicker id={`b-mat-${i}`} label={`Material ${i + 1}`} value={l.variant} onChange={(v) => set(i, { variant: v })} /></td>
            <td><input aria-label={`Material quantity ${i + 1}`} inputMode="decimal" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} /></td>
            <td><input aria-label={`Scrap ${i + 1}`} inputMode="decimal" value={l.scrap} onChange={(e) => set(i, { scrap: e.target.value })} /></td>
            <td>{lines.length > 1 && <button type="button" className="secondary" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>Remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <p><button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, cblank()])}>Add material</button></p>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Save recipe</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

export function BomsPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<BomRow>("/manufacturing/boms/");
  const [creating, setCreating] = useState(false); const [msg, setMsg] = useState("");
  async function toggle(b: BomRow) {
    setMsg("");
    try { await api(`/manufacturing/boms/${b.id}/`, { method: "PATCH", json: { is_active: !b.is_active } }); await reload(); } catch (x) { setMsg(errorText(x)); }
  }
  return (
    <>
      <h1>Recipes</h1>
      {error && <p className="error">{error}</p>}{msg && <p role="alert" className="error">{msg}</p>}
      {creating && can("manufacturing.bom.manage") && <NewBom onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {can("manufacturing.bom.manage") && !creating && <p><button onClick={() => setCreating(true)}>New recipe</button></p>}
      <table>
        <thead><tr><th>Code</th><th>Name</th><th>Makes</th><th>Materials</th><th>Quality check</th><th /></tr></thead>
        <tbody>
          {rows.map((b) => (
            <tr key={b.id}><td>{b.code}</td><td>{b.name}</td><td>{trimDecimal(b.output_quantity)} × {b.output_sku}</td>
              <td>{b.components.map((c) => `${trimDecimal(c.quantity)} ${c.sku}${Number(c.scrap_percent) > 0 ? ` (+${trimDecimal(c.scrap_percent)}%)` : ""}`).join(", ")}</td>
              <td>{b.requires_quality_check ? "Required" : "—"}</td>
              <td>{can("manufacturing.bom.manage") && <button className="secondary" aria-label={`${b.is_active ? "Retire" : "Reactivate"} ${b.code}`} onClick={() => void toggle(b)}>{b.is_active ? "Retire" : "Reactivate"}</button>}
                {!b.is_active && <span className="badge cancelled"> Retired</span>}</td></tr>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={6} className="muted">No recipes yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

// ---- production orders ------------------------------------------------------------------------------------------
interface OComp { id: number; variant: number; sku: string; planned_quantity: string; issued_quantity: string }
interface OIssue { id: number; cost: string; created_at: string; reversed: boolean; reversal_reason: string }
interface OCheck { id: number; checked_quantity: string; rejected_quantity: string; passed: boolean; notes: string }
interface Order { id: number; reference: string; bom_code: string; output_sku: string; planned_quantity: string; status: string; memo: string; materials_cost: string; conversion_cost: string; good_quantity: string; rejected_quantity: string; unit_cost: string | null; requires_quality_check: boolean; components: OComp[]; issues: OIssue[]; checks: OCheck[] }

function AccountsSetup({ onClose }: { onClose: () => void }) {
  const { companyId } = useAuth();
  const accts = useList<Acct>(`/accounting/accounts/?company=${companyId}`);
  const [inv, setInv] = useState(""); const [wip, setWip] = useState(""); const [conv, setConv] = useState(""); const [msg, setMsg] = useState("");
  useEffect(() => { api<{ inventory: number | null; wip: number | null; conversion: number | null }>(`/manufacturing/accounts/?company=${companyId}`).then((a) => { setInv(a.inventory ? String(a.inventory) : ""); setWip(a.wip ? String(a.wip) : ""); setConv(a.conversion ? String(a.conversion) : ""); }).catch(() => {}); }, [companyId]);
  const ok = (a: Acct) => a.is_postable && a.is_active;
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg("");
    try { await api("/manufacturing/accounts/", { method: "PUT", json: { company: companyId, inventory: Number(inv), wip: Number(wip), conversion: Number(conv) } }); setMsg("Saved."); } catch (x) { setMsg(errorText(x)); }
  }
  const pick = (id: string, text: string, v: string, set: (s: string) => void, kinds: string[]) => (
    <div><label htmlFor={id}>{text} *</label><select id={id} required value={v} onChange={(e) => set(e.target.value)}><option value="">Select…</option>
      {accts.rows.filter((a) => ok(a) && kinds.includes(a.type)).map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}</select></div>);
  return (
    <form className="card" onSubmit={save} aria-label="Manufacturing accounts" style={{ margin: "16px 0" }}>
      <h2>Manufacturing accounts</h2>
      <p className="muted">Materials issued move from inventory into work in progress. Finished goods move from work in progress into inventory; labour and overhead you enter at completion are credited to the conversion account.</p>
      <div className="grid">
        {pick("m-inv", "Inventory (finished goods)", inv, setInv, ["asset"])}{pick("m-wip", "Work in progress", wip, setWip, ["asset"])}{pick("m-conv", "Conversion (labour and overhead absorbed)", conv, setConv, ["expense", "liability", "asset"])}
      </div>
      {msg && <p role="alert" className={msg === "Saved." ? "" : "error"}>{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit">Save accounts</button><button type="button" className="secondary" onClick={onClose}>Close</button></p>
    </form>
  );
}

function NewOrder({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const boms = useList<BomRow>("/manufacturing/boms/?active=1");
  const branches = useList<Branch>("/branches/");
  const locations = useList<Loc>("/locations/");
  const [bom, setBom] = useState(""); const [branch, setBranch] = useState(""); const [qty, setQty] = useState(""); const [src, setSrc] = useState(""); const [dst, setDst] = useState(""); const [memo, setMemo] = useState("");
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [key] = useState(() => crypto.randomUUID());
  const b = branches.rows.find((x) => String(x.id) === branch);
  const locs = locations.rows.filter((l) => String(l.branch) === branch);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg(""); setBusy(true);
    try {
      await api("/manufacturing/orders/", { method: "POST", json: { company: b!.company, branch: Number(branch), bom: Number(bom), planned_quantity: qty, source_location: Number(src), output_location: Number(dst), client_key: key, memo } });
      await onDone();
    } catch (x) { setMsg(errorText(x)); } finally { setBusy(false); }
  }
  return (
    <form className="card" onSubmit={save} aria-label="New production order" style={{ margin: "16px 0" }}>
      <h2>New production order</h2>
      <div className="grid">
        <div><label htmlFor="o-bom">Recipe *</label><select id="o-bom" required value={bom} onChange={(e) => setBom(e.target.value)}><option value="">Select…</option>{boms.rows.map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}</select></div>
        <div><label htmlFor="o-branch">Branch *</label><select id="o-branch" required value={branch} onChange={(e) => { setBranch(e.target.value); setSrc(""); setDst(""); }}><option value="">Select…</option>{branches.rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
        <div><label htmlFor="o-qty">Quantity to make *</label><input id="o-qty" required inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} /></div>
        <div><label htmlFor="o-src">Materials come from *</label><select id="o-src" required value={src} onChange={(e) => setSrc(e.target.value)}><option value="">Select…</option>{locs.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></div>
        <div><label htmlFor="o-dst">Finished goods go to *</label><select id="o-dst" required value={dst} onChange={(e) => setDst(e.target.value)}><option value="">Select…</option>{locs.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></div>
        <div><label htmlFor="o-memo">Memo</label><input id="o-memo" value={memo} maxLength={500} onChange={(e) => setMemo(e.target.value)} /></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      <p style={{ display: "flex", gap: 8 }}><button type="submit" disabled={busy}>Create order</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></p>
    </form>
  );
}

function OrderDetail({ o, reload }: { o: Order; reload: () => Promise<void> }) {
  const { can } = useAuth();
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [issueQty, setIssueQty] = useState<Record<number, string>>({});
  const [chk, setChk] = useState({ checked: "", rejected: "0", passed: true, notes: "" });
  const [done, setDone] = useState({ good: "", rejected: "0", conversion: "0" });
  const [issueKey, setIssueKey] = useState(() => crypto.randomUUID());
  async function act(path: string, json?: unknown) {
    setMsg(""); setBusy(true);
    try { await api(`/manufacturing/orders/${o.id}/${path}/`, { method: "POST", json: json ?? {} }); await reload(); return true; } catch (x) { setMsg(errorText(x)); return false; } finally { setBusy(false); }
  }
  async function withReason(path: string, question: string, extra: object = {}) {
    const reason = window.prompt(question);
    if (reason?.trim()) await act(path, { reason: reason.trim(), ...extra });
  }
  async function issue(e: FormEvent) {
    e.preventDefault();
    const lines = o.components.filter((c) => Number(issueQty[c.id]) > 0).map((c) => ({ variant: c.variant, quantity: issueQty[c.id] }));
    if (lines.length === 0) { setMsg("Enter a quantity for at least one material."); return; }
    if (await act("issue", { client_key: issueKey, lines })) { setIssueQty({}); setIssueKey(crypto.randomUUID()); }
  }
  const open = o.status === "released" || o.status === "in_progress";
  return (
    <div className="card" style={{ margin: "8px 0" }}>
      {msg && <p role="alert" className="error">{msg}</p>}
      <table>
        <thead><tr><th>Material</th><th>Needed</th><th>Issued</th>{can("manufacturing.order.issue") && open && <th>Issue now</th>}</tr></thead>
        <tbody>{o.components.map((c) => (
          <tr key={c.id}><td>{c.sku}</td><td>{trimDecimal(c.planned_quantity)}</td><td>{trimDecimal(c.issued_quantity)}</td>
            {can("manufacturing.order.issue") && open && <td><input aria-label={`Issue ${c.sku}`} inputMode="decimal" value={issueQty[c.id] ?? ""} onChange={(e) => setIssueQty((s) => ({ ...s, [c.id]: e.target.value }))} /></td>}</tr>))}</tbody>
      </table>
      {can("manufacturing.order.issue") && open && <p><button disabled={busy} onClick={(e) => void issue(e)}>Issue materials</button></p>}
      {o.issues.length > 0 && (
        <table><thead><tr><th>Issue</th><th>Cost</th><th /></tr></thead><tbody>{o.issues.map((i, n) => (
          <tr key={i.id}><td>#{n + 1} · {i.created_at.slice(0, 10)}</td><td>{money(i.cost)}</td>
            <td>{i.reversed ? <span className="badge cancelled" title={i.reversal_reason}>Reversed</span>
              : can("manufacturing.order.issue") && o.status !== "completed" && <button className="secondary" aria-label={`Reverse issue ${n + 1}`} disabled={busy} onClick={() => void withReason("reverse-issue", "Why is this issue being reversed?", { issue: i.id })}>Reverse</button>}</td></tr>))}</tbody></table>)}
      {o.checks.length > 0 && <p className="muted">Quality checks: {o.checks.map((c) => `${c.passed ? "passed" : "failed"} (${trimDecimal(c.rejected_quantity)} of ${trimDecimal(c.checked_quantity)} rejected${c.notes ? `, ${c.notes}` : ""})`).join("; ")}</p>}
      {o.status === "in_progress" && can("manufacturing.order.complete") && (
        <>
          <form aria-label="Quality check" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }} onSubmit={(e) => { e.preventDefault(); void act("check", { checked_quantity: chk.checked, rejected_quantity: chk.rejected, passed: chk.passed, notes: chk.notes }); }}>
            <div><label htmlFor={`qc-c-${o.id}`}>Checked</label><input id={`qc-c-${o.id}`} required inputMode="decimal" value={chk.checked} onChange={(e) => setChk({ ...chk, checked: e.target.value })} /></div>
            <div><label htmlFor={`qc-r-${o.id}`}>Rejected</label><input id={`qc-r-${o.id}`} inputMode="decimal" value={chk.rejected} onChange={(e) => setChk({ ...chk, rejected: e.target.value })} /></div>
            <div><label htmlFor={`qc-n-${o.id}`}>Notes</label><input id={`qc-n-${o.id}`} value={chk.notes} onChange={(e) => setChk({ ...chk, notes: e.target.value })} /></div>
            <label><input type="checkbox" checked={chk.passed} onChange={(e) => setChk({ ...chk, passed: e.target.checked })} /> Passed</label>
            <button type="submit" className="secondary" disabled={busy}>Record check</button>
          </form>
          <form aria-label="Complete order" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end", marginTop: 8 }} onSubmit={(e) => { e.preventDefault(); void act("complete", { good_quantity: done.good, rejected_quantity: done.rejected, conversion_cost: done.conversion }); }}>
            <div><label htmlFor={`c-g-${o.id}`}>Good units made *</label><input id={`c-g-${o.id}`} required inputMode="decimal" value={done.good} onChange={(e) => setDone({ ...done, good: e.target.value })} /></div>
            <div><label htmlFor={`c-r-${o.id}`}>Rejected units</label><input id={`c-r-${o.id}`} inputMode="decimal" value={done.rejected} onChange={(e) => setDone({ ...done, rejected: e.target.value })} /></div>
            <div><label htmlFor={`c-c-${o.id}`}>Labour and overhead</label><input id={`c-c-${o.id}`} inputMode="decimal" value={done.conversion} onChange={(e) => setDone({ ...done, conversion: e.target.value })} /></div>
            <button type="submit" disabled={busy}>Complete order</button>
          </form>
          {o.requires_quality_check && <p className="muted">This recipe needs a passed quality check before the order can be completed.</p>}
        </>)}
      {o.status === "completed" && <p>Made {trimDecimal(o.good_quantity)} at {money(o.unit_cost ?? "0")} each (materials {money(o.materials_cost)} + labour and overhead {money(o.conversion_cost)}).
        {can("manufacturing.order.complete") && <> <button className="secondary" disabled={busy} onClick={() => void withReason("reverse-completion", "Why is this completion being reversed?")}>Reverse completion</button></>}</p>}
      {(o.status === "draft") && can("manufacturing.order.manage") && <p><button disabled={busy} onClick={() => void act("release")}>Release order</button></p>}
      {["draft", "released", "in_progress"].includes(o.status) && can("manufacturing.order.manage") && <p><button className="secondary" disabled={busy} onClick={() => void withReason("cancel", `Why is ${o.reference} being cancelled?`)}>Cancel order</button></p>}
    </div>
  );
}

export function ProductionOrdersPage() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Order>("/manufacturing/orders/");
  const [creating, setCreating] = useState(false); const [setup, setSetup] = useState(false); const [openId, setOpenId] = useState<number | null>(null);
  return (
    <>
      <h1>Production orders</h1>
      {error && <p className="error">{error}</p>}
      {creating && can("manufacturing.order.manage") && <NewOrder onCancel={() => setCreating(false)} onDone={async () => { setCreating(false); await reload(); }} />}
      {setup && can("manufacturing.setup.manage") && <AccountsSetup onClose={() => setSetup(false)} />}
      <p style={{ display: "flex", gap: 8 }}>
        {can("manufacturing.order.manage") && !creating && <button onClick={() => setCreating(true)}>New production order</button>}
        {can("manufacturing.setup.manage") && !setup && <button className="secondary" onClick={() => setSetup(true)}>Accounts</button>}
      </p>
      <table>
        <thead><tr><th>Reference</th><th>Recipe</th><th>Makes</th><th>Planned</th><th>Status</th><th>Materials</th><th /></tr></thead>
        <tbody>
          {rows.map((o) => (
            <Fragment key={o.id}>
              <tr><td>{o.reference}</td><td>{o.bom_code}</td><td>{o.output_sku}</td><td>{trimDecimal(o.planned_quantity)}</td><td><span className={`badge ${o.status}`}>{label(o.status)}</span></td><td>{money(o.materials_cost)}</td>
                <td><button className="secondary" aria-label={`${openId === o.id ? "Hide" : "Open"} ${o.reference}`} onClick={() => setOpenId(openId === o.id ? null : o.id)}>{openId === o.id ? "Hide" : "Open"}</button></td></tr>
              {openId === o.id && <tr><td colSpan={7}><OrderDetail o={o} reload={reload} /></td></tr>}
            </Fragment>))}
          {!loading && rows.length === 0 && !error && <tr><td colSpan={7} className="muted">No production orders yet.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
