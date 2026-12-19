import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../lib/api";
import type { Page } from "../lib/api";
import { useAuth } from "../lib/auth";
import { cacheGet, cachePut, discard, enqueue, flush, waiting, type QueuedCall } from "../lib/outbox";
import ScanInput from "../components/ScanInput";

/** Phone screens for the warehouse worker and the driver: pick, count, deliver. Big buttons, one job at a time, and they keep working with no signal. */

const isNetwork = (e: unknown) => e instanceof TypeError;
const refusal = (e: unknown) => (e instanceof ApiError && e.status >= 400 && e.status < 500 ? e.message : null);
const send = async (path: string, body: unknown) => { await api(path, { method: "POST", json: body }); };

function useSync() {
  const [online, setOnline] = useState(() => navigator.onLine);
  const [queue, setQueue] = useState<QueuedCall[]>([]);
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => setQueue(await waiting()), []);
  const sync = useCallback(async () => {
    setBusy(true);
    try { const r = await flush(send, isNetwork, refusal); setOnline(!r.offline); }
    finally { setBusy(false); await refresh(); }
  }, [refresh]);
  useEffect(() => {
    const up = () => { setOnline(true); void sync(); }; const down = () => setOnline(false);
    window.addEventListener("online", up); window.addEventListener("offline", down);
    void sync();
    return () => { window.removeEventListener("online", up); window.removeEventListener("offline", down); };
  }, [sync]);
  return { online, queue, busy, sync, refresh };
}

type SyncState = ReturnType<typeof useSync>;

function SyncBar({ s }: { s: SyncState }) {
  const failed = s.queue.filter((c) => c.error);
  const waitingCount = s.queue.length - failed.length;
  return (
    <div className="card" aria-label="Sync status" style={{ marginBottom: 12 }}>
      <p style={{ margin: 0 }}>
        <strong>{s.online ? "Online" : "Offline: your work is saved on this phone"}</strong>
        {waitingCount > 0 && <> · {waitingCount} waiting to send</>}
        {" "}<button className="secondary" onClick={() => void s.sync()} disabled={s.busy || !s.online}>Send now</button>
      </p>
      {failed.map((c) => (
        <p key={c.id} role="alert" className="error" style={{ margin: "8px 0 0" }}>
          {c.label} was refused: {c.error}{" "}
          <button className="secondary" onClick={() => void discard(c.id!).then(s.refresh)}>Discard</button>
        </p>
      ))}
    </div>
  );
}

/** Get a list from the server and keep a copy; with no signal, show the copy. */
function useCachedList<T>(key: string, path: string) {
  const [rows, setRows] = useState<T[]>([]); const [fromCopy, setFromCopy] = useState(false); const [error, setError] = useState(""); const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    setLoading(true); setError("");
    try { const r = await api<Page<T>>(path); setRows(r.results); setFromCopy(false); await cachePut(key, r.results); }
    catch (e) {
      if (isNetwork(e)) { setRows((await cacheGet<T[]>(key)) ?? []); setFromCopy(true); }
      else setError(e instanceof Error ? e.message : "Failed");
    } finally { setLoading(false); }
  }, [key, path]);
  useEffect(() => { void load(); }, [load]);
  return { rows, setRows, fromCopy, error, loading, load };
}

const num = (v: string | number | null | undefined) => Number(v ?? 0);
const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

export function WorkHub() {
  const { can } = useAuth();
  const s = useSync();
  return (
    <>
      <h1>Phone work</h1>
      <SyncBar s={s} />
      <div className="grid">
        {can("sales.pick.manage") && <Link className="card work-tile" to="/work/pick"><h2>Pick</h2><p className="muted">Take goods for an order from the bins.</p></Link>}
        {can("inventory.count.manage") && <Link className="card work-tile" to="/work/count"><h2>Count</h2><p className="muted">Count stock in a location.</p></Link>}
        {can("sales.pick.deliver") && <Link className="card work-tile" to="/work/deliver"><h2>Deliver</h2><p className="muted">Hand goods to the customer and record who received them.</p></Link>}
      </div>
    </>
  );
}

