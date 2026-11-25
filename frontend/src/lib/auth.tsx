import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "./api";
import { can as canFn, type PermissionGrant } from "./permissions";

export interface BranchRef { id: number; code: string; name: string }
export interface CompanyRef { id: number; code: string; name: string; base_currency: string; branches: BranchRef[] }
export interface Me {
  id: number;
  email: string;
  full_name: string;
  is_platform_admin: boolean;
  mfa_enabled: boolean;
  mfa_enrolment_required: boolean;
  permissions: PermissionGrant[];
  companies: CompanyRef[];
}

interface AuthState {
  me: Me | null;
  loading: boolean;
  companyId: number | null;
  branchId: number | null; // null = all branches the user can see
  selectCompany(id: number): void;
  selectBranch(id: number | null): void;
  login(email: string, password: string, otp?: string, recovery?: string): Promise<void>;
  logout(): Promise<void>;
  refresh(): Promise<void>;
  can(perm: string, companyId?: number | null, branchId?: number | null): boolean;
  /** Permission in the *selected* company/branch. */
  canHere(perm: string): boolean;
}

const Ctx = createContext<AuthState | null>(null);
const KEY = "aso.scope";

function loadScope(): { c: number | null; b: number | null } {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "") ?? { c: null, b: null };
  } catch {
    return { c: null, b: null };
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [scope, setScope] = useState(loadScope);

  const refresh = useCallback(async () => {
    try {
      setMe(await api<Me>("/auth/me/"));
    } catch {
      // 401/403 = signed out; any other failure (network, 5xx) also lands on the sign-in screen
      // rather than leaving an unhandled rejection and a half-loaded app.
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  // Keep the selection valid for whoever is logged in (company/branch removed, or a different user).
  const { companyId, branchId } = useMemo(() => {
    if (!me || me.companies.length === 0) return { companyId: null, branchId: null };
    const company = me.companies.find((c) => c.id === scope.c) ?? me.companies[0];
    const branch = company.branches.find((b) => b.id === scope.b);
    return { companyId: company.id, branchId: branch ? branch.id : null };
  }, [me, scope]);

  const persist = (c: number | null, b: number | null) => {
    setScope({ c, b });
    try { localStorage.setItem(KEY, JSON.stringify({ c, b })); } catch { /* storage unavailable: selection is per-tab */ }
  };

  const value: AuthState = {
    me, loading, companyId, branchId,
    selectCompany: (id) => persist(id, null),
    selectBranch: (id) => persist(companyId, id),
    async login(email, password, otp, recovery) {
      await api("/auth/login/", { method: "POST", json: { email, password, otp: otp ?? "", recovery_code: recovery ?? "" } });
      await refresh();
    },
    async logout() {
      await api("/auth/logout/", { method: "POST" });
      setMe(null);
    },
    refresh,
    can: (perm, c, b) => !!me && canFn(me.permissions, me.is_platform_admin, perm, c, b),
    canHere: (perm) => !!me && canFn(me.permissions, me.is_platform_admin, perm, companyId, branchId),
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
