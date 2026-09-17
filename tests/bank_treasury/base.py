"""Shared object graph for Bank & Treasury tests (real PostingEngine)."""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from accounting.models import Currency, Account, Journal, FiscalYear, FiscalPeriod
from cost_center.models import CostCenter, CostCenterType
from supplier_management.models import Supplier
from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

from accounting.bank_management.models import (
    Bank, BankBranch, BankAccount, TreasuryAccountingConfig, BankAccountStatus,
)
from accounting.cheque_management.utils.cheque_book_service import ChequeBookService

TODAY = date.today()


class BankTreasuryBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="BT01", company_name="BankTreasury Test Co", company_short_name="BTT")
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="BTUSR01", company_reference_id="BT01",
            employee_full_name="BT User", employee_status="active")
        cls.employee2 = EmployeeModelSnapshot.objects.create(
            employee_id="BTUSR02", company_reference_id="BT01",
            employee_full_name="BT Approver", employee_status="active")
        cls.currency = Currency.objects.create(
            company=cls.company, code="BDT", name="Taka", symbol="BDT", precision=2)

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype, normal_balance=nb,
                created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM")

        cls.bank_cash = acc("1010", "Bank Operating", "ASSET", "DEBIT")
        cls.bank_cash2 = acc("1011", "Bank Secondary", "ASSET", "DEBIT")
        cls.cash_in_transit = acc("1015", "Cash in Transit", "ASSET", "DEBIT")
        cls.cheques_in_hand = acc("1020", "Cheques in Hand", "ASSET", "DEBIT")
        cls.ar = acc("1100", "Accounts Receivable", "ASSET", "DEBIT")
        cls.clearing = acc("2050", "GR-IR Clearing", "LIABILITY", "CREDIT")
        cls.ap = acc("2001", "Accounts Payable", "LIABILITY", "CREDIT")
        cls.outstanding_cheques = acc("2055", "Outstanding Cheques", "LIABILITY", "CREDIT")
        cls.ait_payable = acc("2100", "AIT Payable", "LIABILITY", "CREDIT")
        cls.customer_advance = acc("2200", "Customer Advance", "LIABILITY", "CREDIT")
        cls.security_deposit = acc("2210", "Security Deposit", "LIABILITY", "CREDIT")
        cls.interest_income = acc("3001", "Interest Income", "INCOME", "CREDIT")
        cls.bank_charge = acc("4001", "Bank Charges", "EXPENDITURE", "DEBIT")
        cls.interest_expense = acc("4002", "Interest Expense", "EXPENDITURE", "DEBIT")
        cls.bounce_fee = acc("4003", "Bounce Fees", "EXPENDITURE", "DEBIT")
        # extra accounts for treasury / loan / trade-finance / FX
        cls.investment = acc("1200", "Investments", "ASSET", "DEBIT")
        cls.lc_margin = acc("1400", "LC/BG Margin", "ASSET", "DEBIT")
        cls.loan_liability = acc("2300", "Loan Payable", "LIABILITY", "CREDIT")
        cls.commission_exp = acc("4200", "Commission Expense", "EXPENDITURE", "DEBIT")
        cls.claim_exp = acc("4210", "Guarantee Claim Expense", "EXPENDITURE", "DEBIT")
        cls.fx_ug = acc("3100", "FX Unrealized Gain", "INCOME", "CREDIT")
        cls.fx_ul = acc("4100", "FX Unrealized Loss", "EXPENDITURE", "DEBIT")
        cls.fx_rg = acc("3110", "FX Realized Gain", "INCOME", "CREDIT")
        cls.fx_rl = acc("4110", "FX Realized Loss", "EXPENDITURE", "DEBIT")

        def jr(name, cat="BANK"):
            return Journal.objects.create(company=cls.company, name=name, category=cat,
                                          default_currency=cls.currency)

        cls.bank_journal = jr("Bank Journal")
        cls.payment_journal = jr("Payment Journal")
        cls.receipt_journal = jr("Receipt Journal")
        cls.cheque_journal = jr("Cheque Journal")
        cls.purchase_journal = jr("Purchase Journal", "PURCHASE")

        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False)
        cls.period = FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name="Current", start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status="OPEN")

        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name="General")
        cls.cost_center = CostCenter.objects.create(
            cost_center_type=cls.cc_type, cost_center_name="HO", short_name="HO")

        from project_management.models import Project
        cls.project = Project.objects.create(
            project_code="BT-PRJ-01", project_name="BT Project", short_name="BTP")

        cls.treasury_cfg = TreasuryAccountingConfig.objects.create(
            company=cls.company, bank_journal=cls.bank_journal, payment_journal=cls.payment_journal,
            receipt_journal=cls.receipt_journal, bank_charge_expense=cls.bank_charge,
            interest_income=cls.interest_income, interest_expense=cls.interest_expense,
            cash_in_transit=cls.cash_in_transit, default_ar_control=cls.ar, default_ap_control=cls.ap,
            customer_advance_account=cls.customer_advance, security_deposit_account=cls.security_deposit,
            cheques_in_hand_account=cls.cheques_in_hand, outstanding_cheques_clearing=cls.outstanding_cheques,
            cheque_bounce_fee_expense=cls.bounce_fee, default_cost_center=cls.cost_center,
            fx_unrealized_gain=cls.fx_ug, fx_unrealized_loss=cls.fx_ul,
            fx_realized_gain=cls.fx_rg, fx_realized_loss=cls.fx_rl)

        from procurement.purchase_payable.models import ProcurementAccountingConfig
        cls.proc_cfg = ProcurementAccountingConfig.objects.create(
            company=cls.company, default_ap_account=cls.clearing, default_grn_journal=cls.purchase_journal,
            vendor_bill_journal=cls.purchase_journal, grni_ap_account=cls.ap,
            ait_payable_account=cls.ait_payable)

        cls.supplier = Supplier.objects.create(
            company=cls.company, supplier_name="Test Supplier", office_address="Dhaka",
            bank_name="Bank", branch_name="Main", account_name="Acc", account_no="111",
            bank_routing_no="999")
        cls.supplier_entity = ResolversAndValidators().resolve_subsidiary_entity(
            company=cls.company, entity_type=SubsidiaryEntityType.SUPPLIER, obj=cls.supplier)
        cls.customer_entity = ResolversAndValidators().resolve_subsidiary_entity(
            company=cls.company, entity_type=SubsidiaryEntityType.CUSTOMER, obj=cls.supplier)

        cls.bank = Bank.objects.create(
            company=cls.company, name="Test Bank", short_name="TB", created_by=cls.employee)
        cls.branch = BankBranch.objects.create(bank=cls.bank, branch_code="B1", branch_name="Main Branch")
        cls.bank_account = BankAccount.objects.create(
            bank=cls.bank, company=cls.company, branch=cls.branch, tagged_ledger_account=cls.bank_cash,
            currency=cls.currency, branch_name="Main", account_number="ACC-001",
            account_name="Operating", account_type="current_account", address="Dhaka", city="Dhaka",
            zip_code="1212", opening_date=date(TODAY.year, 1, 1), status=BankAccountStatus.ACTIVE,
            created_by=cls.employee)
        cls.bank_account2 = BankAccount.objects.create(
            bank=cls.bank, company=cls.company, branch=cls.branch, tagged_ledger_account=cls.bank_cash2,
            currency=cls.currency, branch_name="Main", account_number="ACC-002",
            account_name="Secondary", account_type="current_account", address="Dhaka", city="Dhaka",
            zip_code="1212", opening_date=date(TODAY.year, 1, 1), status=BankAccountStatus.ACTIVE,
            created_by=cls.employee)

        cls.cheque_book = ChequeBookService().create_book({
            "bank_account": str(cls.bank_account.pk), "cheque_book_no": "CB-001",
            "cheque_book_name": "Book", "prefix": "CHQ",
            "first_page_number": 1, "last_page_number": 50})

    # ── shared helpers ──────────────────────────────────────────────────────
    def gl_balance(self, bank_account=None):
        from accounting.bank_management.utils.bank_account_service import BankAccountService
        return BankAccountService().get_gl_balance(bank_account or self.bank_account)

    def make_payable(self, total="10000.000", status=None):
        """Minimal BILLED payable (PO + approved GRN) for vendor-payment tests."""
        from datetime import timedelta
        from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
        from inventory_management.warehouse_management.models import Warehouse
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus)
        from procurement.purchase_order.models import (
            PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices)
        from procurement.purchase_payable.models import (
            PurchasePayableRecord, PurchasePayableLineItem, PayableStatus)

        uom = UnitOfMeasure.objects.create(company=self.company, name=f"U{Decimal(total)}", symbol="pcs")
        cat = ItemCategory.objects.create(company=self.company, code=f"C{total}", name="Cat",
                                          inventory_account=self.clearing)
        sub = ItemSubCategory.objects.create(category=cat, name="Sub")
        item = Item.objects.create(company=self.company, sku=f"SKU{total}", sub_category=sub,
                                   name="It", base_uom=uom, purchase_uom=uom, sale_uom=uom)
        wh = Warehouse.objects.create(code=f"WH{total}", name="WH")
        po = PurchaseOrder(company=self.company, po_no=f"PO-{total}", supplier=self.supplier, purchase_currency=self.currency,
                           exchange_currency=self.currency, exchange_rate=Decimal("1"),
                           purchaser=self.employee, created_by=self.employee,
                           expected_delivery_date=TODAY + timedelta(days=7), delivery_address="A",
                           status=PurchaseOrderStatusChoices.FULLY_RECEIVED)
        po.save()
        po_line = PurchaseOrderLineItems.objects.create(
            purchase_order=po, line_no=1, item=item, order_unit=uom,
            ordered_quantity=Decimal("10"), unit_price=Decimal(total) / Decimal("10"),
            received_quantity=Decimal("10"), created_by=self.employee)
        grn = GoodsReceiptNote(purchase_order=po, warehouse=wh, challan_no=f"CHN-{total}",
                               receive_date=TODAY, received_by=self.employee, created_by=self.employee,
                               status=GoodsReceiptNoteStatus.APPROVED, approved_by=self.employee)
        grn.save()
        grn_line = GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=po_line, received_quantity=Decimal("10"),
            accepted_quantity=Decimal("10"), created_by=self.employee)
        gross = Decimal(total)
        payable = PurchasePayableRecord.objects.create(
            company=self.company, grn=grn, purchase_order=po, supplier=self.supplier,
            gross_amount=gross, tax_amount=Decimal("0"), landed_cost_amount=Decimal("0"),
            total_amount=gross, currency=self.currency, exchange_rate=Decimal("1"),
            total_amount_base=gross, settled_amount=Decimal("0"),
            status=status or PayableStatus.BILLED, ap_account=self.ap, is_system_created=True,
            created_by=self.employee)
        PurchasePayableLineItem.objects.create(
            payable_record=payable, line_no=1, grn_line=grn_line, po_line=po_line, item=item,
            accepted_quantity=Decimal("10"), unit_cost=Decimal(total) / Decimal("10"),
            gross_amount=gross, line_total=gross)
        return payable

    def make_bill(self, total="10000.000", ait="0"):
        """A POSTED vendor bill owing `total` (net of `ait` withheld on the bill) over a BILLED payable."""
        from procurement.vendor_bill.models import VendorBill, BillStatus
        payable = self.make_payable(total)
        bill = VendorBill.objects.create(
            company=self.company, purchase_order=payable.purchase_order, supplier=self.supplier,
            supplier_invoice_no=f"INV-{total}-{VendorBill.objects.count()}", supplier_invoice_date=TODAY,
            currency=self.currency, exchange_rate=Decimal("1"), status=BillStatus.POSTED,
            gross_amount=Decimal(total) + Decimal(ait), ait_amount=Decimal(ait),
            total_payable=Decimal(total), total_payable_base=Decimal(total), created_by=self.employee,
        )
        bill.payable_records.add(payable)
        return bill
