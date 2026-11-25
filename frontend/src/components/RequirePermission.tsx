import type { ReactNode } from "react";
import { useAuth } from "../lib/auth";

/** Route guard. The API enforces the same rule; this keeps users out of screens they cannot use. */
export default function RequirePermission({ perm, children }: { perm: string; children: ReactNode }) {
  const { can } = useAuth();
  if (!can(perm)) return <div className="card"><h1>Not available</h1><p className="muted">Your role does not include access to this area.</p></div>;
  return <>{children}</>;
}
