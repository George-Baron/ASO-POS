import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { errorText } from "../lib/errors";
import { useAuth } from "../lib/auth";
import { label } from "../lib/format";
import { useList } from "../components/useList";
import { co, Empty, Err, today, useAct } from "./deskKit";

interface Person { id: number; code: string; full_name: string; department: string; job_title: string; phone: string; start_date: string; is_active: boolean }
function useStaff() { const { companyId, can } = useAuth(); return useList<Person>(can("hr.directory.view") ? `/hr/directory/${co(companyId)}` : "/hr/directory/?company=0"); }
function PersonSelect({ id, rows, value, onChange }: { id: string; rows: Person[]; value: string; onChange: (v: string) => void }) {
  return <select id={id} required value={value} onChange={(e) => onChange(e.target.value)}><option value="">Select…</option>{rows.filter((p) => p.is_active).map((p) => <option key={p.id} value={p.id}>{p.code} {p.full_name}</option>)}</select>;
}

export function DirectoryPage() {
  const staff = useStaff();
  return (
    <>
      <h1>Staff directory</h1>
      <p className="muted">Who works here. Pay and bank details are not shown on this screen.</p>
      <Err msg={staff.error} />
      <table><thead><tr><th>Code</th><th>Name</th><th>Department</th><th>Job title</th><th>Phone</th><th>Started</th></tr></thead>
        <tbody>{staff.rows.map((p) => <tr key={p.id}><td>{p.code}</td><td>{p.full_name}{!p.is_active && <span className="muted"> (left)</span>}</td><td>{p.department}</td><td>{p.job_title}</td><td>{p.phone}</td><td>{p.start_date}</td></tr>)}<Empty show={!staff.loading && staff.rows.length === 0} cols={6} text="No staff yet. People are added under Employees." /></tbody></table>
    </>
  );
}

interface Att { id: number; employee_name: string; work_date: string; clock_in: string; clock_out: string | null; hours: string | null }
export function AttendancePage() {
  const { companyId } = useAuth(); const staff = useStaff();
  const att = useList<Att>(`/hr/attendance/${co(companyId)}`); const { act, msg } = useAct(att.reload);
  const [f, setF] = useState({ employee: "", work_date: today(), cin: "08:00", cout: "" });
  async function save(e: FormEvent) {
    e.preventDefault();
    await act("/hr/attendance/", "POST", { employee: Number(f.employee), work_date: f.work_date, clock_in: new Date(`${f.work_date}T${f.cin}`).toISOString(), clock_out: f.cout ? new Date(`${f.work_date}T${f.cout}`).toISOString() : null });
  }
  return (
    <>
      <h1>Attendance</h1>
      <p className="muted">One record per person per day. Saving the same day again sets the clock-out or corrects the times.</p>
      <Err msg={att.error || msg} />
      <form className="card" onSubmit={save} aria-label="Record attendance" style={{ marginBottom: 16 }}><div className="grid">
        <div><label htmlFor="a-e">Employee *</label><PersonSelect id="a-e" rows={staff.rows} value={f.employee} onChange={(v) => setF({ ...f, employee: v })} /></div>
        <div><label htmlFor="a-d">Date *</label><input id="a-d" type="date" required value={f.work_date} onChange={(e) => setF({ ...f, work_date: e.target.value })} /></div>
        <div><label htmlFor="a-i">Clock in *</label><input id="a-i" type="time" required value={f.cin} onChange={(e) => setF({ ...f, cin: e.target.value })} /></div>
        <div><label htmlFor="a-o">Clock out</label><input id="a-o" type="time" value={f.cout} onChange={(e) => setF({ ...f, cout: e.target.value })} /></div></div><p><button>Save</button></p></form>
      <table><thead><tr><th>Date</th><th>Employee</th><th>In</th><th>Out</th><th>Hours</th></tr></thead>
        <tbody>{att.rows.map((r) => <tr key={r.id}><td>{r.work_date}</td><td>{r.employee_name}</td><td>{r.clock_in.slice(11, 16)}</td><td>{r.clock_out ? r.clock_out.slice(11, 16) : ""}</td><td>{r.hours ?? ""}</td></tr>)}<Empty show={!att.loading && att.rows.length === 0} cols={5} text="No attendance recorded yet." /></tbody></table>
    </>
  );
}

