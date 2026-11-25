/** Mirrors backend `permissions_catalogue.grants` and `services.rbac.has_perm`. The server is the
 *  authority; this only decides what the UI shows. */
export interface PermissionGrant {
  permission: string;
  company_id: number | null;
  branch_id: number | null;
}

export function grantCovers(granted: string, wanted: string): boolean {
  if (granted === "*" || granted === wanted) return true;
  return granted.endsWith(".*") && wanted.startsWith(granted.slice(0, -1));
}

export function can(
  grants: PermissionGrant[],
  isPlatformAdmin: boolean,
  perm: string,
  companyId?: number | null,
  branchId?: number | null,
): boolean {
  if (isPlatformAdmin) return true;
  return grants.some((g) => {
    if (!grantCovers(g.permission, perm)) return false;
    if (companyId == null) return true; // "anywhere"
    if (g.company_id !== companyId) return false;
    if (g.branch_id === null) return true; // company-wide grant
    return branchId != null && g.branch_id === branchId;
  });
}
