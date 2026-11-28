export interface NavItem {
  to: string;
  label: string;
  permission: string; // required to see the item (held in any scope)
  group?: string; // heading shown above the first item of each group
}

/** Sidebar entries. An item is shown only when the user holds its permission. */
export const NAV: NavItem[] = [
  { to: "/", label: "Dashboard", permission: "" },
  { to: "/approvals", label: "Approvals", permission: "core.approval.view" },
  { to: "/users", label: "Users", permission: "core.user.view" },
  { to: "/roles", label: "Roles", permission: "core.role.view" },
  { to: "/approval-rules", label: "Approval rules", permission: "core.approvalpolicy.view" },
  { to: "/stock", label: "Stock on hand", permission: "inventory.stock.view", group: "Inventory" },
  { to: "/inventory-accounts", label: "Inventory accounts", permission: "inventory.setup.manage", group: "Inventory" },
  { to: "/stock-moves", label: "Stock movements", permission: "inventory.stock.view", group: "Inventory" },
  { to: "/adjustments", label: "Adjustments", permission: "inventory.adjustment.view", group: "Inventory" },
  { to: "/products", label: "Products", permission: "catalog.product.view", group: "Catalogue" },
  { to: "/barcodes", label: "Barcodes", permission: "catalog.product.view", group: "Catalogue" },
  { to: "/categories", label: "Categories", permission: "catalog.category.view", group: "Catalogue" },
  { to: "/brands", label: "Brands", permission: "catalog.category.view", group: "Catalogue" },
  { to: "/units", label: "Units", permission: "catalog.category.view", group: "Catalogue" },
  { to: "/suppliers", label: "Suppliers", permission: "purchasing.supplier.view", group: "Purchasing" },
  { to: "/purchase-orders", label: "Purchase orders", permission: "purchasing.order.view", group: "Purchasing" },
  { to: "/supplier-bills", label: "Supplier bills", permission: "purchasing.bill.view", group: "Purchasing" },
  { to: "/goods-receipts", label: "Goods receipts", permission: "purchasing.receipt.view", group: "Purchasing" },
  { to: "/quotations", label: "Quotations", permission: "sales.quote.view", group: "Sales" },
  { to: "/customer-orders", label: "Customer orders", permission: "sales.order.view", group: "Sales" },
  { to: "/customer-invoices", label: "Customer invoices", permission: "sales.invoice.view", group: "Sales" },
  { to: "/online-orders", label: "Online orders", permission: "sales.web.view", group: "Sales" },
  { to: "/returns", label: "Returns and refunds", permission: "sales.refund.view", group: "Sales" },
  { to: "/refused-sales", label: "Refused till sales", permission: "sales.rejected.view", group: "Sales" },
  { to: "/customers", label: "Customers", permission: "customers.customer.view", group: "Sales" },
  { to: "/loyalty-rule", label: "Loyalty points", permission: "customers.loyalty.manage", group: "Sales" },
  { to: "/till-rules", label: "Till rules and receipt", permission: "sales.setup.manage", group: "Sales" },
  { to: "/sales-accounts", label: "Sales accounts", permission: "sales.setup.manage", group: "Sales" },
  { to: "/online-shop", label: "Online shop", permission: "sales.setup.manage", group: "Sales" },
  { to: "/terminals", label: "Terminals", permission: "sales.terminal.view", group: "Sales" },
  { to: "/devices", label: "Tills and displays", permission: "sales.device.view", group: "Sales" },
  { to: "/cashier-pins", label: "Cashier PINs", permission: "sales.device.view", group: "Sales" },
  { to: "/chart-of-accounts", label: "Chart of accounts", permission: "accounting.account.view", group: "Accounting" },
  { to: "/fiscal-periods", label: "Fiscal periods", permission: "accounting.period.view", group: "Accounting" },
  { to: "/bank-reconciliation", label: "Bank reconciliation", permission: "accounting.bank.view", group: "Accounting" },
  { to: "/statements", label: "Period close and statements", permission: "accounting.journal.view", group: "Accounting" },
  { to: "/price-levels", label: "Price levels", permission: "inventory.pricing.view", group: "Pricing" },
  { to: "/price-lists", label: "Price lists", permission: "inventory.pricing.view", group: "Pricing" },
  { to: "/price-history", label: "Price history", permission: "inventory.pricing.view", group: "Pricing" },
  { to: "/branches", label: "Branches", permission: "core.branch.view" },
  { to: "/warehouses", label: "Warehouses", permission: "core.warehouse.view" },
  { to: "/locations", label: "Locations", permission: "core.location.view" },
  { to: "/audit", label: "Audit trail", permission: "core.audit.view" },
];