interface LType { id: number; name: string; days_per_year: string; is_active: boolean }
interface LReq { id: number; employee_name: string; leave_type: number; start_date: string; end_date: string; days: string; status: string }
export function LeavePage() {
  const { can, companyId } = useAuth(); const staff = useStaff();
  const types = useList<LType>(`/hr/leave-types/${co(companyId)}`); const reqs = useList<LReq>(`/hr/leave-requests/${co(companyId)}`);
  const { act, msg } = useAct(types.reload, reqs.reload);
  const [t, setT] = useState({ name: "", days_per_year: "" }); const [f, setF] = useState({ employee: "", leave_type: "", start_date: today(), end_date: today(), days: "1" });
  return (
    <>
      <h1>Leave</h1>
      <p className="muted">You set the leave types and yearly days. A request waits for approval by someone other than the person who asked, and counts against the balance while it waits.</p>
      <Err msg={types.error || reqs.error || msg} />
      {can("hr.leave.manage") && <form className="card" onSubmit={(e) => { e.preventDefault(); void act("/hr/leave-types/", "POST", { company: companyId, ...t }).then((ok) => ok && setT({ name: "", days_per_year: "" })); }} aria-label="New leave type" style={{ marginBottom: 16 }}>
        <div className="grid"><div><label htmlFor="l-n">Leave type *</label><input id="l-n" required value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} /></div>
          <div><label htmlFor="l-d">Days per year *</label><input id="l-d" required inputMode="decimal" value={t.days_per_year} onChange={(e) => setT({ ...t, days_per_year: e.target.value })} /></div></div><p><button>Save leave type</button></p></form>}
      {can("hr.leave.request") && <form className="card" onSubmit={(e) => { e.preventDefault(); void act("/hr/leave-requests/", "POST", { ...f, employee: Number(f.employee), leave_type: Number(f.leave_type) }); }} aria-label="Ask for leave" style={{ marginBottom: 16 }}><div className="grid">
        <div><label htmlFor="q-e">Employee *</label><PersonSelect id="q-e" rows={staff.rows} value={f.employee} onChange={(v) => setF({ ...f, employee: v })} /></div>
        <div><label htmlFor="q-t">Leave type *</label><select id="q-t" required value={f.leave_type} onChange={(e) => setF({ ...f, leave_type: e.target.value })}><option value="">Select…</option>{types.rows.filter((x) => x.is_active).map((x) => <option key={x.id} value={x.id}>{x.name} ({Number(x.days_per_year)} days a year)</option>)}</select></div>
        <div><label htmlFor="q-s">From *</label><input id="q-s" type="date" required value={f.start_date} onChange={(e) => setF({ ...f, start_date: e.target.value })} /></div>
        <div><label htmlFor="q-u">To *</label><input id="q-u" type="date" required value={f.end_date} onChange={(e) => setF({ ...f, end_date: e.target.value })} /></div>
        <div><label htmlFor="q-n">Working days *</label><input id="q-n" required inputMode="decimal" value={f.days} onChange={(e) => setF({ ...f, days: e.target.value })} /></div></div><p><button>Ask for leave</button></p></form>}
      <table><thead><tr><th>Employee</th><th>Type</th><th>From</th><th>To</th><th>Days</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{reqs.rows.map((r) => <tr key={r.id}><td>{r.employee_name}</td><td>{types.rows.find((x) => x.id === r.leave_type)?.name}</td><td>{r.start_date}</td><td>{r.end_date}</td><td>{Number(r.days)}</td><td>{label(r.status)}</td>
          <td>{["pending", "approved"].includes(r.status) && can("hr.leave.request") && <button aria-label={`Cancel leave for ${r.employee_name} from ${r.start_date}`} onClick={() => void act(`/hr/leave-requests/${r.id}/cancel/`, "POST")}>Cancel</button>}</td></tr>)}<Empty show={!reqs.loading && reqs.rows.length === 0} cols={7} text="No leave requests yet." /></tbody></table>
    </>
  );
}

