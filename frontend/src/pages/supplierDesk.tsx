import { useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label } from "../lib/format";
import { useList } from "../components/useList";
import { co, Empty, Err, today, useAct } from "./deskKit";

interface Doc { id: number; doc_type: string; number: string; expires_on: string | null }
interface Contract { id: number; reference: string; start_date: string; end_date: string | null }
interface Profile { id: number; supplier: number; supplier_name: string; status: string; tax_id: string; submitted_by: number | null; suspended_reason: string; documents?: Doc[]; contracts?: Contract[] }
interface Sup { id: number; code: string; name: string }
interface Card { on_time_rate: string | null; fill_rate: string | null; quality_pass_rate: string | null; overall: string | null; receipts_with_due_date: number; inspections: number }
const pct = (v: string | null) => (v === null ? "No data yet" : `${Number(v)}%`);

export function SupplierProfilesPage() {
  const { can, companyId, me } = useAuth();
  const list = useList<Profile>(`/suppliers/profiles/${co(companyId)}`);
  const sups = useList<Sup>(`/purchasing/suppliers/?company=${companyId ?? 0}&page_size=200`);
  const [open, setOpen] = useState<Profile | null>(null); const [card, setCard] = useState<Card | null>(null);
  const [supplier, setSupplier] = useState(""); const [doc, setDoc] = useState({ doc_type: "", number: "", expires_on: "" }); const [con, setCon] = useState({ reference: "", start_date: today(), end_date: "" });
  const [reason, setReason] = useState(""); const [err, setErr] = useState("");
  const { act, msg } = useAct(list.reload);
  async function show(p: Profile) {
    setErr(""); try { setOpen(await api<Profile>(`/suppliers/profiles/${p.id}/`)); setCard(await api<Card>(`/suppliers/scorecard/${p.supplier}/${co(companyId)}`)); } catch (x) { setErr(errorText(x)); }
  }
  async function step(p: Profile, s: string, json?: unknown) { if (await act(`/suppliers/profiles/${p.id}/${s}/`, "POST", json)) await show(p); }
  async function start(e: FormEvent) { e.preventDefault(); if (await act("/suppliers/profiles/", "POST", { company: companyId, supplier: Number(supplier) })) setSupplier(""); }
  const manage = can("suppliers.profile.manage"), approve = can("suppliers.profile.approve");
  return (
    <>
      <h1>Supplier management</h1>
      <p className="muted">Onboard a supplier with its documents, then someone other than the submitter approves it. Scores are worked out from deliveries and inspections; nobody types them.</p>
      <Err msg={list.error || msg || err} />
      {manage && <form className="card" onSubmit={start} aria-label="Start supplier profile" style={{ marginBottom: 16 }}>
        <label htmlFor="sp-s">Supplier *</label>
        <select id="sp-s" required value={supplier} onChange={(e) => setSupplier(e.target.value)}><option value="">Select…</option>{sups.rows.filter((s) => !list.rows.some((p) => p.supplier === s.id)).map((s) => <option key={s.id} value={s.id}>{s.code} {s.name}</option>)}</select> <button>Start profile</button></form>}
      <table>
        <thead><tr><th>Supplier</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{list.rows.map((p) => <tr key={p.id}><td>{p.supplier_name}</td><td><span className={`badge ${p.status === "approved" ? "approved" : p.status === "suspended" ? "cancelled" : "pending"}`}>{label(p.status)}</span></td><td><button aria-label={`Open ${p.supplier_name}`} onClick={() => void show(p)}>Open</button></td></tr>)}
          <Empty show={!list.loading && list.rows.length === 0} cols={3} text="No supplier profiles yet." /></tbody>
      </table>
      {open && (
        <section className="card" aria-label={`Profile of ${open.supplier_name}`} style={{ marginTop: 16 }}>
          <h2>{open.supplier_name}</h2>
          {card && <p>On-time deliveries: <strong>{pct(card.on_time_rate)}</strong> · Quantity received: <strong>{pct(card.fill_rate)}</strong> · Inspections passed: <strong>{pct(card.quality_pass_rate)}</strong> · Overall: <strong>{pct(card.overall)}</strong></p>}
          <h3>Documents</h3>
          <ul>{(open.documents ?? []).map((d) => <li key={d.id}>{d.doc_type} {d.number}{d.expires_on ? ` · expires ${d.expires_on}` : ""}</li>)}{(open.documents ?? []).length === 0 && <li className="muted">None yet.</li>}</ul>
          {manage && <form onSubmit={(e) => { e.preventDefault(); void act(`/suppliers/profiles/${open.id}/documents/`, "POST", { doc_type: doc.doc_type, number: doc.number, expires_on: doc.expires_on || null }).then(async (ok) => { if (ok) await show(open); }); }} aria-label="Add document">
            <input aria-label="Document type" required placeholder="Document type" value={doc.doc_type} onChange={(e) => setDoc({ ...doc, doc_type: e.target.value })} /> <input aria-label="Document number" placeholder="Number" value={doc.number} onChange={(e) => setDoc({ ...doc, number: e.target.value })} /> <input aria-label="Expires on" type="date" value={doc.expires_on} onChange={(e) => setDoc({ ...doc, expires_on: e.target.value })} /> <button>Add document</button></form>}
          <h3>Contracts</h3>
          <ul>{(open.contracts ?? []).map((c) => <li key={c.id}>{c.reference} · {c.start_date} to {c.end_date ?? "open"}</li>)}{(open.contracts ?? []).length === 0 && <li className="muted">None yet.</li>}</ul>
          {manage && <form onSubmit={(e) => { e.preventDefault(); void act(`/suppliers/profiles/${open.id}/contracts/`, "POST", { reference: con.reference, start_date: con.start_date, end_date: con.end_date || null }).then(async (ok) => { if (ok) await show(open); }); }} aria-label="Add contract">
            <input aria-label="Contract reference" required placeholder="Reference" value={con.reference} onChange={(e) => setCon({ ...con, reference: e.target.value })} /> <input aria-label="Starts" type="date" required value={con.start_date} onChange={(e) => setCon({ ...con, start_date: e.target.value })} /> <input aria-label="Ends" type="date" value={con.end_date} onChange={(e) => setCon({ ...con, end_date: e.target.value })} /> <button>Add contract</button></form>}
          <p style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {manage && ["draft", "suspended"].includes(open.status) && <button onClick={() => void step(open, "submit")}>Submit for approval</button>}
            {approve && open.status === "submitted" && open.submitted_by !== me?.id && <button onClick={() => void step(open, "approve")}>Approve supplier</button>}
            {open.status === "submitted" && open.submitted_by === me?.id && <span className="muted">Waiting for someone else to approve</span>}
            {approve && open.status === "approved" && <><input aria-label="Reason for suspending" placeholder="Reason" value={reason} onChange={(e) => setReason(e.target.value)} /><button onClick={() => void step(open, "suspend", { reason })}>Suspend</button></>}
          </p>
          {open.suspended_reason && <p className="muted">Suspended: {open.suspended_reason}</p>}
        </section>)}
    </>
  );
}