// ---- pick -----------------------------------------------------------------------------------------------------------
interface Bin { location: string; quantity: string }
interface PLine { line_no: number; variant: number; sku: string; name: string; quantity: string; picked: string | null; bins: Bin[] }
interface Pick { id: number; reference: string; status: string; order_reference: string; customer_name: string; lines: PLine[] }

export function PickWork() {
  const s = useSync();
  const lists = useCachedList<Pick>("work-pick", "/sales/pick-lists/?status=open");
  const [open, setOpen] = useState<Pick | null>(null);
  const [got, setGot] = useState<Record<number, number>>({});
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const [msg, setMsg] = useState("");

  async function start(p: Pick) {
    setOpen(p); setMsg("");
    const draft = await cacheGet<Record<number, number>>(`pickdraft-${p.id}`);
    setGot(draft ?? Object.fromEntries(p.lines.map((l) => [l.line_no, num(l.picked)])));
  }
  function change(next: Record<number, number>) { setGot(next); if (open) void cachePut(`pickdraft-${open.id}`, next); }
  function scan(code: string) {
    const ln = open?.lines.find((l) => same(l.sku, code));
    if (!ln) { setMsg(`${code} is not on this list.`); return; }
    if ((got[ln.line_no] ?? 0) >= num(ln.quantity)) { setMsg(`${ln.sku}: already have all ${ln.quantity}.`); return; }
    setMsg(`${ln.sku} picked.`); change({ ...got, [ln.line_no]: (got[ln.line_no] ?? 0) + 1 });
  }
  async function finish() {
    if (!open) return;
    const short = open.lines.filter((l) => (got[l.line_no] ?? 0) < num(l.quantity));
    if (short.some((l) => !(reasons[l.line_no] ?? "").trim())) { setMsg("Say why each short line is short."); return; }
    await enqueue({ label: `Pick ${open.reference}`, path: `/sales/pick-lists/${open.id}/picks/`, body: { entries: open.lines.map((l) => ({ line_no: l.line_no, picked: String(got[l.line_no] ?? 0), short_reason: (got[l.line_no] ?? 0) < num(l.quantity) ? reasons[l.line_no] : "" })) } });
    await enqueue({ label: `Confirm ${open.reference} picked`, path: `/sales/pick-lists/${open.id}/picked/`, body: {} });
    await cachePut(`pickdraft-${open.id}`, undefined);
    lists.setRows(lists.rows.filter((p) => p.id !== open.id)); setOpen(null); setMsg(`${open.reference} done.`);
    await s.refresh(); void s.sync();
  }

  if (open) {
    return (
      <>
        <h1>Pick {open.reference}</h1>
        <SyncBar s={s} />
        <p className="muted">{open.customer_name} · {open.order_reference}</p>
        <ScanInput label="Scan an item" onScan={scan} autoFocus />
        {msg && <p role="status">{msg}</p>}
        {open.lines.map((l) => {
          const have = got[l.line_no] ?? 0; const want = num(l.quantity); const done = have >= want;
          return (
            <div className="card work-line" key={l.line_no}>
              <h2>{l.sku} <span className="badge">{done ? "Done" : `${have} of ${want}`}</span></h2>
              <p>{l.name}</p>
              <p className="muted">{l.bins.length ? l.bins.map((b) => `${b.location} (${b.quantity})`).join(", ") : "No bin shown"}</p>
              <label htmlFor={`pq-${l.line_no}`}>Picked</label>
              <input id={`pq-${l.line_no}`} inputMode="decimal" value={have} onChange={(e) => change({ ...got, [l.line_no]: Math.max(0, num(e.target.value)) })} />
              {have < want && <><label htmlFor={`pr-${l.line_no}`}>Why short?</label>
                <input id={`pr-${l.line_no}`} value={reasons[l.line_no] ?? ""} maxLength={200} onChange={(e) => setReasons({ ...reasons, [l.line_no]: e.target.value })} /></>}
            </div>
          );
        })}
        <p style={{ display: "flex", gap: 8 }}><button onClick={() => void finish()}>Finish picking</button><button className="secondary" onClick={() => setOpen(null)}>Back</button></p>
      </>
    );
  }
  return (
    <>
      <h1>Pick</h1>
      <SyncBar s={s} />
      {lists.fromCopy && <p className="muted">Showing the lists saved on this phone.</p>}
      {lists.error && <p role="alert" className="error">{lists.error}</p>}
      {msg && <p role="status">{msg}</p>}
      {lists.rows.map((p) => (
        <button key={p.id} className="card work-tile" onClick={() => void start(p)} aria-label={`Open ${p.reference}`}>
          <strong>{p.reference}</strong><br />{p.customer_name} · {p.lines.length} lines
        </button>
      ))}
      {!lists.loading && lists.rows.length === 0 && <p className="muted">No pick lists waiting.</p>}
    </>
  );
}

