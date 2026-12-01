import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";

interface Branch { id: number; name: string }
interface DayRow { date: string; sales: number; sales_before_returns: string; returns: string; net_sales: string; tax: string; cost: string; gross_profit: string }
interface Summary { rows: DayRow[]; totals: { sales: number; net_sales: string; tax: string; total: string; cost: string; returns: string; gross_profit: string }; by_method: { method: string; amount: string }[] }
interface Top { rows: { variant: number; sku: string; name: string; quantity: string; net_sales: string; cost: string; gross_profit: string }[]; note: string }
interface Valuation { rows: { branch: number; branch_name: string; variant: number; sku: string; name: string; quantity: string; value: string; average_cost: string }[]; branches: { branch: number; branch_name: string; items: number; value: string }[]; total_value: string }
const today = () => new Date().toISOString().slice(0, 10);
const monthStart = () => `${today().slice(0, 8)}01`;

export function SalesReportsPage() {
  const { companyId, me } = useAuth();
  const branches: Branch[] = me?.companies.find((c) => c.id === companyId)?.branches ?? [];
  const [from, setFrom] = useState(monthStart()); const [to, setTo] = useState(today()); const [branch, setBranch] = useState("");
  const [data, setData] = useState<Summary | null>(null); const [top, setTop] = useState<Top | null>(null); const [err, setErr] = useState("");
  useEffect(() => {
    if (!companyId) return;
    const q = `company=${companyId}&date_from=${from}&date_to=${to}${branch ? `&branch=${branch}` : ""}`;
    let live = true;
    setErr("");
    Promise.all([api<Summary>(`/reports/sales-summary/?${q}`), api<Top>(`/reports/top-products/?${q}&limit=10`)])
      .then(([s, t]) => { if (live) { setData(s); setTop(t); } })
      .catch((x) => { if (live) setErr(errorText(x)); });
    return () => { live = false; };
  }, [companyId, from, to, branch]);
  return (
    <>
      <h1>Sales reports</h1>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "end" }}>
        <div><label htmlFor="sr-from">From</label><input id="sr-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></div>
        <div><label htmlFor="sr-to">To</label><input id="sr-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></div>
        <div><label htmlFor="sr-branch">Branch</label><select id="sr-branch" value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">All branches</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
      </div>
      {err && <p className="error" role="alert">{err}</p>}
      <p className="muted">Till and online-shop sales, without voided sales, less completed returns. Customer invoices are not included.</p>
      {data && (
        <>
          <div className="grid">
            <div className="card stat"><div className="n">{money(data.totals.net_sales)}</div><div className="l">Net sales (before tax)</div></div>
            <div className="card stat"><div className="n">{money(data.totals.gross_profit)}</div><div className="l">Gross profit</div></div>
            <div className="card stat"><div className="n">{data.totals.sales}</div><div className="l">Sales</div></div>
            <div className="card stat"><div className="n">{money(data.totals.returns)}</div><div className="l">Returned</div></div>
          </div>
          <table>
            <thead><tr><th>Date</th><th>Sales</th><th>Returned</th><th>Net sales</th><th>Tax</th><th>Cost</th><th>Gross profit</th></tr></thead>
            <tbody>
              {data.rows.map((r) => <tr key={r.date}><td>{r.date}</td><td>{r.sales}</td><td>{money(r.returns)}</td><td>{money(r.net_sales)}</td><td>{money(r.tax)}</td><td>{money(r.cost)}</td><td>{money(r.gross_profit)}</td></tr>)}
              {data.rows.length === 0 && <tr><td colSpan={7} className="muted">No sales in this period.</td></tr>}
            </tbody>
          </table>
          {data.by_method.length > 0 && <p>Paid by: {data.by_method.map((m) => `${label(m.method)} ${money(m.amount)}`).join(" · ")}</p>}
        </>
      )}
      {top && top.rows.length > 0 && (
        <>
          <h2>Top products</h2>
          <table>
            <thead><tr><th>SKU</th><th>Product</th><th>Quantity</th><th>Net sales</th><th>Gross profit</th></tr></thead>
            <tbody>{top.rows.map((r) => <tr key={r.variant}><td>{r.sku}</td><td>{r.name}</td><td>{trimDecimal(r.quantity)}</td><td>{money(r.net_sales)}</td><td>{money(r.gross_profit)}</td></tr>)}</tbody>
          </table>
          <p className="muted">{top.note}</p>
        </>
      )}
    </>
  );
}

export function StockValuationPage() {
  const { companyId, me } = useAuth();
  const branches: Branch[] = me?.companies.find((c) => c.id === companyId)?.branches ?? [];
  const [branch, setBranch] = useState(""); const [data, setData] = useState<Valuation | null>(null); const [err, setErr] = useState("");
  useEffect(() => {
    if (!companyId) return;
    let live = true;
    setErr("");
    api<Valuation>(`/reports/stock-valuation/?company=${companyId}${branch ? `&branch=${branch}` : ""}`).then((v) => { if (live) setData(v); }).catch((x) => { if (live) setErr(errorText(x)); });
    return () => { live = false; };
  }, [companyId, branch]);
  return (
    <>
      <h1>Stock valuation</h1>
      <div><label htmlFor="sv-branch">Branch</label> <select id="sv-branch" value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">All branches</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
      {err && <p className="error" role="alert">{err}</p>}
      {data && (
        <>
          <div className="grid">
            <div className="card stat"><div className="n">{money(data.total_value)}</div><div className="l">Stock on hand at cost</div></div>
            {data.branches.map((b) => <div key={b.branch} className="card stat"><div className="n">{money(b.value)}</div><div className="l">{b.branch_name} · {b.items} items</div></div>)}
          </div>
          <table>
            <thead><tr><th>Branch</th><th>SKU</th><th>Product</th><th>Quantity</th><th>Average cost</th><th>Value</th></tr></thead>
            <tbody>
              {data.rows.map((r) => <tr key={`${r.branch}-${r.variant}`}><td>{r.branch_name}</td><td>{r.sku}</td><td>{r.name}</td><td>{trimDecimal(r.quantity)}</td><td>{money(r.average_cost)}</td><td>{money(r.value)}</td></tr>)}
              {data.rows.length === 0 && <tr><td colSpan={6} className="muted">No stock on hand.</td></tr>}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}
