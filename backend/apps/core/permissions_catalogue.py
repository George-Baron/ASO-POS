"""Catalogue of permission codes: ``module.resource.action``.

Roles reference these codes; the API rejects unknown codes. Wildcards: ``*`` (everything) and
``module.*`` (everything in a module) are allowed in role definitions only.
"""

PERMISSIONS: dict[str, str] = {
    "core.company.view": "View companies",
    "core.company.manage": "Edit company settings",
    "core.branch.view": "View branches",
    "core.branch.manage": "Create and edit branches",
    "core.warehouse.view": "View warehouses",
    "core.warehouse.manage": "Create and edit warehouses",
    "core.location.view": "View stock locations",
    "core.location.manage": "Create and edit stock locations",
    "core.user.view": "View users",
    "core.user.invite": "Invite users",
    "core.user.manage": "Activate or deactivate users",
    "core.role.view": "View roles",
    "core.assignment.view": "View role assignments",
    "core.assignment.manage": "Assign and revoke scoped roles",
    "core.approvalpolicy.view": "View approval policies",
    "core.approvalpolicy.manage": "Create and edit approval policies",
    "core.approval.view": "View approval requests",
    "core.approval.create": "Submit documents for approval",
    "core.approval.decide": "Approve or reject requests",
    "core.audit.view": "View the audit trail",
    "core.numbering.view": "View number sequences",
    "catalog.product.view": "View products, variants and barcodes",
    "catalog.product.manage": "Create and edit products, variants and barcodes",
    "catalog.category.view": "View categories, brands and units",
    "catalog.category.manage": "Create and edit categories, brands and units",
    "catalog.batch.view": "View batches and expiry dates",
    "catalog.batch.manage": "Create and edit batches",
    "inventory.stock.view": "View stock on hand, stock moves and valuation",
    "inventory.stock.post": "Post stock movements",
    "sales.sale.create": "Record sales at a terminal",
    "sales.sale.view": "View sales and receipts",
    "sales.rejected.view": "See sales a till sent that the server refused",
    "sales.rejected.resolve": "Dismiss a refused till sale with a reason",
    "sales.sale.void": "Void a completed sale while its shift is open (manager PIN at the till)",
    "sales.refund.view": "View customer returns and refunds",
    "sales.refund.create": "Raise a customer return and submit it for approval",
    "sales.refund.complete": "Pay out an approved refund and put the goods back in stock",
    "sales.quote.view": "View quotations",
    "sales.quote.manage": "Write, send, accept or decline quotations",
    "sales.order.view": "View customer orders",
    "sales.order.manage": "Create customer orders, turn quotations into orders, fulfil or cancel them",
    "sales.invoice.view": "View customer invoices, receipts and what customers owe",
    "sales.invoice.create": "Raise a customer invoice from an order",
    "sales.invoice.reverse": "Reverse a customer invoice that has no receipts",
    "sales.receipt.create": "Record money received against a customer invoice",
    "sales.receipt.reverse": "Reverse a customer receipt",
    "sales.pick.view": "View pick lists (picking, packing and dispatching orders)",
    "sales.pick.manage": "Create pick lists, record picks, pack and dispatch orders",
    "sales.web.view": "View online shop orders",
    "sales.web.manage": "Retry posting, dispatch, deliver or cancel online shop orders",
    "sales.shift.view": "View shifts, drawer counts and cash variances",
    "sales.terminal.view": "View terminals",
    "sales.terminal.manage": "Create and edit terminals",
    "sales.device.view": "View registered tills and displays",
    "sales.device.manage": "Register, rotate and revoke tills and displays",
    "sales.setup.manage": "Set which accounts sales post to",
    "purchasing.supplier.view": "View suppliers",
    "purchasing.supplier.manage": "Create and edit suppliers",
    "purchasing.order.view": "View purchase orders",
    "purchasing.order.create": "Create, submit, cancel and close purchase orders",
    "purchasing.receipt.view": "View goods receipts",
    "purchasing.receipt.create": "Receive goods against an approved order",
    "purchasing.receipt.direct": "Receive goods with no purchase order",
    "purchasing.receipt.reverse": "Reverse a goods receipt",
    "purchasing.bill.view": "View supplier bills and payments",
    "purchasing.bill.create": "Enter a supplier bill against goods received",
    "purchasing.bill.accept_variance": "Accept a supplier bill whose price differs from the receipt",
    "purchasing.bill.reverse": "Reverse a supplier bill",
    "purchasing.payment.create": "Pay a supplier bill",
    "purchasing.payment.reverse": "Reverse a supplier payment",
    "purchasing.landed.view": "View landed costs (freight, duty) added to received goods",
    "purchasing.landed.create": "Add landed cost to a goods receipt",
    "purchasing.landed.reverse": "Reverse a landed cost",
    "manufacturing.bom.view": "View bills of materials",
    "manufacturing.bom.manage": "Create and edit bills of materials",
    "manufacturing.order.view": "View production orders",
    "manufacturing.order.manage": "Create, release and cancel production orders",
    "manufacturing.order.issue": "Issue materials to a production order and reverse an issue",
    "manufacturing.order.complete": "Record quality checks, complete a production order and reverse a completion",
    "manufacturing.setup.manage": "Set which accounts manufacturing posts to",
    "purchasing.setup.manage": "Set which accounts purchasing posts to",
    "inventory.adjustment.view": "View stock adjustments",
    "inventory.adjustment.create": "Create, submit and cancel stock adjustments",
    "inventory.adjustment.post": "Post approved stock adjustments",
    "inventory.transfer.view": "View stock transfers between locations",
    "inventory.transfer.create": "Move stock between locations (putaway, re-binning)",
    "inventory.branchtransfer.view": "View stock sent between branches",
    "inventory.branchtransfer.ship": "Send stock to another branch",
    "inventory.branchtransfer.receive": "Receive stock sent from another branch",
    "inventory.count.view": "View cycle counts",
    "inventory.count.manage": "Open cycle counts, enter counts and finish them (variances go for approval)",
    "inventory.setup.manage": "Set which accounts inventory adjustments post to",
    "customers.customer.view": "View customers and their loyalty points",
    "customers.customer.create": "Add customers",
    "customers.customer.update": "Edit customers",
    "customers.loyalty.manage": "Set how many loyalty points a sale earns",
    "customers.loyalty.post": "Add, redeem or adjust loyalty points",
    "inventory.pricing.view": "View price levels, price lists and prices",
    "inventory.pricing.manage": "Manage price levels, draft price lists, standard costs and pricing settings",
    "inventory.pricing.publish": "Publish approved price lists, withdraw live ones",
    "inventory.stock.reverse": "Reverse posted stock movements",
    "accounting.account.view": "View the chart of accounts",
    "accounting.account.manage": "Create, edit and import accounts",
    "accounting.period.view": "View fiscal periods",
    "accounting.period.manage": "Create, close fiscal periods",
    "accounting.period.reopen": "Reopen a closed fiscal period",
    "accounting.bank.view": "View bank statements and reconciliations",
    "accounting.bank.reconcile": "Enter bank statements, match them to the books, book bank charges and finish a reconciliation",
    "accounting.journal.view": "View journal entries and trial balance",
    "accounting.journal.post": "Post journal entries",
    "accounting.journal.reverse": "Reverse posted journal entries",
}

MODULES = {code.split(".")[0] for code in PERMISSIONS}


def is_valid_permission(code: str) -> bool:
    if code == "*":
        return True
    if code.endswith(".*") and code[:-2] in MODULES:
        return True
    return code in PERMISSIONS


def grants(granted: str, wanted: str) -> bool:
    """Does a role permission string ``granted`` cover the required permission ``wanted``?"""
    if granted == "*" or granted == wanted:
        return True
    if granted.endswith(".*"):
        return wanted.startswith(granted[:-1])
    return False
