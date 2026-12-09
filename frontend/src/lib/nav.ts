import { DEPARTMENTS, screensOf } from "./departments";

export interface NavItem {
  to: string;
  label: string;
  permission: string; // required to see the item (held in any scope)
  group?: string; // the department it belongs to
}

/** Every screen, flat, for looking a label up from a path. Top-level screens first, then each department's. */
export const NAV: NavItem[] = [
  { to: "/", label: "Dashboard", permission: "" },
  { to: "/approvals", label: "Approvals", permission: "core.approval.view" },
  ...DEPARTMENTS.flatMap((d) => screensOf(d).map((x) => ({ to: x.to, label: x.label, permission: x.permission, group: d.name }))),
];
