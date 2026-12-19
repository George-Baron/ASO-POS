import { SupplierBillsPage } from "./pages/bills";
import { FinancialStatementsPage } from "./pages/statements";
import { BankReconciliationPage } from "./pages/bank";
import { CustomerInvoicesPage } from "./pages/invoices";
import { QuotationsPage, SalesOrdersPage } from "./pages/quotes";
import { CustomerLoyaltyPage, CustomersPage } from "./pages/customers";
import { BrowserRouter, Route, Routes, useLocation } from "react-router-dom";
import { TillRulesPage, SalesAccountsPage, TerminalsPage, DevicesPage, CashierPinsPage, ChartOfAccountsPage, FiscalPeriodsPage , InventoryAccountsPage, LoyaltyRulePage } from "./pages/tillSetup";
import Layout from "./components/Layout";
import RequirePermission from "./components/RequirePermission";
import { AuthProvider, useAuth } from "./lib/auth";
import Account from "./pages/Account";
import AcceptInvite from "./pages/AcceptInvite";
import Approvals from "./pages/Approvals";
import Notifications from "./pages/Notifications";
import Dashboard from "./pages/Dashboard";
import Login from "./pages/Login";
import TillPage from "./pos/TillPage";
import { ShopPage, ShopOrderPage } from "./pages/shop";
import { PickListsPage } from "./pages/picking";
import { CommissionPage, CreditTermsPage, DeliveryZonesPage, LeadsPage, OpportunitiesPage } from "./pages/salesDesk";
import { BudgetsPage, ChartReviewPage, ExpensesPage, FixedAssetsPage, JournalsPage, PettyCashPage, TaxRulesPage } from "./pages/financeDesk";
import { InspectionPlansPage, InspectionsPage, NonConformancesPage } from "./pages/qualityDesk";
import { SupplierProfilesPage } from "./pages/supplierDesk";
import { MaintenanceSchedulesPage, WorkOrdersPage } from "./pages/maintenanceDesk";
import { MrpPage, RoutesPage, WorkCentresPage } from "./pages/mfgDesk";
import { AppraisalsPage, AttendancePage, DirectoryPage, LeavePage, RecruitmentPage, TrainingPage } from "./pages/hrDesk";
import { ApiKeysPage, DataJobsPage, DocumentLibraryPage, IntegrationLogPage, ReleaseCheckPage, ReportBuilderPage, WebhooksPage } from "./pages/step10Desks";
import { DeliveryNotePrintPage, InvoicePrintPage, PayslipPrintPage } from "./pages/printDocs";
import { CountWork, DeliverWork, PickWork, WorkHub } from "./pages/workPhone";
import { LandedCostsPage } from "./pages/landedCost";
import PutawayPage from "./pages/putaway";
import ReorderLevelsPage from "./pages/reorder";
import { AccessReviewPage, BackupsPage, PermissionMatrixPage } from "./pages/adminSecurity";
import { HoldsPage, ProductFinderPage, RecallsPage, ReplenishmentPage } from "./pages/stockControl";
import { SalesReportsPage, StockValuationPage } from "./pages/reports";
import { LowStockPage, PayrollCostPage, ProductionReportPage, PurchasesReportPage } from "./pages/reports-more";
import { EmployeesPage, PayRunsPage, PayrollRulesPage } from "./pages/payroll";
import { BomsPage, ProductionOrdersPage } from "./pages/manufacturing";
import { BranchTransfersPage, CountsPage, TransfersPage } from "./pages/warehouse";
import { WebOrdersPage, OnlineShopPage } from "./pages/onlineOrders";
import MfaEnrol from "./pages/MfaEnrol";
import DepartmentPage from "./pages/Department";
import SimpleList from "./pages/SimpleList";
import AdjustmentsPage from "./pages/Adjustments";
import { RolesPage, UsersPage } from "./pages/usersRoles";
import ApprovalRulesPage from "./pages/approvalRules";
import { BarcodesPage, BrandsPage, CategoriesPage, PackagingPage, ProductsPage, StockMovesPage, StockOnHandPage, UnitsPage } from "./pages/inventory";
import RefusedSalesPage from "./pages/RefusedSales";
import ReturnsPage from "./pages/Returns";
import { GoodsReceiptsPage, PurchaseOrdersPage, SuppliersPage } from "./pages/purchasing";
import { PriceHistoryPage, PriceLevelsPage, PriceListsPage } from "./pages/pricing";
import { BranchesPage, LocationsPage, WarehousesPage } from "./pages/setupPages";

