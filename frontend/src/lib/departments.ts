/** The departments of the business. One list drives the sidebar, the department pages, the screen tabs and the breadcrumb.
 *  A screen is shown only to people who hold its permission; a department is shown when at least one of its screens is. */
export interface Screen { to: string; label: string; about: string; permission: string }
export interface Section { title: string; screens: Screen[] }
export interface Department { id: string; name: string; colour: string; about: string; sections: Section[] }

const s = (to: string, label: string, permission: string, about: string): Screen => ({ to, label, permission, about });

export const DEPARTMENTS: Department[] = [
  { id: "sales", name: "Sales", colour: "#155eef", about: "Quotes, orders, invoices, returns, customers and prices.", sections: [
    { title: "Selling", screens: [
      s("/quotations", "Quotations", "sales.quote.view", "Offer a price to a customer and turn it into an order."),
      s("/customer-orders", "Customer orders", "sales.order.view", "Orders taken from customers, waiting to be supplied."),
      s("/customer-invoices", "Customer invoices", "sales.invoice.view", "Bill customers and record what they pay."),
      s("/returns", "Returns and refunds", "sales.refund.view", "Take goods back and refund the customer."),
      s("/refused-sales", "Refused till sales", "sales.rejected.view", "Till sales the system turned down, and why."),
    ] },
    { title: "Customers", screens: [
      s("/customers", "Customers", "customers.customer.view", "Your customers and their points history."),
      s("/loyalty-rule", "Loyalty points", "customers.loyalty.manage", "How many points a purchase earns."),
    ] },
    { title: "Prices", screens: [
      s("/price-levels", "Price levels", "inventory.pricing.view", "Groups of customers who get different prices."),
      s("/price-lists", "Price lists", "inventory.pricing.view", "What each product sells for, by level and date."),
      s("/price-history", "Price history", "inventory.pricing.view", "Every price change, with who made it."),
    ] },
  ] },
  { id: "online", name: "Online shop", colour: "#7c4dde", about: "Orders from the website, packing and delivery.", sections: [
    { title: "Orders", screens: [
      s("/online-orders", "Online orders", "sales.web.view", "Paid orders from the shop, ready to pack and send."),
      s("/pick-lists", "Pick and dispatch", "sales.pick.view", "Pick goods from the bins, pack them and hand them to the carrier."),
    ] },
    { title: "Setup", screens: [
      s("/online-shop", "Online shop", "sales.setup.manage", "Which products show online, and how the shop is set up."),
    ] },
  ] },
  { id: "catalogue", name: "Products", colour: "#0e9aa7", about: "What you sell: products, barcodes and how they are grouped.", sections: [
    { title: "Catalogue", screens: [
      s("/products", "Products", "catalog.product.view", "Every item you buy, make or sell."),
      s("/barcodes", "Barcodes", "catalog.product.view", "Find and add barcodes for products."),
      s("/categories", "Categories", "catalog.category.view", "Groups that keep products tidy."),
      s("/brands", "Brands", "catalog.category.view", "The brands you stock."),
      s("/units", "Units", "catalog.category.view", "Pieces, cartons, kilograms and so on."),
    ] },
  ] },
  { id: "inventory", name: "Inventory", colour: "#0e8f6e", about: "What you hold, where it is, and how it moves.", sections: [
    { title: "Stock", screens: [
      s("/stock", "Stock on hand", "inventory.stock.view", "What each branch holds now."),
      s("/stock-moves", "Stock movements", "inventory.stock.view", "Every movement in and out, with its reason."),
    ] },
    { title: "Moving stock", screens: [
      s("/stock-transfers", "Stock transfers", "inventory.transfer.view", "Move stock between bins in one branch."),
      s("/branch-transfers", "Stock between branches", "inventory.branchtransfer.view", "Send stock to another branch and receive it there."),
      s("/cycle-counts", "Cycle counts", "inventory.count.view", "Count a location and correct the differences."),
      s("/adjustments", "Adjustments", "inventory.adjustment.view", "Write stock up or down, with approval."),
    ] },
    { title: "Rules and setup", screens: [
      s("/putaway", "Putaway rules", "inventory.putaway.view", "Which bin each item goes in."),
      s("/reorder-levels", "Reorder levels", "inventory.reorder.view", "The least you want of each item."),
      s("/inventory-accounts", "Inventory accounts", "inventory.setup.manage", "Ledger accounts that stock postings use."),
    ] },
  ] },
  { id: "purchasing", name: "Purchasing", colour: "#b8651b", about: "Suppliers, orders, deliveries and what you owe.", sections: [
    { title: "Buying", screens: [
      s("/suppliers", "Suppliers", "purchasing.supplier.view", "The people you buy from."),
      s("/purchase-orders", "Purchase orders", "purchasing.order.view", "Order goods and get them approved."),
      s("/goods-receipts", "Goods receipts", "purchasing.receipt.view", "Book in what a supplier delivered."),
    ] },
    { title: "Paying", screens: [
      s("/supplier-bills", "Supplier bills", "purchasing.bill.view", "Match bills to deliveries and pay them."),
      s("/landed-costs", "Landed costs", "purchasing.landed.view", "Add freight, duty and clearing charges to the cost of goods."),
    ] },
  ] },
  { id: "manufacturing", name: "Manufacturing", colour: "#c2456f", about: "Recipes and production orders.", sections: [
    { title: "Production", screens: [
      s("/recipes", "Recipes", "manufacturing.bom.view", "What goes into each finished product."),
      s("/production-orders", "Production orders", "manufacturing.order.view", "Make goods, check quality and cost them."),
    ] },
  ] },
  { id: "accounting", name: "Accounting", colour: "#4256b8", about: "The books: accounts, bank, periods and statements.", sections: [
    { title: "Books", screens: [
      s("/chart-of-accounts", "Chart of accounts", "accounting.account.view", "The list of ledger accounts."),
      s("/fiscal-periods", "Fiscal periods", "accounting.period.view", "Open and closed months."),
    ] },
    { title: "Bank and statements", screens: [
      s("/bank-reconciliation", "Bank reconciliation", "accounting.bank.view", "Match the bank statement to the ledger."),
      s("/statements", "Period close and statements", "accounting.journal.view", "Close periods, and see the income statement and balance sheet."),
    ] },
  ] },
  { id: "people", name: "People", colour: "#d4553a", about: "Employees and payroll.", sections: [
    { title: "Payroll", screens: [
      s("/employees", "Employees", "payroll.employee.view", "Staff and their pay."),
      s("/pay-runs", "Pay runs", "payroll.run.view", "Calculate, approve, post and pay a month."),
      s("/payroll-rules", "Payroll rules", "payroll.rules.view", "The pay components and tax bands your accountant supplies."),
    ] },
  ] },
  { id: "reports", name: "Reports", colour: "#3d6a9e", about: "How the business is doing.", sections: [
    { title: "Sales and stock", screens: [
      s("/sales-reports", "Sales reports", "reports.sales.view", "Sales by day, gross profit, top products."),
      s("/stock-valuation", "Stock valuation", "reports.stock.view", "What your stock is worth at cost."),
      s("/low-stock", "Low stock", "reports.stock.view", "Items at or below their reorder level."),
    ] },
    { title: "Purchasing, production and payroll", screens: [
      s("/purchases-report", "Purchases", "reports.purchasing.view", "Supplier bills by supplier."),
      s("/production-report", "Production", "reports.production.view", "What production finished, and what it cost."),
      s("/payroll-cost", "Payroll cost", "reports.payroll.view", "What staff cost, by pay run."),
    ] },
  ] },
  { id: "settings", name: "Settings", colour: "#64748b", about: "People and access, places, tills and accounts.", sections: [
    { title: "People and access", screens: [
      s("/users", "Users", "core.user.view", "Who can sign in."),
      s("/roles", "Roles", "core.role.view", "What each kind of user may do."),
      s("/approval-rules", "Approval rules", "core.approvalpolicy.view", "Who must approve what, by amount."),
      s("/audit", "Audit trail", "core.audit.view", "A record of who did what."),
    ] },
    { title: "Places", screens: [
      s("/branches", "Branches", "core.branch.view", "Your shops and offices."),
      s("/warehouses", "Warehouses", "core.warehouse.view", "Where stock is kept."),
      s("/locations", "Locations", "core.location.view", "Bins, shelves and in-transit areas."),
    ] },
    { title: "Tills and sales setup", screens: [
      s("/terminals", "Terminals", "sales.terminal.view", "The till terminals."),
      s("/devices", "Tills and displays", "sales.device.view", "Register tills and customer displays."),
      s("/cashier-pins", "Cashier PINs", "sales.device.view", "PINs cashiers use at the till."),
      s("/till-rules", "Till rules and receipt", "sales.setup.manage", "Discount limits, VAT and the receipt layout."),
      s("/sales-accounts", "Sales accounts", "sales.setup.manage", "Ledger accounts that sales postings use."),
    ] },
  ] },
];

export const screensOf = (d: Department): Screen[] => d.sections.flatMap((x) => x.screens);

/** The screens of a department that this person may open. */
export function allowedScreens(d: Department, can: (perm: string) => boolean): Screen[] {
  return screensOf(d).filter((x) => x.permission === "" || can(x.permission));
}

/** The department a path belongs to: its own page (/d/sales) or any of its screens. */
export function departmentOf(pathname: string): Department | undefined {
  const m = pathname.match(/^\/d\/([^/]+)/);
  if (m) return DEPARTMENTS.find((d) => d.id === m[1]);
  return DEPARTMENTS.find((d) => screensOf(d).some((x) => x.to === pathname));
}