// ---- count ----------------------------------------------------------------------------------------------------------
interface CLine { line_no: number; variant: number; sku: string; name: string; batch: number | null; counted: string | null }
interface Count { id: number; reference: string; status: string; blind: boolean; location_code: string; lines: CLine[] }

export function CountWork() {
  const s = useSync();
  const lists = useCachedList<Count>("work-count", "/inventory/counts/");
  const [open, setOpen] = useState<Count | null>(null);
  const [counted, setCounted] = useState<Record<number, string>>({});
  const [msg, setMsg] = useState("");
  const todo = lists.rows.filter((c) => c.status === "open");

  async function start(c: Count) {
    setOpen(c); setMsg("");
    const draft = await cacheGet<Record<number, string>>(`countdraft-${c.id}`);
    setCounted(draft ?? Object.fromEntries(c.lines.filter((l) => l.counted !== null).map((l) => [l.line_no, l.counted as string])));
  }
  function change(next: Record<number, string>) { setCounted(next); if (open) void cachePut(`countdraft-${open.id}`, next); }
  function scan(code: string) {
    const ln = open?.lines.find((l) => same(l.sku, code));
    if (!ln) { setMsg(`${code} is not on this count.`); return; }
    change({ ...counted, [ln.line_no]: String(num(counted[ln.line_no]) + 1) }); setMsg(`${ln.sku}: ${num(counted[ln.line_no]) + 1}`);
  }
  async function finish(e: FormEvent) {
    e.preventDefault();
    if (!open) return;
    const entries = open.lines.filter((l) => (counted[l.line_no] ?? "") !== "").map((l) => ({ variant: l.variant, counted: counted[l.line_no], batch: l.batch }));
    if (entries.length === 0) { setMsg("Count at least one item."); return; }
    await enqueue({ label: `Count ${open.reference}`, path: `/inventory/counts/${open.id}/counts/`, body: { entries } });
    await cachePut(`countdraft-${open.id}`, undefined);
    lists.setRows(lists.rows.filter((c) => c.id !== open.id)); setOpen(null); setMsg(`${open.reference} counted.`);
    await s.refresh(); void s.sync();
  }

  if (open) {
    return (
      <form onSubmit={(e) => void finish(e)} aria-label="Count">
        <h1>Count {open.reference}</h1>
        <SyncBar s={s} />
        <p className="muted">{open.location_code}{open.blind ? " · blind count: expected quantities are hidden" : ""}</p>
        <ScanInput label="Scan an item" onScan={scan} autoFocus />
        {msg && <p role="status">{msg}</p>}
        {open.lines.map((l) => (
          <div className="card work-line" key={l.line_no}>
            <h2>{l.sku}</h2><p>{l.name}</p>
            <label htmlFor={`cq-${l.line_no}`}>Counted</label>
            <input id={`cq-${l.line_no}`} inputMode="decimal" value={counted[l.line_no] ?? ""} onChange={(e) => change({ ...counted, [l.line_no]: e.target.value })} />
          </div>
        ))}
        <p style={{ display: "flex", gap: 8 }}><button type="submit">Finish counting</button><button type="button" className="secondary" onClick={() => setOpen(null)}>Back</button></p>
      </form>
    );
  }
  return (
    <>
      <h1>Count</h1>
      <SyncBar s={s} />
      {lists.fromCopy && <p className="muted">Showing the counts saved on this phone.</p>}
      {lists.error && <p role="alert" className="error">{lists.error}</p>}
      {msg && <p role="status">{msg}</p>}
      {todo.map((c) => <button key={c.id} className="card work-tile" onClick={() => void start(c)} aria-label={`Open ${c.reference}`}><strong>{c.reference}</strong><br />{c.location_code} · {c.lines.length} items</button>)}
      {!lists.loading && todo.length === 0 && <p className="muted">No counts waiting.</p>}
    </>
  );
}