interface Audit { id: number; occurred_at: string; actor_email: string; action: string; object_type: string; object_id: string }

function Gate() {
  const { me, loading } = useAuth();
  const { pathname } = useLocation();
  if (pathname === "/accept-invite") return <AcceptInvite />; // public: reached from the invitation email
  if (pathname.startsWith("/shop/")) { // public storefront: customers never log in
    const [, , company, kind, ref] = pathname.split("/");
    return kind === "order" && ref ? <ShopOrderPage company={company} reference={decodeURIComponent(ref)} /> : <ShopPage company={company} />;
  }
  if (pathname === "/till") return <TillPage />; // device-token app: no web login, works with no internet
  if (loading) return <div className="center muted">Loading…</div>;
  if (!me) return <Login />;
  if (me.mfa_enrolment_required) return <MfaEnrol />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="d/:id" element={<DepartmentPage />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="account" element={<Account />} />
        <Route path="approvals" element={<RequirePermission perm="core.approval.view"><Approvals /></RequirePermission>} />
        <Route path="stock" element={<RequirePermission perm="inventory.stock.view"><StockOnHandPage /></RequirePermission>} />
        <Route path="stock-moves" element={<RequirePermission perm="inventory.stock.view"><StockMovesPage /></RequirePermission>} />
        <Route path="adjustments" element={<RequirePermission perm="inventory.adjustment.view"><AdjustmentsPage /></RequirePermission>} />
        <Route path="products" element={<RequirePermission perm="catalog.product.view"><ProductsPage /></RequirePermission>} />
        <Route path="barcodes" element={<RequirePermission perm="catalog.product.view"><BarcodesPage /></RequirePermission>} />
        <Route path="categories" element={<RequirePermission perm="catalog.category.view"><CategoriesPage /></RequirePermission>} />
        <Route path="brands" element={<RequirePermission perm="catalog.category.view"><BrandsPage /></RequirePermission>} />
        <Route path="pack-sizes" element={<RequirePermission perm="catalog.product.view"><PackagingPage /></RequirePermission>} />
        <Route path="units" element={<RequirePermission perm="catalog.category.view"><UnitsPage /></RequirePermission>} />
        <Route path="price-levels" element={<RequirePermission perm="inventory.pricing.view"><PriceLevelsPage /></RequirePermission>} />
        <Route path="price-lists" element={<RequirePermission perm="inventory.pricing.view"><PriceListsPage /></RequirePermission>} />
        <Route path="price-history" element={<RequirePermission perm="inventory.pricing.view"><PriceHistoryPage /></RequirePermission>} />
        <Route path="quotations" element={<RequirePermission perm="sales.quote.view"><QuotationsPage /></RequirePermission>} />
        <Route path="customer-orders" element={<RequirePermission perm="sales.order.view"><SalesOrdersPage /></RequirePermission>} />
        <Route path="customer-invoices" element={<RequirePermission perm="sales.invoice.view"><CustomerInvoicesPage /></RequirePermission>} />
        <Route path="customer-invoices/:id/print" element={<RequirePermission perm="sales.invoice.view"><InvoicePrintPage /></RequirePermission>} />
        <Route path="pick-lists/:id/print" element={<RequirePermission perm="sales.pick.view"><DeliveryNotePrintPage /></RequirePermission>} />
        <Route path="customer-credit" element={<RequirePermission perm="sales.invoice.view"><CreditTermsPage /></RequirePermission>} />
        <Route path="delivery-zones" element={<RequirePermission perm="sales.delivery.manage"><DeliveryZonesPage /></RequirePermission>} />
        <Route path="commission" element={<RequirePermission perm="sales.commission.view"><CommissionPage /></RequirePermission>} />
        <Route path="leads" element={<RequirePermission perm="sales.crm.view"><LeadsPage /></RequirePermission>} />
        <Route path="opportunities" element={<RequirePermission perm="sales.crm.view"><OpportunitiesPage /></RequirePermission>} />
        <Route path="journals" element={<RequirePermission perm="accounting.journal.view"><JournalsPage /></RequirePermission>} />
        <Route path="chart-review" element={<RequirePermission perm="accounting.account.view"><ChartReviewPage /></RequirePermission>} />
        <Route path="expenses" element={<RequirePermission perm="accounting.expense.view"><ExpensesPage /></RequirePermission>} />
        <Route path="petty-cash" element={<RequirePermission perm="accounting.expense.view"><PettyCashPage /></RequirePermission>} />
        <Route path="fixed-assets" element={<RequirePermission perm="accounting.asset.view"><FixedAssetsPage /></RequirePermission>} />
        <Route path="budgets" element={<RequirePermission perm="accounting.budget.view"><BudgetsPage /></RequirePermission>} />
        <Route path="tax-rules" element={<RequirePermission perm="accounting.taxrule.view"><TaxRulesPage /></RequirePermission>} />
        <Route path="work" element={<WorkHub />} />
        <Route path="work/pick" element={<RequirePermission perm="sales.pick.manage"><PickWork /></RequirePermission>} />
        <Route path="work/count" element={<RequirePermission perm="inventory.count.manage"><CountWork /></RequirePermission>} />
        <Route path="work/deliver" element={<RequirePermission perm="sales.pick.deliver"><DeliverWork /></RequirePermission>} />
        <Route path="bank-reconciliation" element={<RequirePermission perm="accounting.bank.view"><BankReconciliationPage /></RequirePermission>} />
        <Route path="statements" element={<RequirePermission perm="accounting.journal.view"><FinancialStatementsPage /></RequirePermission>} />
        <Route path="supplier-bills" element={<RequirePermission perm="purchasing.bill.view"><SupplierBillsPage /></RequirePermission>} />
        <Route path="suppliers" element={<RequirePermission perm="purchasing.supplier.view"><SuppliersPage /></RequirePermission>} />
        <Route path="purchase-orders" element={<RequirePermission perm="purchasing.order.view"><PurchaseOrdersPage /></RequirePermission>} />
        <Route path="goods-receipts" element={<RequirePermission perm="purchasing.receipt.view"><GoodsReceiptsPage /></RequirePermission>} />
        <Route path="refused-sales" element={<RequirePermission perm="sales.rejected.view"><RefusedSalesPage /></RequirePermission>} />
        <Route path="returns" element={<RequirePermission perm="sales.refund.view"><ReturnsPage /></RequirePermission>} />
        <Route path="customers" element={<RequirePermission perm="customers.customer.view"><CustomersPage /></RequirePermission>} />
        <Route path="customers/:id/loyalty" element={<RequirePermission perm="customers.customer.view"><CustomerLoyaltyPage /></RequirePermission>} />
        <Route path="loyalty-rule" element={<RequirePermission perm="customers.loyalty.manage"><LoyaltyRulePage /></RequirePermission>} />
        <Route path="till-rules" element={<RequirePermission perm="sales.setup.manage"><TillRulesPage /></RequirePermission>} />
        <Route path="sales-accounts" element={<RequirePermission perm="sales.setup.manage"><SalesAccountsPage /></RequirePermission>} />
        <Route path="pick-lists" element={<RequirePermission perm="sales.pick.view"><PickListsPage /></RequirePermission>} />
        <Route path="putaway" element={<RequirePermission perm="inventory.putaway.view"><PutawayPage /></RequirePermission>} />
        <Route path="product-finder" element={<RequirePermission perm="inventory.stock.view"><ProductFinderPage /></RequirePermission>} />
        <Route path="holds" element={<RequirePermission perm="inventory.hold.manage"><HoldsPage /></RequirePermission>} />
        <Route path="recalls" element={<RequirePermission perm="inventory.recall.manage"><RecallsPage /></RequirePermission>} />
        <Route path="replenishment" element={<RequirePermission perm="purchasing.requisition.manage"><ReplenishmentPage /></RequirePermission>} />
        <Route path="reorder-levels" element={<RequirePermission perm="inventory.reorder.view"><ReorderLevelsPage /></RequirePermission>} />
        <Route path="sales-reports" element={<RequirePermission perm="reports.sales.view"><SalesReportsPage /></RequirePermission>} />
        <Route path="stock-valuation" element={<RequirePermission perm="reports.stock.view"><StockValuationPage /></RequirePermission>} />
        <Route path="low-stock" element={<RequirePermission perm="reports.stock.view"><LowStockPage /></RequirePermission>} />
        <Route path="purchases-report" element={<RequirePermission perm="reports.purchasing.view"><PurchasesReportPage /></RequirePermission>} />
        <Route path="production-report" element={<RequirePermission perm="reports.production.view"><ProductionReportPage /></RequirePermission>} />
        <Route path="payroll-cost" element={<RequirePermission perm="reports.payroll.view"><PayrollCostPage /></RequirePermission>} />
        <Route path="employees" element={<RequirePermission perm="payroll.employee.view"><EmployeesPage /></RequirePermission>} />
        <Route path="payroll-rules" element={<RequirePermission perm="payroll.rules.view"><PayrollRulesPage /></RequirePermission>} />
        <Route path="pay-runs/:runId/payslips/:slipId/print" element={<RequirePermission perm="payroll.run.view"><PayslipPrintPage /></RequirePermission>} />
        <Route path="pay-runs" element={<RequirePermission perm="payroll.run.view"><PayRunsPage /></RequirePermission>} />
        <Route path="inspection-plans" element={<RequirePermission perm="quality.inspection.view"><InspectionPlansPage /></RequirePermission>} />
        <Route path="inspections" element={<RequirePermission perm="quality.inspection.view"><InspectionsPage /></RequirePermission>} />
        <Route path="non-conformances" element={<RequirePermission perm="quality.inspection.view"><NonConformancesPage /></RequirePermission>} />
        <Route path="supplier-profiles" element={<RequirePermission perm="suppliers.profile.view"><SupplierProfilesPage /></RequirePermission>} />
        <Route path="report-builder" element={<RequirePermission perm="reports.builder.manage"><ReportBuilderPage /></RequirePermission>} />
        <Route path="go-live-check" element={<RequirePermission perm="reports.release.view"><ReleaseCheckPage /></RequirePermission>} />
        <Route path="document-library" element={<RequirePermission perm="documents.library.view"><DocumentLibraryPage /></RequirePermission>} />
        <Route path="api-keys" element={<RequirePermission perm="integration.apikey.manage"><ApiKeysPage /></RequirePermission>} />
        <Route path="webhooks" element={<RequirePermission perm="integration.webhook.manage"><WebhooksPage /></RequirePermission>} />
        <Route path="integration-log" element={<RequirePermission perm="integration.log.view"><IntegrationLogPage /></RequirePermission>} />
        <Route path="import-export" element={<RequirePermission perm="datajobs.import.run"><DataJobsPage /></RequirePermission>} />
        <Route path="work-orders" element={<RequirePermission perm="maintenance.asset.view"><WorkOrdersPage /></RequirePermission>} />
        <Route path="maintenance-schedules" element={<RequirePermission perm="maintenance.asset.view"><MaintenanceSchedulesPage /></RequirePermission>} />
        <Route path="work-centres" element={<RequirePermission perm="manufacturing.bom.view"><WorkCentresPage /></RequirePermission>} />
        <Route path="recipe-routes" element={<RequirePermission perm="manufacturing.bom.view"><RoutesPage /></RequirePermission>} />
        <Route path="material-planning" element={<RequirePermission perm="planning.mrp.run"><MrpPage /></RequirePermission>} />
        <Route path="staff-directory" element={<RequirePermission perm="hr.directory.view"><DirectoryPage /></RequirePermission>} />
        <Route path="attendance" element={<RequirePermission perm="hr.attendance.manage"><AttendancePage /></RequirePermission>} />
        <Route path="leave" element={<RequirePermission perm="hr.leave.request"><LeavePage /></RequirePermission>} />
        <Route path="recruitment" element={<RequirePermission perm="hr.recruitment.manage"><RecruitmentPage /></RequirePermission>} />
        <Route path="training" element={<RequirePermission perm="hr.training.manage"><TrainingPage /></RequirePermission>} />
        <Route path="appraisals" element={<RequirePermission perm="hr.appraisal.manage"><AppraisalsPage /></RequirePermission>} />
        <Route path="recipes" element={<RequirePermission perm="manufacturing.bom.view"><BomsPage /></RequirePermission>} />
        <Route path="production-orders" element={<RequirePermission perm="manufacturing.order.view"><ProductionOrdersPage /></RequirePermission>} />
        <Route path="landed-costs" element={<RequirePermission perm="purchasing.landed.view"><LandedCostsPage /></RequirePermission>} />
        <Route path="stock-transfers" element={<RequirePermission perm="inventory.transfer.view"><TransfersPage /></RequirePermission>} />
        <Route path="branch-transfers" element={<RequirePermission perm="inventory.branchtransfer.view"><BranchTransfersPage /></RequirePermission>} />
        <Route path="cycle-counts" element={<RequirePermission perm="inventory.count.view"><CountsPage /></RequirePermission>} />
        <Route path="online-orders" element={<RequirePermission perm="sales.web.view"><WebOrdersPage /></RequirePermission>} />
        <Route path="online-shop" element={<RequirePermission perm="sales.setup.manage"><OnlineShopPage /></RequirePermission>} />
        <Route path="terminals" element={<RequirePermission perm="sales.terminal.view"><TerminalsPage /></RequirePermission>} />
        <Route path="devices" element={<RequirePermission perm="sales.device.view"><DevicesPage /></RequirePermission>} />
        <Route path="cashier-pins" element={<RequirePermission perm="sales.device.view"><CashierPinsPage /></RequirePermission>} />
        <Route path="chart-of-accounts" element={<RequirePermission perm="accounting.account.view"><ChartOfAccountsPage /></RequirePermission>} />
        <Route path="fiscal-periods" element={<RequirePermission perm="accounting.period.view"><FiscalPeriodsPage /></RequirePermission>} />
        <Route path="approval-rules" element={<RequirePermission perm="core.approvalpolicy.view"><ApprovalRulesPage /></RequirePermission>} />
        <Route path="inventory-accounts" element={<RequirePermission perm="inventory.setup.manage"><InventoryAccountsPage /></RequirePermission>} />
        <Route path="users" element={<RequirePermission perm="core.user.view"><UsersPage /></RequirePermission>} />
        <Route path="roles" element={<RequirePermission perm="core.role.view"><RolesPage /></RequirePermission>} />
        <Route path="permission-matrix" element={<RequirePermission perm="core.role.view"><PermissionMatrixPage /></RequirePermission>} />
        <Route path="access-review" element={<RequirePermission perm="core.accessreview.view"><AccessReviewPage /></RequirePermission>} />
        <Route path="backups" element={<RequirePermission perm="core.backup.view"><BackupsPage /></RequirePermission>} />
        <Route path="branches" element={<RequirePermission perm="core.branch.view"><BranchesPage /></RequirePermission>} />
        <Route path="warehouses" element={<RequirePermission perm="core.warehouse.view"><WarehousesPage /></RequirePermission>} />
        <Route path="locations" element={<RequirePermission perm="core.location.view"><LocationsPage /></RequirePermission>} />
        <Route path="audit" element={<RequirePermission perm="core.audit.view"><SimpleList<Audit> title="Audit trail" path="/audit-events/" columns={[
          { header: "When", cell: (r) => new Date(r.occurred_at).toLocaleString() }, { header: "Who", cell: (r) => r.actor_email || "system" },
          { header: "Action", cell: (r) => r.action }, { header: "Object", cell: (r) => `${r.object_type} ${r.object_id}` }]} /></RequirePermission>} />
        <Route path="*" element={<div className="card"><h1>Page not found</h1></div>} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Gate />
      </AuthProvider>
    </BrowserRouter>
  );
}
