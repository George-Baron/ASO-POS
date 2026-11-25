import { useList } from "../components/useList";

interface Col<T> { header: string; cell: (row: T) => React.ReactNode; align?: "right" }

export default function SimpleList<T extends { id: number }>({ title, path, columns, emptyHint }: { title: string; path: string; columns: Col<T>[]; emptyHint?: string }) {
  const { rows, error, loading } = useList<T>(path);
  return (
    <>
      <h1>{title}</h1>
      {error && <p className="error">{error}</p>}
      <div className="card table-wrap">
        <table>
          <thead><tr>{columns.map((c) => <th key={c.header} style={c.align ? { textAlign: c.align } : undefined}>{c.header}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => <tr key={r.id}>{columns.map((c) => <td key={c.header} style={c.align ? { textAlign: c.align } : undefined}>{c.cell(r)}</td>)}</tr>)}
            {!loading && !error && rows.length === 0 && <tr><td colSpan={columns.length} className="muted">{emptyHint ?? "No records."}</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
