import { useEffect, useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { DEPARTMENTS, allowedScreens } from "../lib/departments";
import { money } from "../lib/format";

interface Totals { net_sales: string; gross_profit: string; sales: number }
interface Board { has_data?: { sales: boolean; stock: boolean; ledger: boolean }; sales?: { today: Totals; month_to_date: Totals; last_7_days: { date: string; net_sales: string }[] }; stock_value?: string; owed_to_us?: string | null; owed_by_us?: string | null }

const WEEKDAY = new Intl.DateTimeFormat("en-GB", { weekday: "short" });
const day = (iso: string) => WEEKDAY.format(new Date(`${iso}T12:00:00`));

/** Seven bars, the last one (today) in the strong colour. Drawn as SVG so it scales and prints. */
function WeekBars({ days }: { days: { date: string; net_sales: string }[] }) {
  const max = Math.max(1, ...days.map((d) => Number(d.net_sales)));
  const w = 100 / days.length;
  return (
    <svg viewBox="0 0 100 46" role="img" aria-label="Sales, last 7 days" className="bars" preserveAspectRatio="none">
      {days.map((d, i) => {
        const h = Math.max(1, (Number(d.net_sales) / max) * 34);
        const last = i === days.length - 1;
        return (
          <g key={d.date}>
            <rect x={i * w + w * 0.18} y={36 - h} width={w * 0.64} height={h} rx="1.2" className={last ? "bar today" : "bar"}><title>{`${d.date}: ${money(d.net_sales)}`}</title></rect>
          </g>
        );
      })}
    </svg>
  );
}

export default function Dashboard() {
  const { me, companyId, can } = useAuth();
  const [pending, setPending] = useState<number | null>(null);
  const [board, setBoard] = useState<Board | null>(null);
  const company = me?.companies.find((c) => c.id === companyId);
  useEffect(() => {
    if (!can("core.approval.view")) return;
    api<{ count: number }>("/approvals/?status=pending").then((r) => setPending(r.count)).catch(() => setPending(null));
  }, [can, companyId]);
  useEffect(() => {
    if (!companyId) return;
    api<Board>(`/reports/dashboard/?company=${companyId}`).then(setBoard).catch(() => setBoard(null));
  }, [companyId]);
  const week = board?.sales?.last_7_days ?? [];
  const others: { label: string; value: string }[] = [];
  const noStock = board?.stock_value != null && board.has_data?.stock === false;
  if (board?.stock_value != null && !noStock) others.push({ label: "Stock at cost", value: money(board.stock_value) });
  if (board?.owed_to_us != null && board.has_data?.ledger !== false) others.push({ label: "Owed to us", value: money(board.owed_to_us) });
  if (board?.owed_by_us != null && board.has_data?.ledger !== false) others.push({ label: "We owe suppliers", value: money(board.owed_by_us) });
  const departments = DEPARTMENTS.filter((d) => allowedScreens(d, can).length > 0);
  return (
    <div className="dashboard">
      <header className="dash-head">
        <h1>Welcome{me?.full_name ? `, ${me.full_name}` : ""}</h1>
        {company && <p className="muted">{company.name} · {company.branches.length} {company.branches.length === 1 ? "branch" : "branches"} · {company.base_currency}</p>}
      </header>
      {!company ? (
        <div className="card"><p>You have not been assigned to a company yet. Ask an administrator for access.</p></div>
      ) : (
        <>
          {pending !== null && pending > 0 && (
            <Link to="/approvals" className="attention"><strong>{pending}</strong> {pending === 1 ? "approval is" : "approvals are"} waiting for a decision. Open approvals</Link>
          )}
          {board?.sales && board.has_data?.sales === false && <section className="card" aria-label="Sales"><h2>Sales</h2><p className="muted">No data yet. Figures appear after the first sale.</p></section>}
          {board?.sales && board.has_data?.sales !== false && (
            <section className="card sales-panel" aria-label="Sales">
              <div className="sales-main">
                <div className="big">{money(board.sales.month_to_date.net_sales)}</div>
                <div className="muted">Net sales this month, before tax</div>
                <dl className="mini">
                  <div><dd>{money(board.sales.today.net_sales)}</dd><dt>Sales today ({board.sales.today.sales})</dt></div>
                  <div><dd>{money(board.sales.month_to_date.gross_profit)}</dd><dt>Gross profit this month</dt></div>
                </dl>
              </div>
              {week.length > 0 && (
                <div className="sales-chart">
                  <WeekBars days={week} />
                  <div className="bar-days" aria-hidden>{week.map((d) => <span key={d.date}>{day(d.date)}</span>)}</div>
                  <div className="muted small">Net sales, last 7 days</div>
                </div>
              )}
            </section>
          )}
          {noStock && <p className="muted" role="status">Stock value: no data yet. It appears after the first stock is received.</p>}
          {others.length > 0 && (
            <dl className="facts" aria-label="Business figures">
              {others.map((f) => <div key={f.label}><dd>{f.value}</dd><dt>{f.label}</dt></div>)}
            </dl>
          )}
          <h2 className="section-title">Departments</h2>
          <div className="dept-grid">
            {departments.map((d) => (
              <Link key={d.id} to={`/d/${d.id}`} className="dept-tile" style={{ "--dept": d.colour } as CSSProperties}>
                <strong>{d.name}</strong>
                <span>{d.about}</span>
              </Link>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
