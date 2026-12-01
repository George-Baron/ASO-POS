import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { label, money, trimDecimal } from "../lib/format";

interface Branch { id: number; name: string }
type Row = Record<string, string | number | null>;
interface Col { key: string; head: string; kind?: "money" | "qty" | "label" }
interface Result { rows: Row[]; totals?: Record<string, string | number>; open_orders?: number }
const today = () => new Date().toISOString().slice(0, 10);
const monthStart = () => `${today().slice(0, 8)}01`;

function cell(r: Row, c: Col) {
  const v = r[c.key];
  if (v === null || v === undefined || v === "") return "";
  if (c.kind === "money") return money(String(v));
  if (c.kind === "qty") return trimDecimal(String(v));
  if (c.kind === "label") return label(String(v));
  return String(v);
}

/** One screen for the four "table with a date range and a CSV button" reports. */
function ReportPage(props: { title: string; path: string; ranged: boolean; cols: Col[]; blurb: string; empty: string; totalCols?: string[] }) {
  const { companyId, me } = useAuth();
  const branches: Branch[] = me?.companies.find((c) => c.id === companyId)?.branches ?? [];
  const [from, setFrom] = useState(monthStart()); const [to, setTo] = useState(today()); const [branch, setBranch] = useState("");
  const [data, setData] = useState<Result | null>(null); const [err, setErr] = useState("");
  const q = `company=${companyId}${props.ranged ? `&date_from=${from}&date_to=${to}` : ""}${branch ? `&branch=${branch}` : ""}`;
  useEffect(() => {
    if (!companyId) return;
    let live = true;
    setErr("");
    api<Result>(`/reports/${props.path}/?${q}`).then((d) => { if (live) setData(d); }).catch((x) => { if (live) setErr(errorText(x)); });
    return () => { live = false; };
  }, [companyId, q, props.path]);
  return (
    <>
      <h1>{props.title}</h1>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "end" }}>
        {props.ranged && <>
          <div><label htmlFor="rp-from">From</label><input id="rp-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></div>
          <div><label htmlFor="rp-to">To</label><input id="rp-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></div>
        </>}
        <div><label htmlFor="rp-branch">Branch</label><select id="rp-branch" value={branch} onChange={(e) => setBranch(e.target.value)}><option value="">All branches</option>{branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></div>
        <a className="btn" href={`/api/v1/reports/${props.path}/?${q}&export=csv`} download>Download CSV</a>
      </div>
      {err && <p className="error" role="alert">{err}</p>}
      <p className="muted">{props.blurb}</p>
      {data && (
        <>
          {data.open_orders !== undefined && <p>Orders still open (not finished): <strong>{data.open_orders}</strong></p>}
          <table>
            <thead><tr>{props.cols.map((c) => <th key={c.key}>{c.head}</th>)}</tr></thead>
            <tbody>
              {data.rows.map((r, i) => <tr key={i}>{props.cols.map((c) => <td key={c.key}>{cell(r, c)}</td>)}</tr>)}
              {data.rows.length === 0 && <tr><td colSpan={props.cols.length} className="muted">{props.empty}</td></tr>}
            </tbody>
            {data.totals && data.rows.length > 0 && (
              <tfoot><tr>{props.cols.map((c, i) => <th key={c.key}>{i === 0 ? "Total" : props.totalCols?.includes(c.key) && data.totals![c.key] !== undefined ? (c.kind === "money" ? money(String(data.totals![c.key])) : String(data.totals![c.key])) : ""}</th>)}</tr></tfoot>
            )}
          </table>
        </>
      )}
    </>
  );
}

export const LowStockPage = () => (
  <ReportPage title="Low stock" path="low-stock" ranged={false} blurb="Items at or below the reorder level set for their branch. Items with no reorder level are not checked."
    empty="Nothing is low." cols={[{ key: "branch_name", head: "Branch" }, { key: "sku", head: "SKU" }, { key: "name", head: "Product" }, { key: "on_hand", head: "On hand", kind: "qty" },
      { key: "minimum", head: "Minimum", kind: "qty" }, { key: "shortfall", head: "Short by", kind: "qty" }, { key: "reorder_quantity", head: "Usual order", kind: "qty" }]} />
);

export const PurchasesReportPage = () => (
  <ReportPage title="Purchases" path="purchases" ranged blurb="Supplier bills dated in this period, by supplier. Reversed bills are left out. Price difference is invoiced less receipt cost (plus means dearer)."
    empty="No bills in this period." totalCols={["bills", "total", "price_variance"]}
    cols={[{ key: "code", head: "Supplier" }, { key: "name", head: "Name" }, { key: "bills", head: "Bills" }, { key: "total", head: "Total", kind: "money" }, { key: "price_variance", head: "Price difference", kind: "money" }]} />
);

export const ProductionReportPage = () => (
  <ReportPage title="Production" path="production" ranged blurb="What production finished in this period, by finished product. Completions that were reversed are left out."
    empty="Nothing was finished in this period." totalCols={["orders", "total_cost"]}
    cols={[{ key: "sku", head: "SKU" }, { key: "name", head: "Product" }, { key: "orders", head: "Orders" }, { key: "good", head: "Good units", kind: "qty" }, { key: "rejected", head: "Rejected", kind: "qty" },
      { key: "materials_cost", head: "Materials", kind: "money" }, { key: "conversion_cost", head: "Labour & overhead", kind: "money" }, { key: "total_cost", head: "Total cost", kind: "money" }, { key: "average_unit_cost", head: "Cost per unit", kind: "money" }]} />
);

export const PayrollCostPage = () => (
  <ReportPage title="Payroll cost" path="payroll-cost" ranged blurb="Pay runs posted in this period (reversed and cancelled runs are left out). Total cost is gross pay plus what the employer adds."
    empty="No pay runs were posted in this period." totalCols={["gross", "deductions", "tax", "net", "employer_cost", "total_cost"]}
    cols={[{ key: "reference", head: "Run" }, { key: "branch_name", head: "Branch" }, { key: "period_start", head: "From" }, { key: "period_end", head: "To" }, { key: "status", head: "Status", kind: "label" },
      { key: "gross", head: "Gross", kind: "money" }, { key: "deductions", head: "Deductions", kind: "money" }, { key: "tax", head: "Tax", kind: "money" }, { key: "net", head: "Net", kind: "money" },
      { key: "employer_cost", head: "Employer adds", kind: "money" }, { key: "total_cost", head: "Total cost", kind: "money" }]} />
);
