import { useAuth } from "../lib/auth";
import MasterData, { type Field } from "./MasterData";

const active = (r: Record<string, unknown>) => (r.is_active ? "Yes" : "No");
const ACTIVE: Field = { name: "is_active", label: "Active", type: "boolean", default: "true" };


export function BranchesPage() {
  const { me } = useAuth();
  const companies = (me?.companies ?? []).map((c) => ({ value: c.id, label: `${c.code} ${c.name}` }));
  return (
    <MasterData title="Branches" noun="branch" path="/branches/" managePerm="core.branch.manage"
      emptyHint="Use “New branch” to add your first branch. Nothing is pre-loaded."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options: companies, default: companies.length === 1 ? companies[0].value : "" },
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }, ACTIVE]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) }, { header: "Active", cell: active }]} />
  );
}

export function WarehousesPage() {
  return (
    <MasterData title="Warehouses" noun="warehouse" path="/warehouses/" managePerm="core.warehouse.manage"
      emptyHint="Create a branch first, then use “New warehouse”."
      fields={[{ name: "branch", label: "Branch", type: "select", required: true, createOnly: true,
        optionsFrom: { path: "/branches/", label: (r) => `${r.code} ${r.name}` } },
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }, ACTIVE]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) }, { header: "Active", cell: active }]} />
  );
}

const KINDS = [["zone", "Zone"], ["bin", "Bin"], ["receiving", "Receiving"], ["packing", "Packing"], ["dispatch", "Dispatch"], ["transit", "In transit (for stock sent between branches)"]].map(([value, label]) => ({ value, label }));

export function LocationsPage() {
  return (
    <MasterData title="Locations" noun="location" path="/locations/" managePerm="core.location.manage"
      emptyHint="Locations (zones, bins, receiving, packing, dispatch) start empty. Create a warehouse first, then use “New location”."
      fields={[{ name: "warehouse", label: "Warehouse", type: "select", required: true, createOnly: true,
        optionsFrom: { path: "/warehouses/", label: (r) => `${r.code} ${r.name}` } },
        { name: "kind", label: "Kind", type: "select", required: true, options: KINDS, default: "bin" },
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true },
        { name: "barcode", label: "Barcode (shelf label)" }, { name: "sort_order", label: "Sort order", type: "number", default: 0 }, ACTIVE]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) },
        { header: "Kind", cell: (r) => String(r.kind) }, { header: "Barcode", cell: (r) => String(r.barcode || "—") }, { header: "Active", cell: active }]} />
  );
}
