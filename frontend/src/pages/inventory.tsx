import { useAuth } from "../lib/auth";
import { label, trimDecimal } from "../lib/format";
import MasterData, { type Field } from "./MasterData";
import SimpleList from "./SimpleList";

const active = (r: Record<string, unknown>) => (r.is_active ? "Yes" : "No");
const ACTIVE: Field = { name: "is_active", label: "Active", type: "boolean", default: "true" };
const useCompanies = () => {
  const { me } = useAuth();
  const options = (me?.companies ?? []).map((c) => ({ value: c.id, label: `${c.code} ${c.name}` }));
  const only = options.length === 1 ? options[0].value : "";
  return { options, only };
};

// --- read-only views of the ledger -----------------------------------------------------------------------
interface Quant { id: number; sku: string; product_name: string; location_code: string; batch_number: string | null; quantity: string; updated_at: string }
export function StockOnHandPage() {
  return (
    <SimpleList<Quant> title="Stock on hand" path="/stock/on-hand/"
      emptyHint="No stock yet. Stock appears here after a receipt or an approved adjustment is posted."
      columns={[{ header: "SKU", cell: (r) => r.sku }, { header: "Product", cell: (r) => r.product_name },
        { header: "Location", cell: (r) => r.location_code }, { header: "Batch", cell: (r) => r.batch_number ?? "—" },
        { header: "Quantity", align: "right", cell: (r) => trimDecimal(r.quantity) }]} />
  );
}

interface Move { id: number; reference: string; move_type: string; posted_at: string; source_type: string; source_id: string; memo: string; lines: unknown[] }
export function StockMovesPage() {
  return (
    <SimpleList<Move> title="Stock movements" path="/stock/moves/"
      emptyHint="No stock movements yet. Every receipt, sale, transfer and adjustment will be listed here, newest first."
      columns={[{ header: "Reference", cell: (r) => r.reference }, { header: "Posted", cell: (r) => new Date(r.posted_at).toLocaleString() },
        { header: "Type", cell: (r) => label(r.move_type) }, { header: "Source", cell: (r) => `${label(r.source_type)} ${r.source_id}` },
        { header: "Lines", align: "right", cell: (r) => String(r.lines.length) }, { header: "Memo", cell: (r) => r.memo || "—" }]} />
  );
}

// --- catalogue setup -------------------------------------------------------------------------------------
export function UnitsPage() {
  const { options, only } = useCompanies();
  return (
    <MasterData title="Units" noun="unit" path="/units/" managePerm="catalog.category.manage"
      emptyHint="Add the units you sell in (for example PCS, KG, CARTON). Nothing is pre-loaded."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true },
        { name: "allows_fraction", label: "Can be sold in fractions (for example 0.5 kg)", type: "boolean", default: "true" }, ACTIVE]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) },
        { header: "Fractions", cell: (r) => (r.allows_fraction === false ? "Whole units only" : "Allowed") }, { header: "Active", cell: active }]} />
  );
}

export function PackagingPage() {
  const { options, only } = useCompanies();
  return (
    <MasterData title="Pack sizes" noun="pack size" path="/packagings/" managePerm="catalog.product.manage"
      emptyHint="Pick a product variant and describe how it is packed, for example a Carton of 12. Stock is always counted in the product's own unit; a pack is a faster way to buy, sell and price it."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "variant", label: "Product variant", type: "select", required: true, createOnly: true, optionsFrom: { path: "/variants/?page_size=200", label: (r) => `${r.sku} ${r.name ?? ""}`.trim() } },
        { name: "name", label: "Name (for example Carton)", required: true }, { name: "code", label: "Code", required: true, createOnly: true },
        { name: "factor", label: "Units in one pack", type: "number", required: true },
        { name: "barcode", label: "Pack barcode (optional)", createOnly: true },
        { name: "reason", label: "Why is the size changing? (needed when you change the units in a pack)" },
        { name: "sales_allowed", label: "Can be sold", type: "boolean", default: "true" },
        { name: "purchase_allowed", label: "Can be bought", type: "boolean", default: "true" }, ACTIVE]}
      columns={[{ header: "SKU", cell: (r) => String(r.variant_sku) }, { header: "Name", cell: (r) => String(r.name) },
        { header: "Units in pack", cell: (r) => String(r.factor).replace(/\.?0+$/, "") }, { header: "Barcode", cell: (r) => String(r.barcode_code ?? "") },
        { header: "Sold", cell: (r) => (r.sales_allowed ? "Yes" : "No") }, { header: "Bought", cell: (r) => (r.purchase_allowed ? "Yes" : "No") },
        { header: "Active", cell: active }]} />
  );
}

