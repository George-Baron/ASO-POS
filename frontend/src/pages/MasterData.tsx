import { useState, type FormEvent } from "react";
import { api, type Page } from "../lib/api";
import { errorText } from "../lib/errors";
import { useAuth } from "../lib/auth";
import { useList } from "../components/useList";
import { useEffect } from "react";

export interface Option { value: string | number; label: string }
export interface Field {
  name: string;
  label: string;
  type?: "text" | "number" | "select" | "boolean";
  required?: boolean;
  createOnly?: boolean; // cannot be changed after creation (e.g. which branch a warehouse belongs to)
  options?: Option[]; // static options
  optionsFrom?: { path: string; label: (row: Record<string, unknown>) => string }; // loaded from the API
  default?: string | number;
}
type Row = Record<string, unknown> & { id: number };

function useOptions(field: Field) {
  const [opts, setOpts] = useState<Option[]>(field.options ?? []);
  useEffect(() => {
    const from = field.optionsFrom;
    if (!from) return;
    let live = true;
    api<Page<Row>>(from.path).then((p) => { if (live) setOpts(p.results.map((r) => ({ value: r.id, label: from.label(r) }))); }).catch(() => {});
    return () => { live = false; };
  }, [field.optionsFrom]);
  return opts;
}

function FieldInput({ f, value, onChange, disabled }: { f: Field; value: string; onChange: (v: string) => void; disabled?: boolean }) {
  const opts = useOptions(f);
  const id = `f-${f.name}`;
  return (
    <div>
      <label htmlFor={id}>{f.label}{f.required ? " *" : ""}</label>
      {f.type === "select" || f.type === "boolean" ? (
        <select id={id} value={value} disabled={disabled} required={f.required} onChange={(e) => onChange(e.target.value)}>
          {f.type !== "boolean" && <option value="">Select…</option>}
          {(f.type === "boolean" ? [{ value: "true", label: "Yes" }, { value: "false", label: "No" }] : opts).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      ) : (
        <input id={id} type={f.type === "number" ? "number" : "text"} value={value} disabled={disabled} required={f.required} onChange={(e) => onChange(e.target.value)} />
      )}
    </div>
  );
}

/** List + create + edit screen for a setup entity. Starts empty: nothing is pre-seeded, so the empty state says how to begin. */
export default function MasterData({ title, noun, path, managePerm, fields, columns, emptyHint, noEdit = false, extraActions, rowActions }: {
  title: string; noun: string; path: string; managePerm: string; fields: Field[];
  columns: { header: string; cell: (r: Row) => React.ReactNode }[]; emptyHint: string;
  noEdit?: boolean; // the API has no update for this record (create-only)
  extraActions?: (reload: () => Promise<void>) => React.ReactNode;
  rowActions?: (row: Row, reload: () => Promise<void>) => React.ReactNode; // extra per-row buttons, shown to people who can manage
}) {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Row>(path);
  const [editing, setEditing] = useState<Row | null>(null);
  const [creating, setCreating] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const [saving, setSaving] = useState(false);
  const canManage = can(managePerm);

  function open(row: Row | null) {
    setMsg("");
    setEditing(row);
    setCreating(row === null);
    const v: Record<string, string> = {};
    for (const f of fields) v[f.name] = row ? String(row[f.name] ?? "") : String(f.default ?? "");
    setValues(v);
  }
  function close() { setEditing(null); setCreating(false); setMsg(""); }

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true); setMsg("");
    const body: Record<string, unknown> = {};
    for (const f of fields) {
      if (editing && f.createOnly) continue;
      const raw = values[f.name] ?? "";
      if (f.type === "boolean") { body[f.name] = raw === "true"; continue; }
      if (raw === "" && !f.required && f.type === "select") { body[f.name] = null; continue; }
      body[f.name] = f.type === "number" || f.type === "select" ? (raw === "" ? raw : Number.isNaN(Number(raw)) ? raw : Number(raw)) : raw;
    }
    try {
      if (editing) await api(`${path}${editing.id}/`, { method: "PATCH", json: body });
      else await api(path, { method: "POST", json: body });
      close(); await reload();
    } catch (err) { setMsg(errorText(err)); }
    finally { setSaving(false); }
  }

  const showForm = creating || editing !== null;
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <h1 style={{ margin: 0 }}>{title}</h1>
        <span style={{ flex: 1 }} />
        {canManage && !showForm && extraActions?.(reload)}
        {canManage && !showForm && <button onClick={() => open(null)}>{`New ${noun}`}</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {showForm && canManage && (
        <form className="card" onSubmit={save} aria-label={editing ? `Edit ${noun}` : `New ${noun}`} style={{ margin: "16px 0" }}>
          <h2>{editing ? `Edit ${noun}` : `New ${noun}`}</h2>
          <div className="grid">
            {fields.map((f) => (
              <FieldInput key={f.name} f={f} value={values[f.name] ?? ""} disabled={!!editing && f.createOnly}
                onChange={(v) => setValues((s) => ({ ...s, [f.name]: v }))} />
            ))}
          </div>
          {msg && <p className="error" role="alert">{msg}</p>}
          <p style={{ display: "flex", gap: 8 }}>
            <button type="submit" disabled={saving}>Save</button>
            <button type="button" className="secondary" onClick={close}>Cancel</button>
          </p>
        </form>
      )}
      <div className="card table-wrap" style={{ marginTop: 16 }}>
        <table>
          <thead><tr>{columns.map((c) => <th key={c.header}>{c.header}</th>)}{canManage && !noEdit && <th />}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                {columns.map((c) => <td key={c.header}>{c.cell(r)}</td>)}
                {canManage && !noEdit && <td style={{ display: "flex", gap: 6 }}><button className="secondary" onClick={() => open(r)} aria-label={`Edit ${String(r.code ?? r.id)}`}>Edit</button>{rowActions?.(r, reload)}</td>}
              </tr>
            ))}
            {!loading && rows.length === 0 && (
              <tr><td colSpan={columns.length + (noEdit ? 0 : 1)} className="muted">{`No ${title.toLowerCase()} yet. ${canManage ? emptyHint : "Ask an administrator to add one."}`}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}
