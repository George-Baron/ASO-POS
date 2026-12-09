import { useEffect, useState, type CSSProperties } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { DEPARTMENTS, allowedScreens } from "../lib/departments";
import { money } from "../lib/format";

interface Board { sales?: { today: { net_sales: string; sales: number }; month_to_date: { net_sales: string; gross_profit: string } }; stock_value?: string; owed_to_us?: string | null; owed_by_us?: string | null }
interface Fact { label: string; value: string }

/** A few live figures for the department, from what the dashboard already knows. Only what the server sent is shown. */
function facts(id: string, b: Board | null): Fact[] {
  if (!b) return [];
  const out: Fact[] = [];
  if (id === "sales" && b.sales) out.push({ label: `Sales today (${b.sales.today.sales})`, value: money(b.sales.today.net_sales) }, { label: "Sales this month", value: money(b.sales.month_to_date.net_sales) }, { label: "Gross profit this month", value: money(b.sales.month_to_date.gross_profit) });
  if (id === "inventory" && b.stock_value != null) out.push({ label: "Stock at cost", value: money(b.stock_value) });
  if (id === "purchasing" && b.owed_by_us != null) out.push({ label: "We owe suppliers", value: money(b.owed_by_us) });
  if (id === "accounting") {
    if (b.owed_to_us != null) out.push({ label: "Owed to us", value: money(b.owed_to_us) });
    if (b.owed_by_us != null) out.push({ label: "We owe suppliers", value: money(b.owed_by_us) });
  }
  return out;
}

export default function DepartmentPage() {
  const { id } = useParams();
  const { can, companyId } = useAuth();
  const dept = DEPARTMENTS.find((d) => d.id === id);
  const [board, setBoard] = useState<Board | null>(null);
  useEffect(() => {
    if (!companyId || !dept) return;
    api<Board>(`/reports/dashboard/?company=${companyId}`).then(setBoard).catch(() => setBoard(null));
  }, [companyId, dept]);
  if (!dept) return <div className="card"><h1>Department not found</h1><p>Choose a department from the menu.</p></div>;
  const allowed = new Set(allowedScreens(dept, can).map((x) => x.to));
  if (allowed.size === 0) return <div className="card"><h1>Not available</h1><p>Your role has no screens in {dept.name}. Ask an administrator if you need access.</p></div>;
  const known = facts(dept.id, board);
  return (
    <div className="dept" style={{ "--dept": dept.colour } as CSSProperties}>
      <header className="dept-head">
        <h1>{dept.name}</h1>
        <p>{dept.about}</p>
      </header>
      {known.length > 0 && (
        <dl className="facts" aria-label={`${dept.name} figures`}>
          {known.map((f) => <div key={f.label}><dd>{f.value}</dd><dt>{f.label}</dt></div>)}
        </dl>
      )}
      {dept.sections.map((sec) => {
        const shown = sec.screens.filter((x) => allowed.has(x.to));
        if (shown.length === 0) return null;
        return (
          <section key={sec.title} className="dept-section" aria-label={sec.title}>
            <h2>{sec.title}</h2>
            <ul className="screens">
              {shown.map((x) => (
                <li key={x.to}><Link to={x.to}><strong>{x.label}</strong><span>{x.about}</span></Link></li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
