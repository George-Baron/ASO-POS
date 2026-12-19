import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { money, trimDecimal } from "../lib/format";

interface InvLine { line_no: number; sku: string; name: string; quantity: string; unit_price: string; discount_percent: string; tax_rate: string; line_subtotal: string; line_tax: string }
interface Inv { reference: string; order_reference: string; customer_name: string; invoice_date: string; due_date: string; memo: string; subtotal: string; tax_total: string; total: string; paid: string; outstanding: string; status: string; lines: InvLine[] }

function Bar({ back }: { back: string }) {
  return <p className="no-print" style={{ display: "flex", gap: 8 }}><Link to={back}>Back</Link><button onClick={() => window.print()}>Print on A4</button></p>;
}

/** A4 invoice. Everything on it comes from the saved invoice: the page adds up nothing itself. */
export function InvoicePrintPage() {
  const { id } = useParams(); const { me, companyId } = useAuth();
  const company = me?.companies.find((c) => c.id === companyId) ?? me?.companies[0];
  const [d, setD] = useState<Inv | null>(null); const [err, setErr] = useState("");
  useEffect(() => { api<Inv>(`/sales/invoices/${id}/`).then(setD).catch((e) => setErr(errorText(e))); }, [id]);
  if (err) return <p role="alert" className="error">{err}</p>;
  if (!d) return <p className="muted">Loading…</p>;
  return (
    <>
      <Bar back="/customer-invoices" />
      <div className="print-doc card" aria-label="Invoice">
        <h1>{company?.name ?? ""}</h1>
        <h2>Invoice {d.reference}</h2>
        {d.status === "reversed" && <p><strong>THIS INVOICE WAS REVERSED</strong></p>}
        <p>Customer: <strong>{d.customer_name}</strong><br />Invoice date: {d.invoice_date} · Payment due: {d.due_date}<br />Order: {d.order_reference}</p>
        <table>
          <thead><tr><th>Item</th><th>Qty</th><th>Price</th><th>Disc %</th><th>VAT %</th><th>Amount</th></tr></thead>
          <tbody>{d.lines.map((l) => (
            <tr key={l.line_no}><td>{l.sku} {l.name}</td><td>{trimDecimal(l.quantity)}</td><td>{money(l.unit_price)}</td><td>{Number(l.discount_percent) ? trimDecimal(l.discount_percent) : ""}</td><td>{trimDecimal(l.tax_rate)}</td><td>{money(l.line_subtotal)}</td></tr>))}</tbody>
        </table>
        <p style={{ textAlign: "right" }}>Subtotal {money(d.subtotal)}<br />VAT {money(d.tax_total)}<br /><strong>Total {money(d.total)}</strong><br />Paid {money(d.paid)}<br /><strong>Balance due {money(d.outstanding)}</strong></p>
        {d.memo && <p>Note: {d.memo}</p>}
      </div>
    </>
  );
}

interface PLine { line_no: number; sku: string; name: string; quantity: string; picked: string | null }
interface Pick { reference: string; status: string; order_reference: string; customer_name: string; delivery_address: string; packages: number | null; carrier: string; waybill: string; delivered_at: string | null; delivered_to: string; lines: PLine[] }

