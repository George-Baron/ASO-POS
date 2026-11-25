import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useList } from "../components/useList";

interface Req {
  id: number; reference: string; doc_type: string; doc_id: string; summary: string; amount: string; currency: string;
  status: string; current_step: number | null; requested_by: string; company: number; branch: number | null;
}

export default function Approvals() {
  const { can } = useAuth();
  const { rows, error, loading, reload } = useList<Req>("/approvals/");
  const [msg, setMsg] = useState("");

  async function act(id: number, verb: "approve" | "reject" | "cancel") {
    setMsg("");
    try { await api(`/approvals/${id}/${verb}/`, { method: "POST", json: {} }); await reload(); }
    catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); }
  }

  return (
    <>
      <h1>Approvals</h1>
      {error && <p className="error">{error}</p>}
      {msg && <p className="error" role="alert">{msg}</p>}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Reference</th><th>Document</th><th>Amount</th><th>Requested by</th><th>Status</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.reference}</td>
                <td>{r.doc_type} {r.doc_id}<div className="muted">{r.summary}</div></td>
                <td>{Number(r.amount).toLocaleString("en-NG", { style: "currency", currency: r.currency })}</td>
                <td>{r.requested_by}</td>
                <td><span className={`badge ${r.status}`}>{r.status}{r.current_step ? ` · step ${r.current_step}` : ""}</span></td>
                <td>
                  {r.status === "pending" && can("core.approval.decide", r.company, r.branch) && (
                    <>
                      <button className="ok" onClick={() => void act(r.id, "approve")}>Approve</button>{" "}
                      <button className="danger" onClick={() => void act(r.id, "reject")}>Reject</button>
                    </>
                  )}
                </td>
              </tr>
            ))}
            {!loading && rows.length === 0 && <tr><td colSpan={6} className="muted">Nothing here yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