export function CategoriesPage() {
  const { options, only } = useCompanies();
  return (
    <MasterData title="Categories" noun="category" path="/categories/" managePerm="catalog.category.manage"
      emptyHint="Add your first product category."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "parent", label: "Parent category", type: "select", optionsFrom: { path: "/categories/", label: (r) => `${r.code} ${r.name}` } },
        { name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true }, ACTIVE]}
      columns={[{ header: "Code", cell: (r) => String(r.code) }, { header: "Name", cell: (r) => String(r.name) }, { header: "Active", cell: active }]} />
  );
}

export function BrandsPage() {
  const { options, only } = useCompanies();
  return (
    <MasterData title="Brands" noun="brand" path="/brands/" managePerm="catalog.category.manage"
      emptyHint="Add your first brand."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "name", label: "Name", required: true }, ACTIVE]}
      columns={[{ header: "Name", cell: (r) => String(r.name) }, { header: "Active", cell: active }]} />
  );
}

export function BarcodesPage() {
  const { options, only } = useCompanies();
  return (
    <MasterData title="Barcodes" noun="barcode" path="/barcodes/" managePerm="catalog.product.manage" noEdit
      emptyHint="Pick a product variant and type or scan the barcode printed on the item. A pack barcode can count for more than one unit."
      fields={[{ name: "company", label: "Company", type: "select", required: true, options, default: only },
        { name: "variant", label: "Product variant", type: "select", required: true, optionsFrom: { path: "/variants/?page_size=200", label: (r) => `${r.sku} ${r.name ?? ""}`.trim() } },
        { name: "code", label: "Barcode", required: true }, { name: "pack_quantity", label: "Units in this pack", type: "number", default: 1 }]}
      columns={[{ header: "Barcode", cell: (r) => String(r.code) }, { header: "SKU", cell: (r) => String(r.variant_sku) },
        { header: "Units", cell: (r) => String(r.pack_quantity) }, { header: "Primary", cell: (r) => (r.is_primary ? "Yes" : "No") }]} />
  );
}

interface ProductRow { id: number; name: string; kind: string; unit: number; variants: { sku: string }[]; is_active: boolean }
export function ProductsPage() {
  const { options, only } = useCompanies();
  const KINDS = [{ value: "goods", label: "Goods (stocked)" }, { value: "service", label: "Service (not stocked)" }];
  return (
    <MasterData title="Products" noun="product" path="/products/" managePerm="catalog.product.manage"
      emptyHint="Add a unit first (Units), then use “New product”. The SKU you enter becomes the product's first variant."
      fields={[{ name: "company", label: "Company", type: "select", required: true, createOnly: true, options, default: only },
        { name: "name", label: "Name", required: true }, { name: "sku", label: "SKU", required: true, createOnly: true },
        { name: "kind", label: "Kind", type: "select", required: true, options: KINDS, default: "goods" },
        { name: "unit", label: "Unit", type: "select", required: true, optionsFrom: { path: "/units/", label: (r) => `${r.code} ${r.name}` } },
        { name: "category", label: "Category", type: "select", optionsFrom: { path: "/categories/", label: (r) => `${r.code} ${r.name}` } },
        { name: "brand", label: "Brand", type: "select", optionsFrom: { path: "/brands/", label: (r) => String(r.name) } },
        { name: "vat_class", label: "VAT class", type: "select", required: true, options: [{ value: "standard", label: "Standard rate" }, { value: "zero", label: "Zero-rated" }, { value: "exempt", label: "Exempt" }], default: "standard" },
        { name: "online", label: "Sell online", type: "boolean", default: "false" },
        { name: "track_batches", label: "Track batches", type: "boolean", default: "false" },
        { name: "track_expiry", label: "Track expiry", type: "boolean", default: "false" },
        { name: "allow_negative_stock", label: "Allow negative stock", type: "boolean", default: "false" }, ACTIVE]}
      columns={[{ header: "Name", cell: (r) => String((r as unknown as ProductRow).name) },
        { header: "SKU", cell: (r) => (r as unknown as ProductRow).variants.map((v) => v.sku).join(", ") || "—" },
        { header: "Kind", cell: (r) => label(String(r.kind)) }, { header: "VAT", cell: (r) => label(String(r.vat_class ?? "standard")) }, { header: "Active", cell: active }]} />
  );
}
