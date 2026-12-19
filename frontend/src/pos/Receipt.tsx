import { useEffect, useState } from "react";
import { money } from "../lib/format";
import { parse } from "./decimal";
import { saveSale, type QueuedSale } from "./queue";
import { logReprint } from "./events";
import { loadReceipt, type ReceiptData } from "./receipt";

/** Receipt view with a Print button. Printing shows only this block, sized for an 80 mm roll (see styles.css). */
export default function Receipt({ sale, cashier, onClose }: { sale: QueuedSale; cashier?: number; onClose: () => void }) {
  const [prints, setPrints] = useState(sale.prints ?? 0);
  const [r, setR] = useState<ReceiptData | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { loadReceipt(sale).then(setR).catch((e) => setErr(e instanceof Error ? e.message : "Could not build the receipt.")); }, [sale]);
  if (err) return <div className="card"><p className="error" role="alert">{err}</p><button className="secondary" onClick={onClose}>Close</button></div>;
  if (!r) return null;
  return (
    <div>
      <div className="receipt-actions card" style={{ display: "flex", gap: 8, marginBottom: 12 }}>
        <button onClick={() => void (async () => {
          // The first print is the original. Every print after it is a copy: it is marked COPY and logged, so a reprint can never pass for a second sale.
          const n = prints + 1;
          setPrints(n);
          await saveSale({ ...sale, prints: n });
          if (n > 1 && cashier !== undefined && r) await logReprint(cashier, r.reference);
          setTimeout(() => window.print(), 0);
        })()}>{prints > 0 ? "Print a copy" : "Print receipt"}</button><button className="secondary" onClick={onClose}>Close</button>
      </div>
      <article className="receipt-print" aria-label="Receipt">
        <h2 style={{ textAlign: "center", margin: 0 }}>{r.company || "Receipt"}</h2>
        {r.branch && <p style={{ textAlign: "center", margin: 0 }}>{r.branch}</p>}
        {r.header && <p style={{ textAlign: "center", whiteSpace: "pre-line" }}>{r.header}</p>}
        {prints > 1 && <p className="receipt-note" style={{ textAlign: "center", fontWeight: 700 }}>COPY {prints - 1}: NOT A NEW SALE</p>}
        <p>Receipt {r.reference}<br />{new Date(r.soldAt).toLocaleString()}{r.cashier && <><br />Served by {r.cashier}</>}</p>
        {r.provisional && <p className="receipt-note">PROVISIONAL RECEIPT. The official number is issued when this till next connects to the office.</p>}
        <table><tbody>
          {r.lines.map((l, i) => (
            <tr key={i}><td>{l.name}<div className="muted">{l.qty} × {money(l.unitPrice)}{l.discount ? ` (${l.discount}% off)` : ""}</div></td><td style={{ textAlign: "right" }}>{money(l.net)}</td></tr>))}
        </tbody></table>
        <hr />
        <p style={{ margin: 0 }}>Subtotal <span style={{ float: "right" }}>{money(r.subtotal)}</span></p>
        {parse(r.tax) > 0n && <p style={{ margin: 0 }}>Tax <span style={{ float: "right" }}>{money(r.tax)}</span></p>}
        <p style={{ margin: 0, fontWeight: 700 }}>Total {r.currency} <span style={{ float: "right" }}>{money(r.total)}</span></p>
        <hr />
        {r.payments.map((p, i) => <p key={i} style={{ margin: 0 }}>{p.label}{p.reference ? ` (${p.reference})` : ""} <span style={{ float: "right" }}>{money(p.amount)}</span></p>)}
        {parse(r.change) > 0n && <p style={{ margin: 0 }}>Change given <span style={{ float: "right" }}>{money(r.change)}</span></p>}
        {r.customer && r.points > 0 && <p style={{ margin: 0 }}>{r.customer}: {r.points} loyalty points earned</p>}
        {r.footer && <p style={{ textAlign: "center", whiteSpace: "pre-line", marginTop: 12 }}>{r.footer}</p>}
      </article>
    </div>
  );
}