/** A4 delivery note: what was sent, in how many packages, and a line for the receiver to sign. No prices. */
export function DeliveryNotePrintPage() {
  const { id } = useParams(); const { me, companyId } = useAuth();
  const company = me?.companies.find((c) => c.id === companyId) ?? me?.companies[0];
  const [d, setD] = useState<Pick | null>(null); const [err, setErr] = useState("");
  useEffect(() => { api<Pick>(`/sales/pick-lists/${id}/`).then(setD).catch((e) => setErr(errorText(e))); }, [id]);
  if (err) return <p role="alert" className="error">{err}</p>;
  if (!d) return <p className="muted">Loading…</p>;
  return (
    <>
      <Bar back="/pick-lists" />
      <div className="print-doc card" aria-label="Delivery note">
        <h1>{company?.name ?? ""}</h1>
        <h2>Delivery note {d.reference}</h2>
        <p>Deliver to: <strong>{d.customer_name}</strong><br />{d.delivery_address}<br />Order: {d.order_reference}</p>
        <table>
          <thead><tr><th>Item</th><th>Ordered</th><th>Sent</th></tr></thead>
          <tbody>{d.lines.map((l) => <tr key={l.line_no}><td>{l.sku} {l.name}</td><td>{trimDecimal(l.quantity)}</td><td>{l.picked === null ? "" : trimDecimal(l.picked)}</td></tr>)}</tbody>
        </table>
        <p>{d.packages !== null && <>Packages: {d.packages}<br /></>}{d.carrier && <>Carrier or driver: {d.carrier}{d.waybill ? ` · ${d.waybill}` : ""}</>}</p>
        <p style={{ marginTop: 48 }}>Received in good order by: {d.delivered_to || "______________________________"}</p>
        <p>Signature: ______________________________ &nbsp; Date: {d.delivered_at ? d.delivered_at.slice(0, 10) : "______________"}</p>
      </div>
    </>
  );
}

interface SlipLine { kind: string; code: string; name: string; amount: string }
interface PrintSlip { id: number; employee_code: string; employee_name: string; basic: string; gross: string; deductions: string; tax: string; net: string; lines: SlipLine[] }
interface PrintRun { reference: string; period_start: string; period_end: string; status: string; rule_set_name: string; payslips: PrintSlip[] }

/** A4 payslip. Every figure comes from the saved pay run; the page adds up nothing itself. Employer contributions are not shown to the employee. */
export function PayslipPrintPage() {
  const { runId, slipId } = useParams(); const { me, companyId } = useAuth();
  const company = me?.companies.find((c) => c.id === companyId) ?? me?.companies[0];
  const [run, setRun] = useState<PrintRun | null>(null); const [err, setErr] = useState("");
  useEffect(() => { api<PrintRun>(`/payroll/runs/${runId}/`).then(setRun).catch((e) => setErr(errorText(e))); }, [runId]);
  if (err) return <p role="alert" className="error">{err}</p>;
  if (!run) return <p className="muted">Loading…</p>;
  const s = run.payslips.find((x) => String(x.id) === slipId);
  if (!s) return <p role="alert" className="error">This payslip is not in the run.</p>;
  const of = (k: string) => s.lines.filter((l) => l.kind === k);
  return (
    <>
      <Bar back="/pay-runs" />
      <div className="print-doc card" aria-label="Payslip">
        <h1>{company?.name ?? ""}</h1>
        <h2>Payslip {run.reference}</h2>
        {!["posted", "paid"].includes(run.status) && <p><strong>DRAFT: this run has not been posted yet</strong></p>}
        <p>Employee: <strong>{s.employee_code} {s.employee_name}</strong><br />Pay period: {run.period_start} to {run.period_end}</p>
        <table>
          <thead><tr><th>Earnings</th><th>Amount</th></tr></thead>
          <tbody>{of("earning").map((l) => <tr key={l.code}><td>{l.name}</td><td>{money(l.amount)}</td></tr>)}<tr><th>Gross pay</th><th>{money(s.gross)}</th></tr></tbody>
        </table>
        <table>
          <thead><tr><th>Deductions</th><th>Amount</th></tr></thead>
          <tbody>{of("deduction").map((l) => <tr key={l.code}><td>{l.name}</td><td>{money(l.amount)}</td></tr>)}{of("tax").map((l) => <tr key={l.code}><td>{l.name}</td><td>{money(l.amount)}</td></tr>)}
            <tr><th>Total deductions</th><th>{money(String(Number(s.deductions) + Number(s.tax)))}</th></tr></tbody>
        </table>
        <p><strong>Net pay: {money(s.net)}</strong></p>
      </div>
    </>
  );
}
