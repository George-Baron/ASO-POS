import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { money } from "../lib/format";

interface Totals { net_sales: string; gross_profit: string; sales: number }
interface Board { sales?: { today: Totals; month_to_date: Totals; last_7_days: { date: string; net_sales: string }[] }; stock_value?: string; owed_to_us?: string | null; owed_by_us?: string | null }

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
  const max = Math.max(1, ...week.map((d) => Number(d.net_sales)));
  return (
    <>
      <h1>Welcome{me?.full_name ? `, ${me.full_name}` : ""}</h1>
      {!company ? (
        <div className="card"><p>You have not been assigned to a company yet. Ask an administrator for access.</p></div>
      ) : (
        <>
          <div className="grid">
            <div className="card stat"><div className="n">{company.branches.length}</div><div className="l">Branches you can access</div></div>
            <div className="card stat"><div className="n">{company.base_currency}</div><div className="l">Base currency</div></div>
            {pending !== null && <div className="card stat"><div className="n">{pending}</div><div className="l">Approvals pending</div></div>}
            {board?.sales && <div className="card stat"><div className="n">{money(board.sales.today.net_sales)}</div><div className="l">Sales today ({board.sales.today.sales})</div></div>}
            {board?.sales && <div className="card stat"><div className="n">{money(board.sales.month_to_date.net_sales)}</div><div className="l">Sales this month</div></div>}
            {board?.sales && <div className="card stat"><div className="n">{money(board.sales.month_to_date.gross_profit)}</div><div className="l">Gross profit this month</div></div>}
            {board?.stock_value != null && <div className="card stat"><div className="n">{money(board.stock_value)}</div><div className="l">Stock at cost</div></div>}
            {board?.owed_to_us != null && <div className="card stat"><div className="n">{money(board.owed_to_us)}</div><div className="l">Owed to us</div></div>}
            {board?.owed_by_us != null && <div className="card stat"><div className="n">{money(board.owed_by_us)}</div><div className="l">We owe suppliers</div></div>}
          </div>
          {week.length > 0 && (
            <div className="card" aria-label="Sales, last 7 days">
              <h2>Net sales, last 7 days</h2>
              <div style={{ display: "flex", gap: 8, alignItems: "end", height: 120 }}>
                {week.map((d) => (
                  <div key={d.date} style={{ flex: 1, textAlign: "center" }} title={`${d.date}: ${money(d.net_sales)}`}>
                    <div style={{ background: "#2563eb", height: `${(Number(d.net_sales) / max) * 100}px`, minHeight: 2 }} />
                    <small>{d.date.slice(5)}</small>
                  </div>))}
              </div>
            </div>
          )}
        </>
      )}
    </>
  );
}