interface Cand { id: number; full_name: string; phone: string; stage: string }
interface Vac { id: number; title: string; openings: number; status: string; candidates: Cand[] }
const STAGES = ["applied", "screening", "interview", "offer", "hired", "rejected"];
export function RecruitmentPage() {
  const { companyId } = useAuth();
  const vac = useList<Vac>(`/hr/vacancies/${co(companyId)}`); const { act, msg } = useAct(vac.reload);
  const [v, setV] = useState({ title: "", openings: "1" }); const [c, setC] = useState<Record<number, string>>({});
  return (
    <>
      <h1>Recruitment</h1>
      <Err msg={vac.error || msg} />
      <form className="card" onSubmit={(e) => { e.preventDefault(); void act("/hr/vacancies/", "POST", { company: companyId, title: v.title, openings: Number(v.openings) }).then((ok) => ok && setV({ title: "", openings: "1" })); }} aria-label="New vacancy" style={{ marginBottom: 16 }}>
        <div className="grid"><div><label htmlFor="v-t">Job title *</label><input id="v-t" required value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} /></div>
          <div><label htmlFor="v-o">Openings *</label><input id="v-o" required type="number" min={1} value={v.openings} onChange={(e) => setV({ ...v, openings: e.target.value })} /></div></div><p><button>Open vacancy</button></p></form>
      {vac.rows.map((x) => (
        <section key={x.id} className="card" style={{ marginBottom: 12 }} aria-label={`Vacancy ${x.title}`}>
          <h2>{x.title} <span className="muted">({x.openings} opening{x.openings === 1 ? "" : "s"}, {x.status})</span></h2>
          <table><thead><tr><th>Candidate</th><th>Phone</th><th>Stage</th></tr></thead>
            <tbody>{x.candidates.map((k) => <tr key={k.id}><td>{k.full_name}</td><td>{k.phone}</td>
              <td>{["hired", "rejected"].includes(k.stage) ? label(k.stage) : <select aria-label={`Stage of ${k.full_name}`} value={k.stage} onChange={(e) => void act(`/hr/candidates/${k.id}/stage/`, "POST", { stage: e.target.value })}>{STAGES.map((s) => <option key={s} value={s}>{label(s)}</option>)}</select>}</td></tr>)}<Empty show={x.candidates.length === 0} cols={3} text="No candidates yet." /></tbody></table>
          {x.status === "open" && <form onSubmit={(e) => { e.preventDefault(); void act(`/hr/vacancies/${x.id}/candidates/`, "POST", { full_name: c[x.id] }).then((ok) => ok && setC({ ...c, [x.id]: "" })); }} aria-label={`Add candidate to ${x.title}`}>
            <input aria-label={`Candidate name for ${x.title}`} required placeholder="Candidate name" value={c[x.id] ?? ""} onChange={(e) => setC({ ...c, [x.id]: e.target.value })} /> <button>Add candidate</button> <button type="button" onClick={() => void act(`/hr/vacancies/${x.id}/close/`, "POST")}>Close vacancy</button></form>}
        </section>))}
      {!vac.loading && vac.rows.length === 0 && <p className="muted">No vacancies yet.</p>}
    </>
  );
}

