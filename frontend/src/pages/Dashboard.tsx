import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Dashboard() {
  const { me, companyId, can } = useAuth();
  const [pending, setPending] = useState<number | null>(null);
  const company = me?.companies.find((c) => c.id === companyId);
  useEffect(() => {
    if (!can("core.approval.view")) return;
    api<{ count: number }>("/approvals/?status=pending").then((r) => setPending(r.count)).catch(() => setPending(null));
  }, [can, companyId]);
  return (
    <>
      <h1>Welcome{me?.full_name ? `, ${me.full_name}` : ""}</h1>
      {!company ? (
        <div className="card"><p>You have not been assigned to a company yet. Ask an administrator for access.</p></div>
      ) : (
        <div className="grid">
          <div className="card stat"><div className="n">{company.branches.length}</div><div className="l">Branches you can access</div></div>
          <div className="card stat"><div className="n">{company.base_currency}</div><div className="l">Base currency</div></div>
          {pending !== null && <div className="card stat"><div className="n">{pending}</div><div className="l">Approvals pending</div></div>}
        </div>
      )}
    </>
  );
}