// ---- deliver --------------------------------------------------------------------------------------------------------
interface Drop { id: number; reference: string; order_reference: string; customer_name: string; delivery_address: string; packages: number | null; carrier: string }

export function DeliverWork() {
  const s = useSync();
  const lists = useCachedList<Drop>("work-deliver", "/sales/pick-lists/?status=dispatched");
  const [open, setOpen] = useState<Drop | null>(null);
  const [who, setWho] = useState(""); const [note, setNote] = useState(""); const [msg, setMsg] = useState("");

  async function confirm(e: FormEvent) {
    e.preventDefault();
    if (!open) return;
    if (!who.trim()) { setMsg("Enter who received the goods."); return; }
    await enqueue({ label: `Delivery ${open.reference}`, path: `/sales/pick-lists/${open.id}/deliver/`, body: { received_by: who.trim(), note: note.trim(), delivered_at: new Date().toISOString() } });
    lists.setRows(lists.rows.filter((d) => d.id !== open.id)); setMsg(`${open.reference} delivered.`); setOpen(null); setWho(""); setNote("");
    await s.refresh(); void s.sync();
  }

  if (open) {
    return (
      <form onSubmit={(e) => void confirm(e)} aria-label="Confirm delivery">
        <h1>Deliver {open.reference}</h1>
        <SyncBar s={s} />
        <div className="card"><p><strong>{open.customer_name}</strong></p><p>{open.delivery_address || "No address on the order"}</p><p className="muted">{open.packages ?? "?"} package(s)</p></div>
        <label htmlFor="d-who">Who received it? *</label>
        <input id="d-who" required value={who} maxLength={200} onChange={(e) => setWho(e.target.value)} />
        <label htmlFor="d-note">Note</label>
        <input id="d-note" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
        {msg && <p role="alert" className="error">{msg}</p>}
        <p style={{ display: "flex", gap: 8 }}><button type="submit">Confirm delivered</button><button type="button" className="secondary" onClick={() => setOpen(null)}>Back</button></p>
      </form>
    );
  }
  return (
    <>
      <h1>Deliver</h1>
      <SyncBar s={s} />
      {lists.fromCopy && <p className="muted">Showing the deliveries saved on this phone.</p>}
      {lists.error && <p role="alert" className="error">{lists.error}</p>}
      {msg && <p role="status">{msg}</p>}
      {lists.rows.map((d) => <button key={d.id} className="card work-tile" onClick={() => { setOpen(d); setMsg(""); }} aria-label={`Open ${d.reference}`}><strong>{d.customer_name}</strong><br />{d.delivery_address || d.order_reference}</button>)}
      {!lists.loading && lists.rows.length === 0 && <p className="muted">Nothing to deliver.</p>}
    </>
  );
}
