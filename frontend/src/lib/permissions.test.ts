import { can, grantCovers, type PermissionGrant } from "./permissions";

const g = (permission: string, company_id: number | null, branch_id: number | null = null): PermissionGrant => ({ permission, company_id, branch_id });

describe("grantCovers", () => {
  it("handles exact, module wildcard and global wildcard", () => {
    expect(grantCovers("*", "core.audit.view")).toBe(true);
    expect(grantCovers("core.*", "core.audit.view")).toBe(true);
    expect(grantCovers("core.warehouse.*", "core.audit.view")).toBe(false);
    expect(grantCovers("core.audit.view", "core.audit.view")).toBe(true);
    expect(grantCovers("core.audit.view", "core.audit.manage")).toBe(false);
  });
});

describe("can", () => {
  const branchGrant = [g("core.warehouse.manage", 1, 10)];
  const companyGrant = [g("core.warehouse.manage", 1, null)];

  it("platform admin can do anything", () => expect(can([], true, "x.y.z", 9, 9)).toBe(true));
  it("no grants means no access", () => expect(can([], false, "core.warehouse.view")).toBe(false));
  it("'anywhere' check passes with any scope", () => expect(can(branchGrant, false, "core.warehouse.manage")).toBe(true));
  it("branch grant covers its own branch only", () => {
    expect(can(branchGrant, false, "core.warehouse.manage", 1, 10)).toBe(true);
    expect(can(branchGrant, false, "core.warehouse.manage", 1, 11)).toBe(false);
  });
  it("branch grant does not cover company-level records", () => expect(can(branchGrant, false, "core.warehouse.manage", 1, null)).toBe(false));
  it("company-wide grant covers every branch of that company, not others", () => {
    expect(can(companyGrant, false, "core.warehouse.manage", 1, 99)).toBe(true);
    expect(can(companyGrant, false, "core.warehouse.manage", 2, 99)).toBe(false);
  });
});