interface Course { id: number; name: string; valid_months: number | null }
interface TRec { id: number; employee_name: string; course: number; completed_on: string; expires_on: string | null }
export function TrainingPage() {
  const { companyId } = useAuth(); const staff = useStaff();
  const data = useTraining(companyId); const { act, msg } = useAct(data.reload);
  const [c, setC] = useState({ name: "", valid_months: "" }); const [r, setR] = useState({ employee: "", course: "", completed_on: today() });
  return (
    <>
      <h1>Training</h1>
      <p className="muted">Courses and who has done them. If a course certificate lasts a set number of months, the expiry date is worked out for you.</p>
      <Err msg={data.error || msg} />
      <form className="card" onSubmit={(e) => { e.preventDefault(); void act("/hr/training/", "POST", { company: companyId, name: c.name, valid_months: c.valid_months ? Number(c.valid_months) : null }).then((ok) => ok && setC({ name: "", valid_months: "" })); }} aria-label="New course" style={{ marginBottom: 16 }}>
        <div className="grid"><div><label htmlFor="t-n">Course *</label><input id="t-n" required value={c.name} onChange={(e) => setC({ ...c, name: e.target.value })} /></div>
          <div><label htmlFor="t-m">Certificate lasts (months)</label><input id="t-m" type="number" min={1} value={c.valid_months} onChange={(e) => setC({ ...c, valid_months: e.target.value })} /></div></div><p><button>Save course</button></p></form>
      <form className="card" onSubmit={(e) => { e.preventDefault(); void act("/hr/training/records/", "POST", { employee: Number(r.employee), course: Number(r.course), completed_on: r.completed_on }); }} aria-label="Record training" style={{ marginBottom: 16 }}>
        <div className="grid"><div><label htmlFor="r-e">Employee *</label><PersonSelect id="r-e" rows={staff.rows} value={r.employee} onChange={(v) => setR({ ...r, employee: v })} /></div>
          <div><label htmlFor="r-c">Course *</label><select id="r-c" required value={r.course} onChange={(e) => setR({ ...r, course: e.target.value })}><option value="">Select…</option>{data.courses.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
          <div><label htmlFor="r-d">Completed on *</label><input id="r-d" type="date" required value={r.completed_on} onChange={(e) => setR({ ...r, completed_on: e.target.value })} /></div></div><p><button>Record training</button></p></form>
      <table><thead><tr><th>Employee</th><th>Course</th><th>Done</th><th>Expires</th></tr></thead>
        <tbody>{data.records.map((x) => <tr key={x.id}><td>{x.employee_name}</td><td>{data.courses.find((k) => k.id === x.course)?.name}</td><td>{x.completed_on}</td><td>{x.expires_on ?? ""}</td></tr>)}<Empty show={!data.loading && data.records.length === 0} cols={4} text="No training recorded yet." /></tbody></table>
    </>
  );
}
function useTraining(companyId: number | null) {
  const [d, setD] = useState<{ courses: Course[]; records: TRec[] }>({ courses: [], records: [] }); const [error, setError] = useState(""); const [loading, setLoading] = useState(true);
  const reload = useCallback(async () => {
    try { setD(await api<{ courses: Course[]; records: TRec[] }>(`/hr/training/${co(companyId)}`)); setError(""); } catch (x) { setError(errorText(x)); } finally { setLoading(false); }
  }, [companyId]);
  useEffect(() => { void reload(); }, [reload]);
  return { ...d, error, loading, reload };
}

interface Appr { id: number; employee_name: string; period_label: string; rating: number | null; strengths: string; improvements: string; status: string; reviewer: number }
export function AppraisalsPage() {
  const { companyId, me } = useAuth(); const staff = useStaff();
  const ap = useList<Appr>(`/hr/appraisals/${co(companyId)}`); const { act, msg } = useAct(ap.reload);
  const [f, setF] = useState({ employee: "", period_label: "" }); const [w, setW] = useState<Record<number, { rating: string; strengths: string; improvements: string }>>({});
  return (
    <>
      <h1>Appraisals</h1>
      <p className="muted">Only people allowed to manage appraisals can see this screen. The reviewer writes it; once submitted it cannot be changed.</p>
      <Err msg={ap.error || msg} />
      <form className="card" onSubmit={(e) => { e.preventDefault(); void act("/hr/appraisals/", "POST", { employee: Number(f.employee), period_label: f.period_label }).then((ok) => ok && setF({ employee: "", period_label: "" })); }} aria-label="Start appraisal" style={{ marginBottom: 16 }}>
        <div className="grid"><div><label htmlFor="ap-e">Employee *</label><PersonSelect id="ap-e" rows={staff.rows} value={f.employee} onChange={(v) => setF({ ...f, employee: v })} /></div>
          <div><label htmlFor="ap-p">Period *</label><input id="ap-p" required placeholder="2026 first half" value={f.period_label} onChange={(e) => setF({ ...f, period_label: e.target.value })} /></div></div><p><button>Start appraisal</button></p></form>
      {ap.rows.map((a) => { const d = w[a.id] ?? { rating: a.rating ? String(a.rating) : "", strengths: a.strengths, improvements: a.improvements }; return (
        <section key={a.id} className="card" style={{ marginBottom: 12 }} aria-label={`Appraisal of ${a.employee_name}, ${a.period_label}`}>
          <h2>{a.employee_name} <span className="muted">{a.period_label} · {label(a.status)}</span></h2>
          {a.status === "draft" && a.reviewer === me?.id ? (
            <form onSubmit={(e) => { e.preventDefault(); void act(`/hr/appraisals/${a.id}/write/`, "POST", { rating: d.rating ? Number(d.rating) : null, strengths: d.strengths, improvements: d.improvements, submit: true }); }}>
              <label htmlFor={`ar-${a.id}`}>Rating, 1 to 5</label> <input id={`ar-${a.id}`} required type="number" min={1} max={5} value={d.rating} onChange={(e) => setW({ ...w, [a.id]: { ...d, rating: e.target.value } })} />
              <label htmlFor={`as-${a.id}`}>Strengths</label><textarea id={`as-${a.id}`} value={d.strengths} onChange={(e) => setW({ ...w, [a.id]: { ...d, strengths: e.target.value } })} />
              <label htmlFor={`ai-${a.id}`}>To improve</label><textarea id={`ai-${a.id}`} value={d.improvements} onChange={(e) => setW({ ...w, [a.id]: { ...d, improvements: e.target.value } })} />
              <p><button>Submit appraisal</button></p></form>)
            : <p>Rating: {a.rating ?? "not yet"}<br />Strengths: {a.strengths}<br />To improve: {a.improvements}</p>}
        </section>); })}
      {!ap.loading && ap.rows.length === 0 && <p className="muted">No appraisals yet.</p>}
    </>
  );
}
