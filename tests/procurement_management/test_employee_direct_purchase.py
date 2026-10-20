"""
Direct Purchase from several local shops, settled against the employee.

The shape being tested is new in two ways, and both are where the money can go
wrong:

1. **There is no supplier.** One employee paid cash at several shops, each with
   its own challan, so the purchase carries `settlement_mode='EMPLOYEE'`, a NULL
   `supplier`, and one `PurchaseOrderChallan` ("shop bill") per shop. Every code
   path that used to dereference `po.supplier` must cope.
2. **The only accounting party is the buyer.** Receipt approval posts ONE
   voucher — Dr inventory / Dr input VAT / Cr the employee purchase account, one
   credit line per shop bill — and creates no GR-IR leg, no payable record and no
   vendor bill. The employee purchase account is a running (imprest) balance:
   advances debit it, purchases credit it, reimbursement debits it, returned
   excess credits it, and settlement means that balance is zero.

The account carries a REQUIRED employee sub-ledger policy here — the strictest
configuration, so an untagged line is a hard failure rather than a silent one.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIRequestFactory

from accounting.models import (
    Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal,
    JournalLine,
)
from accounting.bank_management.models import (
    Bank, BankAccount, BankAccountStatus, TreasuryAccountingConfig,
)
from accounting.payment_management.models import (
    PaymentMethod, PaymentStatus, PaymentType,
)
from accounting.payment_management.utils.payment_service import PaymentService
from accounting.receipt_management.models import ReceiptMethod, ReceiptType
from accounting.receipt_management.utils.receipt_service import ReceiptService
from accounting.subsidiary_ledger_management.models import (
    AccountSubLedgerPolicy, SubLedgerStrictness, SubsidiaryEntityType,
)
from cost_center.models import CostCenter, CostCenterType
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import (
    GRNApprovalService,
)
from inventory_management.manage_material_recieve.utils.grn_creation_service import (
    GRNCreationService,
)
from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from inventory_management.stock_management.models import InventoryStockLedger
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderAdjustment, PurchaseOrderChallan, PurchaseOrderLineItems,
    PurchaseOrderSettlementMode, PurchaseOrderStatusChoices,
)
from procurement.purchase_order.utils.purchase_order_utils import (
    PurchaseOrderUtils, recalculate_po_totals,
)
from procurement.purchase_payable.models import ProcurementAccountingConfig, PurchasePayableRecord
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Vendor
from supplier_management.utils.vendor_utils import VendorUtils

TODAY = date.today()
ZERO = D('0')


class EmployeePurchaseBase(TestCase):
    """A company set up to buy for cash: accounts, a bank, two shops, two items.

    Deliberately NOT built on `CostingFlowBase`: that fixture's PO has a
    supplier, and the whole point here is the shape where there is none.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='EDP01', company_name='Employee Purchase Co', company_short_name='EDP',
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id='EDPUSR01', company_reference_id='EDP01',
            employee_full_name='Rahim Buyer', employee_status='active',
        )
        cls.approver = EmployeeModelSnapshot.objects.create(
            employee_id='EDPUSR02', company_reference_id='EDP01',
            employee_full_name='EDP Approver', employee_status='active',
        )
        # Another company's employee — used to prove company scoping.
        cls.other_company = CompanyModelSnapShot.objects.create(
            reference_id='EDP02', company_name='Other Co', company_short_name='OTH',
        )
        cls.outsider = EmployeeModelSnapshot.objects.create(
            employee_id='OTHUSR01', company_reference_id='EDP02',
            employee_full_name='Outsider', employee_status='active',
        )

        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT',
        )
        config, _ = CompanyAccountingConfig.objects.get_or_create(
            company=cls.company, defaults={'currency': cls.currency},
        )
        if config.currency_id != cls.currency.pk:
            config.currency = cls.currency
            config.save(update_fields=['currency'])

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype,
                normal_balance=nb, created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        cls.inventory = acc('1001', 'Inventory', 'ASSET', 'DEBIT')
        cls.bank_gl = acc('1010', 'Bank Operating', 'ASSET', 'DEBIT')
        cls.employee_purchase = acc('1180', 'Employee Purchase Control', 'ASSET', 'DEBIT')
        cls.input_vat = acc('1300', 'Input VAT', 'ASSET', 'DEBIT')
        cls.grir = acc('2050', 'GR-IR Clearing', 'LIABILITY', 'CREDIT')
        cls.ap = acc('2001', 'Accounts Payable', 'LIABILITY', 'CREDIT')
        cls.other_charges = acc('5600', 'PO charges not in item cost', 'EXPENSE', 'DEBIT')
        cls.loss = acc('5700', 'Rejected goods loss', 'EXPENSE', 'DEBIT')
        cls.adjustment = acc('5800', 'Inventory adjustment', 'EXPENSE', 'DEBIT')

        # The strictest configuration: an EMPLOYEE tag is required on every line
        # that touches this account, so an untagged posting fails loudly.
        cls.policy = AccountSubLedgerPolicy.objects.create(
            company=cls.company, account=cls.employee_purchase,
            strictness=SubLedgerStrictness.REQUIRED, allow_employee=True,
        )

        cls.purchase_journal = Journal.objects.create(
            company=cls.company, name='Purchase Journal', category='PURCHASE',
            default_currency=cls.currency,
        )
        cls.payment_journal = Journal.objects.create(
            company=cls.company, name='Payment Journal', category='BANK',
            default_currency=cls.currency,
        )
        cls.receipt_journal = Journal.objects.create(
            company=cls.company, name='Receipt Journal', category='BANK',
            default_currency=cls.currency,
        )
        fy = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        FiscalPeriod.objects.create(
            fiscal_year=fy, name='Current', start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status='OPEN',
        )

        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name='General')
        cls.cost_center = CostCenter.objects.create(
            cost_center_type=cls.cc_type, cost_center_name='Stores', short_name='STR',
        )

        cls.proc_config = ProcurementAccountingConfig.objects.create(
            company=cls.company, default_ap_account=cls.grir,
            default_grn_journal=cls.purchase_journal, vendor_bill_journal=cls.purchase_journal,
            grni_ap_account=cls.ap, input_vat_account=cls.input_vat,
            other_po_charges_account=cls.other_charges,
            rejected_goods_loss_account=cls.loss,
            debit_note_journal=cls.purchase_journal,
            employee_purchase_account=cls.employee_purchase,
        )
        cls.treasury_config = TreasuryAccountingConfig.objects.create(
            company=cls.company, payment_journal=cls.payment_journal,
            receipt_journal=cls.receipt_journal, default_ap_control=cls.ap,
            default_cost_center=cls.cost_center,
        )

        cls.bank = Bank.objects.create(
            company=cls.company, name='Test Bank', short_name='TB', created_by=cls.employee,
        )
        cls.bank_account = BankAccount.objects.create(
            bank=cls.bank, company=cls.company, tagged_ledger_account=cls.bank_gl,
            currency=cls.currency, branch_name='Main', account_number='ACC-001',
            account_name='Operating', account_type='current_account', address='Dhaka',
            city='Dhaka', zip_code='1212', opening_date=date(TODAY.year, 1, 1),
            status=BankAccountStatus.ACTIVE, created_by=cls.employee,
        )

        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name='Pieces', symbol='pcs')
        category = ItemCategory.objects.create(
            company=cls.company, code='EDP-CAT', name='Hardware',
            inventory_account=cls.inventory, adjustment_account=cls.adjustment,
        )
        sub = ItemSubCategory.objects.create(category=category, name='Fittings')
        cls.item1 = Item.objects.create(
            company=cls.company, sku='EDP-1', sub_category=sub, name='Hinge',
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.item2 = Item.objects.create(
            company=cls.company, sku='EDP-2', sub_category=sub, name='Cable',
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.item3 = Item.objects.create(
            company=cls.company, sku='EDP-3', sub_category=sub, name='Switch',
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        from project_management.models import Project, ProjectType
        cls.project_type = ProjectType.objects.create(company=cls.company, type_name='Internal')
        cls.project = Project.objects.create(
            project_code='EDP-PRJ-01', project_type=cls.project_type,
            project_name='Head Office', short_name='HO',
        )
        # The warehouse is reached from a company through its project, which is how
        # every company-scoped warehouse lookup (the bulk spec included) finds it.
        cls.warehouse = Warehouse.objects.create(
            code='EDP-WH', name='Main Store', project=cls.project,
            cost_center=cls.cost_center,
        )

        # submit_po routes the purchase into the signatory queue, which needs an
        # engine and one layer to exist for this company.
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer
        cls.po_engine = ERPSignatoryEngine.objects.create(
            task_content_type=ContentType.objects.get_for_model(PurchaseOrder),
            company=cls.company, is_active=True,
        )
        cls.po_layer = ERPSignatoryLayer.objects.create(
            engine=cls.po_engine, layer_number=1, name='PO Approval Layer',
        )
        cls.po_layer.signatories.add(cls.approver)

        # One listed supplier (a full profile) and the shops the buyer used.
        cls.listed_supplier = Vendor.objects.create(
            company=cls.company, supplier_name='Listed Traders', office_address='Dhaka',
            bank_name='Bank', branch_name='Main', account_name='Acc', account_no='1',
            bank_routing_no='2',
        )

    # ── helpers ─────────────────────────────────────────────────────────────

    def setUp(self):
        # PO utils and the services resolve the acting employee through the HRM
        # client, which no test should reach over the network.
        patcher_user = patch(
            'authentication.user_handler.UserHandler.prepare_user_data',
            return_value={'user_id': self.employee.employee_id},
        )
        patcher_user.start()
        self.addCleanup(patcher_user.stop)
        patcher_token = patch('authentication.client.HRMAuthClient.validate_token',
                              return_value={'user_id': self.employee.employee_id})
        patcher_token.start()
        self.addCleanup(patcher_token.stop)

    def po_utils(self, query=None):
        """`PurchaseOrderUtils` with this company as the user's whole scope."""
        from rest_framework.request import Request

        factory = APIRequestFactory()
        # A DRF Request, not the raw WSGI one: the serializers read
        # `request.query_params`.
        request = Request(factory.post('/', query or {}))
        request.user = MagicMock()
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ), patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location',
            return_value=([], []),
        ):
            return PurchaseOrderUtils(request)

    def drf_request(self):
        """A DRF request — the serializers read `request.query_params`."""
        from rest_framework.request import Request
        request = Request(APIRequestFactory().get('/'))
        request.user = MagicMock()
        return request

    def vendor_utils(self):
        factory = APIRequestFactory()
        request = factory.post('/')
        request.user = MagicMock()
        utils = VendorUtils(request)
        utils._get_user_company = lambda: self.company
        return utils

    def quick_shop(self, name, **extra):
        payload = {'vendor_name': name}
        payload.update(extra)
        return self.vendor_utils().quick_create_local_shop(payload)

    def make_shop(self, name):
        """A local shop as the quick-create endpoint leaves it."""
        return Vendor.objects.create(
            company=self.company, supplier_name=name, is_local_shop=True,
        )

    def make_employee_po(self, shops_and_lines, *, status=PurchaseOrderStatusChoices.APPROVED,
                         po_no=None, employee=None, adjustments=(), ait_percent=None):
        """Build an employee-settled purchase directly.

        `shops_and_lines` is `[(vendor, challan_no, [(item, qty, price, vat%), …]), …]`.
        Returns `(po, [shop bills], [lines])`.
        """
        po = PurchaseOrder(
            company=self.company, supplier=None,
            settlement_mode=PurchaseOrderSettlementMode.EMPLOYEE,
            settlement_employee=employee or self.employee,
            purchase_currency=self.currency, exchange_currency=self.currency,
            exchange_rate=D('1.000'), purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY + timedelta(days=1), delivery_address='Site',
            po_creation_mode='direct', status=status,
        )
        if po_no:
            po.po_no = po_no
        po.save()

        bills, lines, line_no = [], [], 0
        for vendor, challan_no, rows in shops_and_lines:
            bill = PurchaseOrderChallan.objects.create(
                purchase_order=po, supplier=vendor, challan_no=challan_no,
                challan_date=TODAY, created_by=self.employee,
            )
            bills.append(bill)
            for item, qty, price, vat in rows:
                line_no += 1
                lines.append(PurchaseOrderLineItems.objects.create(
                    purchase_order=po, line_no=line_no, challan=bill, item=item,
                    order_unit=self.uom, ordered_quantity=D(qty), unit_price=D(price),
                    value_added_tax_percentage=D(vat),
                    advance_income_tax_percentage=D(ait_percent or '0'),
                    created_by=self.employee,
                ))
        for seq, (name, direction, amount, in_cost) in enumerate(adjustments, start=1):
            PurchaseOrderAdjustment.objects.create(
                purchase_order=po, sequence=seq, name=name, direction=direction,
                amount=D(amount), in_item_cost=in_cost,
            )
        recalculate_po_totals(po)
        po.refresh_from_db()
        return po, bills, lines

    def receive(self, po, quantities, *, challan_no=None, transport=None, approve=True):
        """Create (and by default approve) one receipt covering the given PO lines."""
        service = GRNCreationService(employee=self.employee)
        grn, errors = service.create_po_grn(
            po=po, warehouse_id=str(self.warehouse.pk), challan_no=challan_no,
            receive_date=TODAY.isoformat(),
            lines=[
                {
                    'po_line_item_id': str(line.pk),
                    'received_quantity': str(qty),
                    'transport_cost': str(transport) if (transport and index == 0) else None,
                }
                for index, (line, qty) in enumerate(quantities)
            ],
            strict=True,
        )
        self.assertEqual(errors, [])
        if approve:
            GoodsReceiptNote.objects.filter(pk=grn.pk).update(
                status=GoodsReceiptNoteStatus.INSPECTED, inspected_by=self.employee,
            )
            grn.refresh_from_db()
            GRNApprovalService()._execute_approval_cascade(grn, self.approver)
            grn.refresh_from_db()
        return grn

    # ── assertions on the ledger ───────────────────────────────────────────

    @staticmethod
    def sides(entry):
        """`{account_id: (total debit, total credit)}` for one voucher."""
        out = {}
        for line in JournalLine.objects.filter(entry=entry):
            dr, cr = out.get(line.account_id, (ZERO, ZERO))
            out[line.account_id] = (dr + line.debit, cr + line.credit)
        return out

    def assert_balanced(self, entry):
        rows = JournalLine.objects.filter(entry=entry)
        self.assertEqual(
            sum(r.debit for r in rows), sum(r.credit for r in rows),
            f'Voucher {entry.doc_no} does not balance.',
        )

    def employee_lines(self, entry, employee=None):
        """The voucher's lines on the employee purchase account."""
        return list(
            JournalLine.objects.filter(entry=entry, account=self.employee_purchase)
            .order_by('line_no')
        )

    def employee_balance(self, employee=None):
        """Net POSTED balance on the employee purchase account for one employee.

        Positive = the employee is holding company money; negative = the company
        owes them.
        """
        from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
            get_employee_subsidiary,
        )
        from django.db.models import Sum
        entity = get_employee_subsidiary(self.company, employee or self.employee)
        agg = JournalLine.objects.filter(
            entry__company=self.company, entry__status='POSTED',
            account=self.employee_purchase, subsidiary_entity=entity,
        ).aggregate(dr=Sum('debit'), cr=Sum('credit'))
        return (agg['dr'] or ZERO) - (agg['cr'] or ZERO)

    def post_voucher(self, entry):
        """Finance verifying the receipt voucher — the step that moves the balance."""
        from accounting.journal.posting_engine import PostingEngine
        from accounting.models import JournalEntry
        # post_entry runs the real validation — period, balance, COA context and the
        # sub-ledger policy — but the status transition itself belongs to the
        # voucher approval queue, so it is applied here directly.
        PostingEngine().post_entry(entry)
        JournalEntry.objects.filter(pk=entry.pk).update(status='POSTED')
        entry.refresh_from_db()
        return entry

    # ── payment / receipt helpers ──────────────────────────────────────────

    def pay_employee(self, amount, *, po=None, employee=None, ap_account=None):
        """An EMPLOYEE payment run all the way to POSTED."""
        service = PaymentService()
        payment = service.create_payment({
            'payment_type': PaymentType.EMPLOYEE,
            'payee_employee': (employee or self.employee).employee_id,
            'related_purchase_order': str(po.pk) if po is not None else None,
            'bank_account': str(self.bank_account.pk),
            'payment_method': PaymentMethod.EFT,
            'amount': str(amount),
            'payment_date': TODAY.isoformat(),
            'ap_account': str(ap_account.pk) if ap_account is not None else None,
        }, self.employee)
        service.submit(payment, self.employee)
        service.approve(payment, self.approver)
        service.release(payment, self.approver)
        service.post(payment, self.approver)
        payment.refresh_from_db()
        return payment

    def take_back(self, amount, *, employee=None):
        """The employee handing back unspent advance — run to POSTED."""
        service = ReceiptService()
        receipt = service.create_receipt({
            'receipt_type': ReceiptType.EMPLOYEE_REFUND,
            'payer_employee': (employee or self.employee).employee_id,
            'bank_account': str(self.bank_account.pk),
            'receipt_method': ReceiptMethod.EFT,
            'amount': str(amount),
            'receipt_date': TODAY.isoformat(),
        }, self.employee)
        service.submit(receipt, self.employee)
        service.approve(receipt, self.approver)
        service.post(receipt, self.approver)
        receipt.refresh_from_db()
        return receipt


# ─────────────────────────────────────────────────────────────────────────────
# 1. Three shops, one purchase, one receipt, one voucher
# ─────────────────────────────────────────────────────────────────────────────

class OnePurchaseAcrossThreeShopsTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop_a = self.quick_shop('Rahim Hardware', contact_no='01700000000')
        self.shop_b = self.quick_shop('Karim Electric')
        self.po, self.bills, self.lines = self.make_employee_po([
            (Vendor.objects.get(pk=self.shop_a['id']), '114', [
                (self.item1, '10', '100', '0'),
                (self.item2, '5', '40', '0'),
            ]),
            (Vendor.objects.get(pk=self.shop_b['id']), '7781', [
                (self.item3, '2', '250', '0'),
            ]),
            (self.listed_supplier, '52', [
                (self.item1, '4', '120', '0'),
                (self.item2, '6', '35', '0'),
            ]),
        ])

    def test_the_purchase_holds_three_shop_bills_and_no_supplier(self):
        self.assertIsNone(self.po.supplier_id)
        self.assertTrue(self.po.is_employee_settled)
        self.assertEqual(self.po.shop_bills.count(), 3)
        self.assertEqual(self.po.settlement_employee_id, self.employee.employee_id)
        # Every line knows which shop's bill it came off.
        self.assertEqual(self.po.line_items.filter(challan__isnull=True).count(), 0)

    def test_one_receipt_covers_every_shop_and_needs_no_header_challan(self):
        grn = self.receive(self.po, [(line, line.ordered_quantity) for line in self.lines])
        self.assertIsNone(grn.challan_no)
        self.assertEqual(grn.line_items.count(), 5)
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.APPROVED)
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.FULLY_RECEIVED)

    def test_the_voucher_balances_and_credits_each_shop_bill_separately(self):
        grn = self.receive(self.po, [(line, line.ordered_quantity) for line in self.lines])
        entry = grn.journal_entry
        self.assert_balanced(entry)

        sides = self.sides(entry)
        # 10×100 + 5×40 + 2×250 + 4×120 + 6×35 = 1,000 + 200 + 500 + 480 + 210
        self.assertEqual(sides[self.inventory.pk][0], D('2390.000'))
        self.assertEqual(sides[self.employee_purchase.pk][1], D('2390.000'))

        credit_lines = self.employee_lines(entry)
        self.assertEqual(len(credit_lines), 3, 'one credit line per shop bill')
        self.assertEqual(
            [line.credit for line in credit_lines],
            [D('1200.000'), D('500.000'), D('690.000')],
        )
        # Each line names the shop and the document the buyer is holding.
        descriptions = ' | '.join(line.description for line in credit_lines)
        self.assertIn('Rahim Hardware — 114', descriptions)
        self.assertIn('Karim Electric — 7781', descriptions)
        self.assertIn('Listed Traders — 52', descriptions)

    def test_every_employee_line_is_tagged_with_the_buyer(self):
        grn = self.receive(self.po, [(line, line.ordered_quantity) for line in self.lines])
        for line in self.employee_lines(grn.journal_entry):
            self.assertEqual(line.subsidiary_entity_type, SubsidiaryEntityType.EMPLOYEE)
            self.assertEqual(line.subsidiary_name, self.employee.employee_full_name)

    def test_no_gr_ir_leg_no_payable_and_no_vendor_bill(self):
        grn = self.receive(self.po, [(line, line.ordered_quantity) for line in self.lines])
        sides = self.sides(grn.journal_entry)
        self.assertNotIn(self.grir.pk, sides)
        self.assertNotIn(self.ap.pk, sides)
        self.assertIsNone(grn.purchase_payable_id)
        self.assertFalse(PurchasePayableRecord.objects.filter(purchase_order=self.po).exists())

    def test_stock_arrives_at_the_same_value_the_voucher_debits(self):
        grn = self.receive(self.po, [(line, line.ordered_quantity) for line in self.lines])
        ledger_value = sum(
            (row.total_cost or ZERO)
            for row in InventoryStockLedger.objects.filter(grn=grn)
        )
        self.assertEqual(ledger_value, self.sides(grn.journal_entry)[self.inventory.pk][0])


# ─────────────────────────────────────────────────────────────────────────────
# 2. Quick-added shops, and upgrading one to a full supplier
# ─────────────────────────────────────────────────────────────────────────────

class LocalShopQuickCreateTests(EmployeePurchaseBase):

    def test_a_shop_is_created_with_nothing_but_a_name(self):
        data = self.quick_shop('Rahim Hardware')
        self.assertFalse(data['reused'])
        shop = Vendor.objects.get(pk=data['id'])
        self.assertTrue(shop.is_local_shop)
        self.assertEqual(shop.office_address, '')
        self.assertEqual(shop.bank_name, '')

    def test_typing_the_same_name_again_reuses_the_shop(self):
        first = self.quick_shop('Rahim Hardware')
        again = self.quick_shop('  rahim HARDWARE ')
        self.assertTrue(again['reused'])
        self.assertEqual(again['id'], first['id'])
        self.assertEqual(
            Vendor.objects.filter(company=self.company, supplier_name__iexact='Rahim Hardware').count(),
            1,
            'a near-duplicate shop would split the same seller across two parties',
        )

    def test_a_shop_is_a_usable_subsidiary_party_from_the_start(self):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
        data = self.quick_shop('Rahim Hardware')
        self.assertTrue(
            SubsidiaryEntity.objects.filter(
                company=self.company, entity_type=SubsidiaryEntityType.SUPPLIER,
                object_id=str(data['id']),
            ).exists(),
            'the existing Vendor signal must fire for a quick-added shop too',
        )

    def test_a_nameless_shop_is_refused(self):
        with self.assertRaises(ValidationError):
            self.quick_shop('   ')

    def test_upgrading_to_a_full_supplier_demands_the_whole_profile(self):
        from supplier_management.serializers.vendor_serializers import VendorUpdateSerializer
        shop = self.make_shop('Rahim Hardware')

        incomplete = VendorUpdateSerializer(
            instance=shop, data={'is_local_shop': False}, partial=True,
            context={'company': self.company},
        )
        self.assertFalse(incomplete.is_valid())
        for field in ('office_address', 'bank_name', 'account_no', 'bank_routing_no'):
            self.assertIn(field, incomplete.errors)

        complete = VendorUpdateSerializer(
            instance=shop, partial=True, context={'company': self.company},
            data={
                'is_local_shop': False, 'office_address': 'Dhaka', 'bank_name': 'Bank',
                'branch_name': 'Main', 'account_name': 'Rahim Hardware',
                'account_no': '12345', 'bank_routing_no': '99',
            },
        )
        self.assertTrue(complete.is_valid(), complete.errors)

    def test_a_local_shop_itself_needs_no_bank_details(self):
        from supplier_management.serializers.vendor_serializers import VendorCreateSerializer
        serializer = VendorCreateSerializer(
            data={'vendor_name': 'Corner Shop', 'is_local_shop': True},
            context={'company': self.company},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_a_full_supplier_still_needs_its_bank_details(self):
        from supplier_management.serializers.vendor_serializers import VendorCreateSerializer
        serializer = VendorCreateSerializer(
            data={'vendor_name': 'Proper Supplier Ltd'},
            context={'company': self.company},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('bank_name', serializer.errors)


# ─────────────────────────────────────────────────────────────────────────────
# 3. The same cash memo may not be claimed twice
# ─────────────────────────────────────────────────────────────────────────────

class DuplicateClaimTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop = self.make_shop('Rahim Hardware')
        self.first, _bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)

    def _create_second(self, challan_no='114'):
        return self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'settlement_employee_id': self.employee.employee_id,
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [{
                'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': challan_no,
                'challan_date': TODAY.isoformat(),
            }],
            'line_items': [{
                'shop_bill_ref': 'A', 'item_id': str(self.item1.pk),
                'order_unit_id': str(self.uom.pk), 'ordered_quantity': '3',
                'unit_price': '100',
            }],
        })

    def test_the_same_shop_and_challan_on_another_purchase_is_refused(self):
        response = self._create_second()
        self.assertEqual(response.status_code, 400)
        self.assertIn('already been claimed', response.data['error'])
        self.assertIn(self.first.po_no, response.data['error'])

    def test_a_different_challan_from_the_same_shop_is_fine(self):
        response = self._create_second(challan_no='115')
        self.assertEqual(response.status_code, 201, response.data)

    def test_cancelling_the_first_purchase_releases_its_challan(self):
        self.first.status = PurchaseOrderStatusChoices.CANCELLED
        self.first.save(update_fields=['status'])
        response = self._create_second()
        self.assertEqual(response.status_code, 201, response.data)

    def test_the_same_challan_twice_inside_one_purchase_is_refused(self):
        response = self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'settlement_employee_id': self.employee.employee_id,
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [
                {'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': '900'},
                {'ref': 'B', 'supplier_id': str(self.shop.pk), 'challan_no': '900'},
            ],
            'line_items': [{
                'shop_bill_ref': 'A', 'item_id': str(self.item1.pk),
                'order_unit_id': str(self.uom.pk), 'ordered_quantity': '1',
                'unit_price': '10',
            }],
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('appears twice', response.data['error'])

    def test_a_shop_bill_needs_a_challan_or_an_invoice_number(self):
        with self.assertRaises(ValidationError):
            PurchaseOrderChallan.objects.create(
                purchase_order=self.first, supplier=self.shop, created_by=self.employee,
            )


# ─────────────────────────────────────────────────────────────────────────────
# 4. What the purchase itself refuses
# ─────────────────────────────────────────────────────────────────────────────

class EmployeePurchaseRulesTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop = self.make_shop('Rahim Hardware')

    def test_submitting_is_blocked_while_a_line_has_no_shop_bill(self):
        po, bills, lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)
        orphan = PurchaseOrderLineItems.objects.create(
            purchase_order=po, line_no=99, challan=None, item=self.item2,
            order_unit=self.uom, ordered_quantity=D('1'), unit_price=D('10'),
            created_by=self.employee,
        )
        response = self.po_utils().submit_po(po)
        self.assertEqual(response.status_code, 400)
        self.assertIn('must belong to a shop bill', response.data['error'])
        self.assertIn('99', response.data['error'])
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.DRAFT)

        orphan.challan = bills[0]
        orphan.save()
        again = self.po_utils().submit_po(po)
        self.assertEqual(again.status_code, 200, again.data)
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.PENDING_APPROVAL)

    def test_submitting_needs_at_least_one_shop_bill(self):
        po, bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)
        po.line_items.all().delete()
        bills[0].delete()
        response = self.po_utils().submit_po(po)
        self.assertEqual(response.status_code, 400)
        self.assertIn('shop bill is required', response.data['error'])

    def test_a_supplier_may_not_be_set_on_an_employee_purchase(self):
        po, _bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '1', '10', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)
        po.supplier = self.listed_supplier
        with self.assertRaises(ValidationError) as ctx:
            po.save()
        self.assertIn('supplier', ctx.exception.message_dict)

    def test_only_a_direct_purchase_can_be_settled_with_an_employee(self):
        po = PurchaseOrder(
            company=self.company, supplier=None,
            settlement_mode=PurchaseOrderSettlementMode.EMPLOYEE,
            settlement_employee=self.employee,
            purchase_currency=self.currency, exchange_currency=self.currency,
            purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY, delivery_address='Site',
            po_creation_mode='from_requisition',
        )
        with self.assertRaises(ValidationError) as ctx:
            po.save()
        self.assertIn('settlement_mode', ctx.exception.message_dict)

    def test_an_employee_purchase_must_name_its_buyer(self):
        po = PurchaseOrder(
            company=self.company, supplier=None,
            settlement_mode=PurchaseOrderSettlementMode.EMPLOYEE,
            settlement_employee=None,
            purchase_currency=self.currency, exchange_currency=self.currency,
            purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY, delivery_address='Site',
            po_creation_mode='direct',
        )
        with self.assertRaises(ValidationError) as ctx:
            po.save()
        self.assertIn('settlement_employee', ctx.exception.message_dict)

    def test_advance_recovery_is_refused_on_an_employee_purchase(self):
        po, _bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '1', '10', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)
        po.advance_recovery_percent = D('50')
        with self.assertRaises(ValidationError) as ctx:
            po.save()
        self.assertIn('advance_recovery_percent', ctx.exception.message_dict)

    def test_creating_one_forces_ait_to_zero(self):
        response = self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'default_advance_income_tax_percentage': '5',
            'advance_recovery_percent': '10',
            'shop_bills': [{'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': '300'}],
            'line_items': [{
                'shop_bill_ref': 'A', 'item_id': str(self.item1.pk),
                'order_unit_id': str(self.uom.pk), 'ordered_quantity': '2',
                'unit_price': '100', 'advance_income_tax_percentage': '5',
            }],
        })
        self.assertEqual(response.status_code, 201, response.data)
        po = PurchaseOrder.objects.get(pk=response.data['data']['id'])
        # Nothing is withheld from a cash memo, and there is no supplier advance
        # to recover against.
        self.assertEqual(po.advance_income_tax_amount, ZERO)
        self.assertEqual(po.default_advance_income_tax_percentage, ZERO)
        self.assertIsNone(po.advance_recovery_percent)
        self.assertEqual(po.line_items.get().advance_income_tax_percentage, ZERO)

    def test_the_buyer_must_belong_to_the_same_company(self):
        response = self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'settlement_employee_id': self.outsider.employee_id,
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [{'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': '301'}],
            'line_items': [{
                'shop_bill_ref': 'A', 'item_id': str(self.item1.pk),
                'order_unit_id': str(self.uom.pk), 'ordered_quantity': '1', 'unit_price': '10',
            }],
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('same company', response.data['error'])

    def test_creating_one_without_a_buyer_defaults_to_the_person_recording_it(self):
        response = self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [{'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': '302'}],
            'line_items': [{
                'shop_bill_ref': 'A', 'item_id': str(self.item1.pk),
                'order_unit_id': str(self.uom.pk), 'ordered_quantity': '1', 'unit_price': '10',
            }],
        })
        self.assertEqual(response.status_code, 201, response.data)
        po = PurchaseOrder.objects.get(pk=response.data['data']['id'])
        self.assertEqual(po.settlement_employee_id, self.employee.employee_id)

    def test_a_single_shop_purchase_needs_no_per_line_handle(self):
        response = self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [{'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': '303'}],
            'line_items': [{
                'item_id': str(self.item1.pk), 'order_unit_id': str(self.uom.pk),
                'ordered_quantity': '1', 'unit_price': '10',
            }],
        })
        self.assertEqual(response.status_code, 201, response.data)
        po = PurchaseOrder.objects.get(pk=response.data['data']['id'])
        self.assertEqual(po.line_items.get().challan_id, po.shop_bills.get().pk)

    def test_a_line_naming_an_unknown_shop_bill_is_refused(self):
        with self.assertRaises(ValidationError) as ctx:
            self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [
                {'ref': 'A', 'supplier_id': str(self.shop.pk), 'challan_no': '304'},
                {'ref': 'B', 'supplier_id': str(self.listed_supplier.pk), 'challan_no': '305'},
            ],
                'line_items': [{
                    'shop_bill_ref': 'Z', 'item_id': str(self.item1.pk),
                    'order_unit_id': str(self.uom.pk), 'ordered_quantity': '1',
                    'unit_price': '10',
                }],
            })
        self.assertIn('shop_bill_ref', str(ctx.exception))

    def test_assigning_a_supplier_is_refused(self):
        po, _bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '1', '10', '0')]),
        ], status=PurchaseOrderStatusChoices.PENDING_APPROVAL)
        response = self.po_utils().assign_supplier_to_po(
            po, {'supplier_id': str(self.listed_supplier.pk)},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('no supplier to assign', response.data['error'])

    def test_a_shop_bill_carrying_items_cannot_be_deleted(self):
        po, bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '1', '10', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)
        response = self.po_utils().delete_shop_bill(po, str(bills[0].pk))
        self.assertEqual(response.status_code, 400)
        self.assertIn('still carries item', response.data['error'])

    def test_a_shop_bill_can_be_added_and_corrected_while_draft(self):
        po, bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '1', '10', '0')]),
        ], status=PurchaseOrderStatusChoices.DRAFT)
        added = self.po_utils().add_shop_bill(po, {
            'supplier_id': str(self.listed_supplier.pk), 'invoice_no': 'INV-9',
        })
        self.assertEqual(added.status_code, 201, added.data)
        bill_id = added.data['data']['id']

        updated = self.po_utils().update_shop_bill(po, bill_id, {'invoice_no': 'INV-10'})
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data['data']['invoice_no'], 'INV-10')

        removed = self.po_utils().delete_shop_bill(po, bill_id)
        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertEqual(po.shop_bills.count(), 1)

    def test_shop_bills_are_frozen_once_the_purchase_is_approved(self):
        po, _bills, _lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '1', '10', '0')]),
        ])
        response = self.po_utils().add_shop_bill(po, {
            'supplier_id': str(self.listed_supplier.pk), 'challan_no': '400',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('DRAFT or REJECTED', response.data['error'])


# ─────────────────────────────────────────────────────────────────────────────
# 5. Advance first, purchase smaller, excess handed back → balance zero
# ─────────────────────────────────────────────────────────────────────────────

class AdvanceThenPurchaseTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop = self.make_shop('Rahim Hardware')

    def test_advance_purchase_and_returned_excess_settle_to_zero(self):
        advance = self.pay_employee('2000.000')
        self.assertEqual(advance.status, PaymentStatus.POSTED)
        self.assertEqual(advance.ap_account_id, self.employee_purchase.pk)
        # The buyer is holding 2,000 of the company's money.
        self.assertEqual(self.employee_balance(), D('2000.000'))

        po, _bills, lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '150', '0')]),
        ])
        grn = self.receive(po, [(lines[0], '10')])
        self.post_voucher(grn.journal_entry)
        # 2,000 advanced − 1,500 spent = 500 still in the buyer's pocket.
        self.assertEqual(self.employee_balance(), D('500.000'))

        self.take_back('500.000')
        self.assertEqual(self.employee_balance(), ZERO, 'the purchase is settled')

    def test_the_advance_voucher_is_tagged_with_the_employee(self):
        advance = self.pay_employee('1000.000')
        lines = self.employee_lines(advance.journal_entry)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].debit, D('1000.000'))
        self.assertEqual(lines[0].subsidiary_entity_type, SubsidiaryEntityType.EMPLOYEE)

    def test_an_employee_payment_needs_an_employee(self):
        with self.assertRaises(ValidationError) as ctx:
            PaymentService().create_payment({
                'payment_type': PaymentType.EMPLOYEE,
                'bank_account': str(self.bank_account.pk),
                'payment_method': PaymentMethod.EFT,
                'amount': '100',
                'payment_date': TODAY.isoformat(),
            }, self.employee)
        self.assertIn('payee_employee', str(ctx.exception))

    def test_an_employee_payment_cannot_also_name_a_supplier(self):
        with self.assertRaises(ValidationError) as ctx:
            PaymentService().create_payment({
                'payment_type': PaymentType.EMPLOYEE,
                'payee_employee': self.employee.employee_id,
                'supplier': str(self.listed_supplier.pk),
                'bank_account': str(self.bank_account.pk),
                'payment_method': PaymentMethod.EFT,
                'amount': '100',
                'payment_date': TODAY.isoformat(),
            }, self.employee)
        self.assertIn('cannot also name a supplier', str(ctx.exception))

    def test_paying_an_employee_of_another_company_is_refused(self):
        with self.assertRaises(ValidationError) as ctx:
            PaymentService().create_payment({
                'payment_type': PaymentType.EMPLOYEE,
                'payee_employee': self.outsider.employee_id,
                'bank_account': str(self.bank_account.pk),
                'payment_method': PaymentMethod.EFT,
                'amount': '100',
                'payment_date': TODAY.isoformat(),
            }, self.employee)
        self.assertIn('different company', str(ctx.exception))

    def test_linking_a_supplier_purchase_to_an_employee_payment_is_refused(self):
        supplier_po = PurchaseOrder.objects.create(
            company=self.company, supplier=self.listed_supplier,
            purchase_currency=self.currency, exchange_currency=self.currency,
            purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY, delivery_address='Site',
            po_creation_mode='direct', status=PurchaseOrderStatusChoices.APPROVED,
        )
        with self.assertRaises(ValidationError) as ctx:
            PaymentService().create_payment({
                'payment_type': PaymentType.EMPLOYEE,
                'payee_employee': self.employee.employee_id,
                'related_purchase_order': str(supplier_po.pk),
                'bank_account': str(self.bank_account.pk),
                'payment_method': PaymentMethod.EFT,
                'amount': '100',
                'payment_date': TODAY.isoformat(),
            }, self.employee)
        self.assertIn('vendor bill instead', str(ctx.exception))


# ─────────────────────────────────────────────────────────────────────────────
# 6. Out of pocket, reimbursement, partial receipts, top-up
# ─────────────────────────────────────────────────────────────────────────────

class ReimbursementTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop = self.make_shop('Rahim Hardware')

    def test_out_of_pocket_then_reimbursed_settles_to_zero(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ])
        grn = self.receive(po, [(lines[0], '10')])
        self.post_voucher(grn.journal_entry)
        # Negative: the company owes the buyer what they spent.
        self.assertEqual(self.employee_balance(), D('-1000.000'))

        self.pay_employee('1000.000', po=po)
        self.assertEqual(self.employee_balance(), ZERO)

    def test_a_partial_receipt_only_owes_what_arrived(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ])
        first = self.receive(po, [(lines[0], '4')])
        self.post_voucher(first.journal_entry)
        self.assertEqual(self.employee_balance(), D('-400.000'))
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.PARTIALLY_RECEIVED)

        second = self.receive(po, [(lines[0], '6')])
        self.post_voucher(second.journal_entry)
        self.assertEqual(self.employee_balance(), D('-1000.000'))
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.FULLY_RECEIVED)
        # Still never billed: there is no supplier to bill.
        self.assertFalse(PurchasePayableRecord.objects.filter(purchase_order=po).exists())

    def test_a_purchase_larger_than_the_advance_is_topped_up(self):
        self.pay_employee('600.000')
        po, _bills, lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ])
        grn = self.receive(po, [(lines[0], '10')])
        self.post_voucher(grn.journal_entry)
        self.assertEqual(self.employee_balance(), D('-400.000'))

        self.pay_employee('400.000', po=po)
        self.assertEqual(self.employee_balance(), ZERO)

    def test_the_settlement_endpoint_reports_the_balance_and_the_shops(self):
        po, bills, lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
            (self.listed_supplier, '52', [(self.item2, '5', '40', '0')]),
        ])
        grn = self.receive(po, [(lines[0], '10'), (lines[1], '5')])
        self.post_voucher(grn.journal_entry)
        payment = self.pay_employee('1200.000', po=po)

        response = self.po_utils().get_employee_settlement(po)
        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data['settlement_mode'], 'EMPLOYEE')
        self.assertEqual(data['settlement_employee']['employee_id'], self.employee.employee_id)
        self.assertEqual(len(data['shop_bills']), 2)
        self.assertEqual(
            {row['shop'] for row in data['shop_bills']},
            {'Rahim Hardware', 'Listed Traders'},
        )
        self.assertTrue(all(row['fully_received'] for row in data['shop_bills']))
        self.assertEqual([v['grn_no'] for v in data['vouchers']], [grn.grn_no])
        self.assertEqual([p['payment_no'] for p in data['payments']], [payment.payment_no])
        self.assertEqual(data['employee_balance']['net_balance'], ZERO)
        self.assertFalse(data['employee_balance']['company_owes_employee'])

    def test_the_settlement_endpoint_refuses_a_supplier_purchase(self):
        supplier_po = PurchaseOrder.objects.create(
            company=self.company, supplier=self.listed_supplier,
            purchase_currency=self.currency, exchange_currency=self.currency,
            purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY, delivery_address='Site',
            po_creation_mode='direct', status=PurchaseOrderStatusChoices.APPROVED,
        )
        response = self.po_utils().get_employee_settlement(supplier_po)
        self.assertEqual(response.status_code, 400)
        self.assertIn('settled with a supplier', response.data['error'])


# ─────────────────────────────────────────────────────────────────────────────
# 7. VAT, PO adjustments and the transport the buyer paid
# ─────────────────────────────────────────────────────────────────────────────

class VatChargesAndTransportTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop_a = self.make_shop('Rahim Hardware')
        self.shop_b = self.make_shop('Karim Electric')

    def test_vat_on_one_shop_only_is_debited_to_input_vat_and_credited_to_the_buyer(self):
        po, bills, lines = self.make_employee_po([
            # Only the first shop gave a VAT invoice.
            (self.shop_a, '114', [(self.item1, '10', '100', '15')]),
            (self.shop_b, '7781', [(self.item2, '5', '40', '0')]),
        ])
        grn = self.receive(po, [(lines[0], '10'), (lines[1], '5')])
        entry = grn.journal_entry
        self.assert_balanced(entry)

        sides = self.sides(entry)
        self.assertEqual(sides[self.inventory.pk][0], D('1200.000'))   # 1,000 + 200
        self.assertEqual(sides[self.input_vat.pk][0], D('150.000'))    # 15% of 1,000
        self.assertEqual(sides[self.employee_purchase.pk][1], D('1350.000'))

        credits = {line.description: line.credit for line in self.employee_lines(entry)}
        self.assertEqual(
            credits[f'Rahim Hardware — 114 — {grn.grn_no}'], D('1150.000'),
        )
        self.assertEqual(
            credits[f'Karim Electric — 7781 — {grn.grn_no}'], D('200.000'),
        )

    def test_only_the_received_share_of_vat_is_claimed(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '15')]),
        ])
        grn = self.receive(po, [(lines[0], '4')])
        sides = self.sides(grn.journal_entry)
        self.assertEqual(sides[self.input_vat.pk][0], D('60.000'))  # 15% of 400
        self.assertEqual(sides[self.employee_purchase.pk][1], D('460.000'))

    def test_a_charge_not_in_item_cost_is_booked_separately_and_owed_to_the_buyer(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '0')]),
        ], adjustments=(
            ('Rickshaw fare', 'ADD', '200', True),     # in item cost → inside stock value
            ('Service charge', 'ADD', '100', False),   # not in item cost → its own account
        ))
        grn = self.receive(po, [(lines[0], '10')])
        entry = grn.journal_entry
        self.assert_balanced(entry)

        sides = self.sides(entry)
        self.assertEqual(sides[self.inventory.pk][0], D('1200.000'))       # 1,000 + 200
        self.assertEqual(sides[self.other_charges.pk][0], D('100.000'))
        # Everything the buyer laid out: goods + both charges.
        self.assertEqual(sides[self.employee_purchase.pk][1], D('1300.000'))

    def test_a_deduction_not_in_item_cost_reduces_what_is_owed(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '0')]),
        ], adjustments=(('Shop rebate', 'DEDUCT', '150', False),))
        grn = self.receive(po, [(lines[0], '10')])
        entry = grn.journal_entry
        self.assert_balanced(entry)
        sides = self.sides(entry)
        self.assertEqual(sides[self.inventory.pk][0], D('1000.000'))
        self.assertEqual(sides[self.other_charges.pk][1], D('150.000'))
        self.assertEqual(sides[self.employee_purchase.pk][1], D('850.000'))

    def test_transport_entered_on_the_receipt_is_owed_to_the_buyer_too(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '0')]),
        ])
        grn = self.receive(po, [(lines[0], '10')], transport='250')
        entry = grn.journal_entry
        self.assert_balanced(entry)

        sides = self.sides(entry)
        # The buyer paid the van as well, so it rides inside stock value and is
        # credited to them — never to a landed-cost clearing account.
        self.assertEqual(sides[self.inventory.pk][0], D('1250.000'))
        self.assertEqual(sides[self.employee_purchase.pk][1], D('1250.000'))
        self.assertNotIn(self.grir.pk, sides)


# ─────────────────────────────────────────────────────────────────────────────
# 8. Misconfiguration must fail before any stock moves
# ─────────────────────────────────────────────────────────────────────────────

class ApprovalPreconditionTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop = self.make_shop('Rahim Hardware')
        self.po, self.bills, self.lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ])

    def _draft_receipt(self):
        grn = self.receive(self.po, [(self.lines[0], '10')], approve=False)
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(
            status=GoodsReceiptNoteStatus.INSPECTED, inspected_by=self.employee,
        )
        grn.refresh_from_db()
        return grn

    def _assert_nothing_moved(self, grn):
        grn.refresh_from_db()
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.INSPECTED)
        self.assertIsNone(grn.journal_entry_id)
        self.assertFalse(InventoryStockLedger.objects.filter(grn=grn).exists())
        self.lines[0].refresh_from_db()
        self.assertEqual(self.lines[0].received_quantity, ZERO)

    def test_a_missing_employee_purchase_account_stops_the_approval(self):
        grn = self._draft_receipt()
        ProcurementAccountingConfig.objects.filter(pk=self.proc_config.pk).update(
            employee_purchase_account=None,
        )
        with self.assertRaises(ValidationError) as ctx:
            GRNApprovalService()._execute_approval_cascade(grn, self.approver)
        self.assertIn('employee purchase account', str(ctx.exception))
        self._assert_nothing_moved(grn)

    def test_a_purchase_with_no_buyer_stops_the_approval(self):
        grn = self._draft_receipt()
        PurchaseOrder.objects.filter(pk=self.po.pk).update(settlement_employee=None)
        with self.assertRaises(ValidationError) as ctx:
            GRNApprovalService()._execute_approval_cascade(grn, self.approver)
        self.assertIn('names none', str(ctx.exception))
        self._assert_nothing_moved(grn)

    def test_a_received_line_with_no_shop_bill_stops_the_approval(self):
        grn = self._draft_receipt()
        PurchaseOrderLineItems.objects.filter(pk=self.lines[0].pk).update(challan=None)
        with self.assertRaises(ValidationError) as ctx:
            GRNApprovalService()._execute_approval_cascade(grn, self.approver)
        self.assertIn('do not belong to any shop bill', str(ctx.exception))
        self._assert_nothing_moved(grn)

    def test_an_account_policy_that_forbids_employees_rejects_the_voucher(self):
        grn = self._draft_receipt()
        # The account is tagged EMPLOYEE by this feature, so a policy that allows
        # only suppliers must refuse the voucher rather than post it untagged.
        AccountSubLedgerPolicy.objects.filter(pk=self.policy.pk).update(
            allow_employee=False, allow_supplier=True,
        )
        with self.assertRaises(ValidationError):
            GRNApprovalService()._execute_approval_cascade(grn, self.approver)
        grn.refresh_from_db()
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.INSPECTED)

    def test_an_unknown_employee_party_stops_the_approval(self):
        grn = self._draft_receipt()
        with patch(
            'accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers'
            '.ResolversAndValidators.resolve_employee_subsidiary',
            return_value=None,
        ):
            from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
            SubsidiaryEntity.objects.filter(
                company=self.company, entity_type=SubsidiaryEntityType.EMPLOYEE,
                object_id=self.employee.employee_id,
            ).delete()
            with self.assertRaises(ValidationError) as ctx:
                GRNApprovalService()._execute_approval_cascade(grn, self.approver)
        self.assertIn('subsidiary ledger entity', str(ctx.exception))
        self._assert_nothing_moved(grn)


# ─────────────────────────────────────────────────────────────────────────────
# 9. Reversal, and QC rejections going back to the shop
# ─────────────────────────────────────────────────────────────────────────────

class ReversalAndRejectionTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop_a = self.make_shop('Rahim Hardware')
        self.shop_b = self.make_shop('Karim Electric')
        self.po, self.bills, self.lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '0')]),
            (self.shop_b, '7781', [(self.item2, '5', '40', '0')]),
        ])

    def _return_goods(self, grn, grn_lines, reason=None):
        """Reject some of what arrived and post the resulting debit note(s)."""
        from inventory_management.quality_control.models import (
            QCInspection, QCInspectionLine, QCLineDisposition,
        )
        from procurement.purchase_debit_note.models import DebitNoteReasonType
        from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService

        reason = reason or DebitNoteReasonType.RETURN
        disposition = {
            DebitNoteReasonType.RETURN: QCLineDisposition.REJECT_RETURN,
            DebitNoteReasonType.SCRAP: QCLineDisposition.REJECT_SCRAP,
            DebitNoteReasonType.PRICE_ADJUSTMENT: QCLineDisposition.CONDITIONAL,
        }[reason]

        qc = QCInspection.objects.create(company=self.company, grn=grn, created_by=self.employee)
        qc_lines = []
        for number, (grn_line, qty) in enumerate(grn_lines, start=1):
            qc_lines.append(QCInspectionLine.objects.create(
                qc=qc, line_no=number, grn_line=grn_line, item=grn_line.po_line_item.item,
                received_quantity=grn_line.received_quantity,
                rejected_quantity=ZERO if reason == DebitNoteReasonType.PRICE_ADJUSTMENT else D(qty),
                price_adjustment=D(qty) if reason == DebitNoteReasonType.PRICE_ADJUSTMENT else ZERO,
                disposition=disposition, defect_reason='Damaged', created_by=self.employee,
            ))

        service = DebitNoteService()
        service.create_for_qc_lines(qc, qc_lines, reason, self.employee)
        from procurement.purchase_debit_note.models import ProcurementDebitNote
        notes = list(ProcurementDebitNote.objects.filter(grn=grn, reason_type=reason))
        for note in notes:
            service._execute_posting_cascade(note, self.employee)
            note.refresh_from_db()
        return notes

    def test_reversing_before_the_voucher_posts_undoes_everything(self):
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])
        entry = grn.journal_entry
        self.assertEqual(entry.status, 'SUBMITTED')

        GRNApprovalService().reverse(grn, self.approver, 'Wrong store')
        grn.refresh_from_db()
        entry.refresh_from_db()
        self.assertTrue(grn.is_reversed)
        # A voucher still in the queue is withdrawn, never posted for a receipt
        # that no longer stands.
        self.assertNotEqual(entry.status, 'POSTED')
        self.lines[0].refresh_from_db()
        self.assertEqual(self.lines[0].received_quantity, ZERO)
        self.assertEqual(self.employee_balance(), ZERO)

    def test_reversing_after_the_voucher_posts_leaves_the_buyer_owed_nothing(self):
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])
        self.post_voucher(grn.journal_entry)
        self.assertEqual(self.employee_balance(), D('-1200.000'))

        GRNApprovalService().reverse(grn, self.approver, 'Returned whole delivery')
        grn.refresh_from_db()
        self.assertTrue(grn.is_reversed)
        self.lines[0].refresh_from_db()
        self.assertEqual(self.lines[0].received_quantity, ZERO)

        # A POSTED voucher is undone by a reversing voucher, which goes through the
        # approval queue like any other — so the buyer's balance clears when that
        # voucher is posted, not at the moment of reversal.
        from accounting.models import JournalEntry
        reversal = JournalEntry.objects.filter(
            company=self.company, narration__icontains='revers',
        ).exclude(pk=grn.journal_entry_id).order_by('-id').first()
        self.assertIsNotNone(reversal, 'a reversing voucher must exist')
        self.assertEqual(self.employee_balance(), D('-1200.000'))
        self.post_voucher(reversal)
        self.assertEqual(self.employee_balance(), ZERO)

    def test_a_qc_return_produces_one_debit_note_per_shop_and_debits_the_buyer(self):
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])
        self.post_voucher(grn.journal_entry)
        self.assertEqual(self.employee_balance(), D('-1200.000'))

        grn_lines = {line.po_line_item_id: line for line in grn.line_items.all()}
        notes = self._return_goods(grn, [
            (grn_lines[self.lines[0].pk], '2'),   # 2 × 100 back to Rahim Hardware
            (grn_lines[self.lines[1].pk], '1'),   # 1 ×  40 back to Karim Electric
        ])

        self.assertEqual(len(notes), 2, 'each shop takes its own goods back')
        self.assertEqual(
            {note.supplier.supplier_name for note in notes},
            {'Rahim Hardware', 'Karim Electric'},
        )
        # No payable exists to claw back from, so nothing is attached to one.
        for note in notes:
            self.assertIsNone(note.purchase_payable_id)
            self.assertEqual(note.ap_account_id, self.employee_purchase.pk)
            self.assert_balanced(note.journal_entry)
            self.post_voucher(note.journal_entry)

        # The buyer recovers 240 from the shops, so the company owes 240 less.
        self.assertEqual(self.employee_balance(), D('-960.000'))

    def test_a_qc_return_reverses_the_vat_claimed_on_what_went_back(self):
        po, _bills, lines = self.make_employee_po([
            (self.shop_a, '900', [(self.item1, '10', '100', '15')]),
        ])
        grn = self.receive(po, [(lines[0], '10')])
        self.post_voucher(grn.journal_entry)
        self.assertEqual(self.employee_balance(), D('-1150.000'))

        notes = self._return_goods(grn, [(grn.line_items.get(), '2')])
        note = notes[0]
        sides = self.sides(note.journal_entry)
        # 2 × 100 of goods, plus the 30 of VAT claimed on them.
        self.assertEqual(sides[self.input_vat.pk][1], D('30.000'))
        self.assertEqual(sides[self.employee_purchase.pk][0], D('230.000'))
        self.assert_balanced(note.journal_entry)

    def test_a_price_adjustment_is_recovered_from_the_shop_as_well(self):
        from inventory_management.quality_control.models import (
            QCInspection, QCInspectionLine, QCLineDisposition,
        )
        from inventory_management.quality_control.utils.qc_stock_service import (
            QCStockDispositionService,
        )
        from procurement.purchase_debit_note.models import DebitNoteReasonType
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])
        self.post_voucher(grn.journal_entry)

        grn_lines = {line.po_line_item_id: line for line in grn.line_items.all()}
        # A price adjustment reduces the value of stock that was ACCEPTED, so the
        # goods have to leave quarantine first.
        accept_qc = QCInspection.objects.create(
            company=self.company, grn=grn, created_by=self.employee,
        )
        accept_line = QCInspectionLine.objects.create(
            qc=accept_qc, line_no=1, grn_line=grn_lines[self.lines[0].pk],
            item=self.item1, received_quantity=D('10'), accepted_quantity=D('10'),
            disposition=QCLineDisposition.ACCEPT, created_by=self.employee,
        )
        QCStockDispositionService().release_to_available(accept_line, D('10'), self.employee)

        notes = self._return_goods(
            grn, [(grn_lines[self.lines[0].pk], '150')],
            reason=DebitNoteReasonType.PRICE_ADJUSTMENT,
        )
        note = notes[0]
        self.assertEqual(note.supplier_id, self.shop_a.pk)
        sides = self.sides(note.journal_entry)
        self.assertEqual(sides[self.employee_purchase.pk][0], D('150.000'))
        self.assert_balanced(note.journal_entry)

    def test_scrapped_goods_are_the_companys_loss_not_the_buyers_credit(self):
        from procurement.purchase_debit_note.models import DebitNoteReasonType
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])
        self.post_voucher(grn.journal_entry)
        before = self.employee_balance()

        notes = self._return_goods(
            grn, [(grn.line_items.get(po_line_item=self.lines[0]), '2')],
            reason=DebitNoteReasonType.SCRAP,
        )
        note = notes[0]
        sides = self.sides(note.journal_entry)
        # Scrap behaves exactly as before: a loss, with nothing recovered from
        # anyone — so the buyer's balance does not move.
        self.assertEqual(sides[self.loss.pk][0], D('200.000'))
        self.assertNotIn(self.employee_purchase.pk, sides)
        self.post_voucher(note.journal_entry)
        self.assertEqual(self.employee_balance(), before)


# ─────────────────────────────────────────────────────────────────────────────
# 10. The vendor-side documents refuse an employee purchase
# ─────────────────────────────────────────────────────────────────────────────

class VendorSideGuardTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop = self.make_shop('Rahim Hardware')
        self.po, self.bills, self.lines = self.make_employee_po([
            (self.shop, '114', [(self.item1, '10', '100', '0')]),
        ])

    def test_a_vendor_bill_cannot_be_raised_against_it(self):
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        grn = self.receive(self.po, [(self.lines[0], '10')])
        with self.assertRaises(ValidationError) as ctx:
            VendorBillService().create_bill({
                'purchase_order': str(self.po.pk),
                'supplier_invoice_no': 'INV-1',
                'supplier_invoice_date': TODAY.isoformat(),
                'line_items': [{
                    'grn_line': str(grn.line_items.get().pk),
                    'billed_quantity': '10', 'invoice_unit_price': '100',
                }],
            }, self.employee)
        message = str(ctx.exception)
        self.assertIn('paid in cash', message)
        self.assertIn('EMPLOYEE payment', message)

    def test_its_receipts_never_reach_the_billable_list(self):
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        self.receive(self.po, [(self.lines[0], '10')])
        # No payable record is created, which is what makes a receipt billable.
        billable = VendorBillService.list_billable_grn_lines(
            purchase_order_id=str(self.po.pk),
        )
        self.assertEqual(billable, [])

    def test_a_supplier_advance_cannot_be_tied_to_it(self):
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        payment = PaymentService().create_payment({
            'payment_type': PaymentType.VENDOR,
            'supplier': str(self.listed_supplier.pk),
            'bank_account': str(self.bank_account.pk),
            'payment_method': PaymentMethod.EFT,
            'amount': '500',
            'payment_date': TODAY.isoformat(),
            'advance_amount': '500',
        }, self.employee)
        payment.advance_purchase_order = self.po
        with self.assertRaises(ValidationError) as ctx:
            VendorAdvanceService().validate_payment_advance(payment)
        self.assertIn('no supplier to advance money to', str(ctx.exception))


# ─────────────────────────────────────────────────────────────────────────────
# 11. Bulk receive: a mixed, multi-supplier file
# ─────────────────────────────────────────────────────────────────────────────

class BulkReceiveTests(EmployeePurchaseBase):
    """The `grn-po` spec's row rules, exercised directly.

    `validate_row` / `cross_validate` are where a multi-supplier file is judged,
    so they are called the way the engine calls them rather than through an
    upload.
    """

    def setUp(self):
        super().setUp()
        self.shop_a = self.make_shop('Rahim Hardware')
        self.shop_b = self.make_shop('Karim Electric')
        self.employee_po, self.bills, self.emp_lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '0')]),
            (self.shop_b, '7781', [(self.item2, '5', '40', '0')]),
        ])
        self.other_shop = self.make_shop('Third Shop')
        self.supplier_po = self._supplier_po('SUP-PO-1', self.listed_supplier)
        self.supplier_po_2 = self._supplier_po('SUP-PO-2', self.other_shop)

    def _supplier_po(self, po_no, supplier):
        po = PurchaseOrder(
            company=self.company, po_no=po_no, supplier=supplier,
            purchase_currency=self.currency, exchange_currency=self.currency,
            exchange_rate=D('1.000'), purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY + timedelta(days=1), delivery_address='Site',
            po_creation_mode='direct', status=PurchaseOrderStatusChoices.APPROVED,
        )
        po.save()
        PurchaseOrderLineItems.objects.create(
            purchase_order=po, line_no=1, item=self.item3, order_unit=self.uom,
            ordered_quantity=D('6'), unit_price=D('50'), created_by=self.employee,
        )
        recalculate_po_totals(po)
        return po

    # ── spec plumbing ───────────────────────────────────────────────────────

    def _ctx(self):
        from types import SimpleNamespace
        return SimpleNamespace(
            company_id=str(self.company.pk), employee=self.employee,
            request_stub=None, cache={},
        )

    class _Errors:
        def __init__(self):
            self.items = []

        def add(self, message, field=None):
            self.items.append((field, message))

        def __bool__(self):
            return bool(self.items)

        def text(self):
            return ' | '.join(m for _f, m in self.items)

        def fields(self):
            return {f for f, _m in self.items}

    def _row(self, po, line_no, qty, **extra):
        row = {
            'grn_ref': extra.pop('grn_ref', 'GRN-1'),
            'po_no': po.po_no,
            'warehouse_code': self.warehouse.code,
            'challan_no': extra.pop('challan_no', ''),
            'receive_date': TODAY.isoformat(),
            'po_line_no': line_no,
            'received_quantity': qty,
        }
        row.update(extra)
        return row

    def _validate(self, ctx, rows):
        """Run the spec over a whole file, as the engine does."""
        from inventory_management.manage_material_recieve.bulk_upload.specs.grn_po import (
            grn_po_bulk_spec,
        )
        results = []
        for number, row in enumerate(rows, start=1):
            errors = self._Errors()
            normalized = grn_po_bulk_spec.validate_row(ctx, dict(row), errors)
            results.append((number, normalized, errors))
        grn_po_bulk_spec.cross_validate(ctx, results)
        return results

    # ── the rules ───────────────────────────────────────────────────────────

    def test_an_employee_purchase_needs_no_challan_and_spans_its_shops(self):
        ctx = self._ctx()
        results = self._validate(ctx, [
            self._row(self.employee_po, 1, '10'),
            self._row(self.employee_po, 2, '5'),
        ])
        for _number, normalized, errors in results:
            self.assertFalse(errors, errors.text())
            # Blanked, so the header-agreement check accepts one receipt covering
            # two different challans.
            self.assertEqual(normalized['challan_no'], '')

    def test_a_supplier_purchase_still_demands_its_challan(self):
        results = self._validate(self._ctx(), [self._row(self.supplier_po, 1, '6')])
        _number, _normalized, errors = results[0]
        self.assertIn('challan_no', errors.fields())
        self.assertIn('Challan No is required', errors.text())

    def test_the_same_challan_under_two_suppliers_is_accepted(self):
        results = self._validate(self._ctx(), [
            self._row(self.supplier_po, 1, '6', grn_ref='G1', challan_no='001'),
            self._row(self.supplier_po_2, 1, '6', grn_ref='G2', challan_no='001'),
        ])
        for _number, _normalized, errors in results:
            self.assertFalse(errors, errors.text())

    def test_the_same_supplier_and_challan_twice_is_refused(self):
        results = self._validate(self._ctx(), [
            self._row(self.supplier_po, 1, '3', grn_ref='G1', challan_no='002'),
            self._row(self.supplier_po, 1, '3', grn_ref='G2', challan_no='002'),
        ])
        for _number, _normalized, errors in results:
            self.assertIn('challan_no', errors.fields())
            self.assertIn('more than one receipt', errors.text())

    def test_a_challan_this_supplier_already_delivered_is_refused(self):
        GRNCreationService(employee=self.employee).create_po_grn(
            po=self.supplier_po, warehouse_id=str(self.warehouse.pk), challan_no='003',
            receive_date=TODAY.isoformat(),
            lines=[{'po_line_item_id': str(self.supplier_po.line_items.get().pk),
                    'received_quantity': '1'}],
            strict=True,
        )
        results = self._validate(self._ctx(), [
            self._row(self.supplier_po, 1, '2', challan_no='003'),
        ])
        _number, _normalized, errors = results[0]
        self.assertIn('already delivered a goods receipt', errors.text())

    def test_a_typed_challan_that_is_not_this_lines_own_is_refused(self):
        results = self._validate(self._ctx(), [
            self._row(self.employee_po, 1, '10', challan_no='7781'),
        ])
        _number, _normalized, errors = results[0]
        self.assertIn('challan_no', errors.fields())
        self.assertIn("is not this line's challan", errors.text())

    def test_a_typed_challan_matching_this_lines_own_is_accepted_and_blanked(self):
        results = self._validate(self._ctx(), [
            self._row(self.employee_po, 1, '10', challan_no='114'),
        ])
        _number, normalized, errors = results[0]
        self.assertFalse(errors, errors.text())
        self.assertEqual(normalized['challan_no'], '')

    def test_a_wrong_supplier_check_catches_a_row_under_the_wrong_po(self):
        results = self._validate(self._ctx(), [
            self._row(self.employee_po, 1, '10', supplier_check='Karim Electric'),
        ])
        _number, _normalized, errors = results[0]
        self.assertIn('supplier_check', errors.fields())
        self.assertIn('does not match this purchase line', errors.text())

    def test_a_correct_supplier_check_passes_for_the_shop_and_the_supplier(self):
        results = self._validate(self._ctx(), [
            self._row(self.employee_po, 1, '10', supplier_check='rahim hardware'),
            self._row(self.supplier_po, 1, '6', grn_ref='G2', challan_no='004',
                      supplier_check='Listed Traders'),
        ])
        for _number, _normalized, errors in results:
            self.assertFalse(errors, errors.text())

    def test_a_mixed_file_commits_each_receipt_on_its_own_terms(self):
        from inventory_management.manage_material_recieve.bulk_upload.specs.grn_po import (
            grn_po_bulk_spec,
        )
        ctx = self._ctx()
        rows = [
            self._row(self.employee_po, 1, '10', grn_ref='EMP'),
            self._row(self.employee_po, 2, '5', grn_ref='EMP'),
            self._row(self.supplier_po, 1, '6', grn_ref='SUP1', challan_no='001'),
            self._row(self.supplier_po_2, 1, '6', grn_ref='SUP2', challan_no='001'),
        ]
        results = self._validate(ctx, rows)
        for _number, _normalized, errors in results:
            self.assertFalse(errors, errors.text())

        by_document = {}
        for _number, normalized, _errors in results:
            by_document.setdefault(normalized['grn_ref'], []).append(normalized)

        created = {}
        for document_key, document_rows in by_document.items():
            grn, _label = grn_po_bulk_spec.commit_document(ctx, document_key, document_rows)
            created[document_key] = grn

        # One receipt spanning two shops, with no header challan …
        self.assertIsNone(created['EMP'].challan_no)
        self.assertEqual(created['EMP'].line_items.count(), 2)
        # … and two supplier receipts that legitimately share the number "001".
        self.assertEqual(created['SUP1'].challan_no, '001')
        self.assertEqual(created['SUP2'].challan_no, '001')

    def test_the_challan_quantity_column_reaches_the_receipt_line(self):
        from inventory_management.manage_material_recieve.bulk_upload.specs.grn_po import (
            grn_po_bulk_spec,
        )
        ctx = self._ctx()
        results = self._validate(ctx, [
            self._row(self.employee_po, 1, '10', challan_quantity='12'),
        ])
        _number, normalized, errors = results[0]
        self.assertFalse(errors, errors.text())
        grn, _label = grn_po_bulk_spec.commit_document(ctx, 'GRN-1', [normalized])
        self.assertEqual(grn.line_items.get().challan_quantity, D('12.000'))

    def test_the_po_reference_sheet_names_the_shops_and_the_buyer(self):
        from inventory_management.manage_material_recieve.bulk_upload.specs import _grn_common
        rows = {row['code']: row['name'] for row in _grn_common.load_purchase_orders(self._ctx())}
        self.assertIn('EMPLOYEE', rows[self.employee_po.po_no])
        self.assertIn('2 local shops', rows[self.employee_po.po_no])
        self.assertIn('Rahim Buyer', rows[self.employee_po.po_no])
        self.assertIn('Listed Traders', rows[self.supplier_po.po_no])
        self.assertIn('SUPPLIER', rows[self.supplier_po.po_no])

    def test_the_po_line_reference_sheet_shows_each_lines_shop_and_challan(self):
        from inventory_management.manage_material_recieve.bulk_upload.specs import _grn_common
        rows = [
            row for row in _grn_common.load_po_lines(self._ctx())
            if row['po_no'] == self.employee_po.po_no
        ]
        self.assertEqual({row['shop'] for row in rows}, {'Rahim Hardware', 'Karim Electric'})
        self.assertEqual({row['challan_no'] for row in rows}, {'114', '7781'})
        self.assertIn('[Rahim Hardware · 114]', ' '.join(row['name'] for row in rows))


# ─────────────────────────────────────────────────────────────────────────────
# 12. Reports and lists survive a NULL supplier
# ─────────────────────────────────────────────────────────────────────────────

class ReportingTests(EmployeePurchaseBase):

    def setUp(self):
        super().setUp()
        self.shop_a = self.make_shop('Rahim Hardware')
        self.shop_b = self.make_shop('Karim Electric')
        self.po, self.bills, self.lines = self.make_employee_po([
            (self.shop_a, '114', [(self.item1, '10', '100', '0')]),
            (self.shop_b, '7781', [(self.item2, '5', '40', '0')]),
        ])

    def test_spend_is_attributed_to_the_shop_that_sold_the_item(self):
        from django.db.models import Sum
        from procurement.reports.base.domain import line_vendor_expression
        rows = (
            PurchaseOrderLineItems.objects.filter(purchase_order=self.po)
            .annotate(vendor_label=line_vendor_expression())
            .values('vendor_label')
            .annotate(value=Sum('line_total'))
            .order_by('vendor_label')
        )
        self.assertEqual(
            {row['vendor_label']: row['value'] for row in rows},
            {'Karim Electric': D('200.000'), 'Rahim Hardware': D('1000.000')},
        )

    def test_a_po_level_label_names_the_shops_instead_of_crashing(self):
        from procurement.reports.base.domain import vendor_name
        self.assertEqual(vendor_name(self.po), 'Rahim Hardware + Karim Electric')

        third = self.make_shop('Third Shop')
        PurchaseOrderChallan.objects.create(
            purchase_order=self.po, supplier=third, challan_no='999',
            created_by=self.employee,
        )
        self.po.refresh_from_db()
        self.assertEqual(vendor_name(self.po), '3 local shops')

    def test_a_receipt_report_label_names_the_shops_too(self):
        from inventory_management.reports.base.domain import vendor_name as inventory_vendor_name
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])
        self.assertEqual(
            inventory_vendor_name(grn), 'Rahim Hardware + Karim Electric',
        )

    def test_price_history_credits_the_shop_not_a_missing_supplier(self):
        from procurement.purchase_order.utils import po_analytics_utils
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ), patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location',
            return_value=([], []),
        ):
            analytics = po_analytics_utils.PurchaseOrderAnalyticsUtils(self.drf_request())
        history = analytics.item_price_history(str(self.item1.pk))
        self.assertEqual(
            {point['supplier_name'] for point in history['points']}, {'Rahim Hardware'},
        )

    def test_the_purchase_list_shows_a_shop_count_in_place_of_a_supplier(self):
        from procurement.purchase_order.serializers.purchase_order_serializers import (
            POListSerializer,
        )
        data = POListSerializer(self.po).data
        self.assertIsNone(data['supplier'])
        self.assertEqual(data['supplier_name'], 'Rahim Hardware + Karim Electric')
        self.assertEqual(data['settlement_mode'], 'EMPLOYEE')
        self.assertEqual(data['settlement_employee_name'], 'Rahim Buyer')

    def test_the_purchase_detail_lists_the_shop_bills_and_their_lines(self):
        from procurement.purchase_order.serializers.purchase_order_serializers import (
            PODetailSerializer,
        )
        data = PODetailSerializer(self.po, context={'request': self.drf_request()}).data
        self.assertEqual(len(data['shop_bills']), 2)
        self.assertEqual(
            {bill['shop_name'] for bill in data['shop_bills']},
            {'Rahim Hardware', 'Karim Electric'},
        )
        self.assertTrue(all(bill['is_local_shop'] for bill in data['shop_bills']))
        self.assertEqual(
            {line['shop_name'] for line in data['line_items']},
            {'Rahim Hardware', 'Karim Electric'},
        )

    def test_can_submit_follows_the_shop_bills_not_a_supplier(self):
        from procurement.purchase_order.serializers.purchase_order_serializers import (
            PODetailSerializer,
        )
        request = self.drf_request()
        PurchaseOrder.objects.filter(pk=self.po.pk).update(
            status=PurchaseOrderStatusChoices.DRAFT,
        )
        self.po.refresh_from_db()
        self.assertTrue(PODetailSerializer(self.po, context={'request': request}).data['can_submit'])

        self.po.line_items.update(challan=None)
        self.assertFalse(PODetailSerializer(self.po, context={'request': request}).data['can_submit'])

    def test_the_history_endpoint_does_not_dereference_a_missing_supplier(self):
        # Created through the util so the purchase has an audit trail to render.
        response = self.po_utils().create_po({
            'company_id': str(self.company.pk),
            'po_creation_type': 'direct',
            'settlement_mode': 'EMPLOYEE',
            'purchase_currency_id': str(self.currency.pk),
            'exchange_currency_id': str(self.currency.pk),
            'expected_delivery_date': (TODAY + timedelta(days=1)).isoformat(),
            'delivery_address': 'Site',
            'shop_bills': [
                {'ref': 'A', 'supplier_id': str(self.shop_a.pk), 'challan_no': '700'},
                {'ref': 'B', 'supplier_id': str(self.shop_b.pk), 'challan_no': '701'},
            ],
            'line_items': [
                {'shop_bill_ref': 'A', 'item_id': str(self.item1.pk),
                 'order_unit_id': str(self.uom.pk), 'ordered_quantity': '2', 'unit_price': '100'},
                {'shop_bill_ref': 'B', 'item_id': str(self.item2.pk),
                 'order_unit_id': str(self.uom.pk), 'ordered_quantity': '1', 'unit_price': '40'},
            ],
        })
        self.assertEqual(response.status_code, 201, response.data)
        po = PurchaseOrder.objects.get(pk=response.data['data']['id'])

        # The endpoint renders the PO's audit trail, so it needs at least one entry
        # to render — the body (and the supplier label in it) is what is under test.
        from django.contrib.contenttypes.models import ContentType
        from audit.models import CRUDLog
        CRUDLog.objects.create(
            user_type='SYSTEM', user_display_name='Tester',
            user_content_type=ContentType.objects.get_for_model(EmployeeModelSnapshot),
            user_id=self.employee.employee_id,
            content_type=ContentType.objects.get_for_model(PurchaseOrder),
            object_id=str(po.pk), object_display_name=po.po_no, action='CREATE',
        )
        history = self.po_utils().get_po_history(str(po.pk))
        self.assertEqual(history['supplier'], 'Rahim Hardware + Karim Electric')
        self.assertEqual(history['settlement_mode'], 'EMPLOYEE')
        self.assertEqual(len(history['shop_bills']), 2)

    def test_the_receipt_list_and_detail_name_the_shops(self):
        from inventory_management.manage_material_recieve.serializers.grn_serializers import (
            GRNDetailSerializer, GRNListSerializer,
        )
        request = self.drf_request()
        grn = self.receive(self.po, [(self.lines[0], '10'), (self.lines[1], '5')])

        listed = GRNListSerializer(grn).data
        self.assertEqual(listed['supplier_name'], 'Rahim Hardware + Karim Electric')
        self.assertEqual(listed['settlement_mode'], 'EMPLOYEE')

        detail = GRNDetailSerializer(grn, context={'request': request}).data
        self.assertEqual(len(detail['challans']), 2)
        self.assertEqual(
            {row['document_no'] for row in detail['challans']}, {'114', '7781'},
        )
        self.assertEqual(detail['settlement_employee_name'], 'Rahim Buyer')


class TestEmployeePurchaseAccountIsConfigurable(EmployeePurchaseBase):
    """
    Finance must be able to turn this feature on from the UI, and must not be able to half-turn
    it on. The control account is only usable if it carries an active EMPLOYEE sub-ledger
    policy, so the config screen refuses an account that does not — rather than saving happily
    and failing days later when someone approves a receipt.
    """

    def _serializers(self):
        from procurement.purchase_payable.serializers.procurement_accounting_config_serializer import (
            ProcurementAccountingConfigCreateSerializer,
            ProcurementAccountingConfigDetailSerializer,
            ProcurementAccountingConfigUpdateSerializer,
        )
        return (
            ProcurementAccountingConfigCreateSerializer,
            ProcurementAccountingConfigUpdateSerializer,
            ProcurementAccountingConfigDetailSerializer,
        )

    def test_an_account_carrying_the_employee_policy_is_accepted(self):
        _, Update, _ = self._serializers()
        serializer = Update(
            self.proc_config,
            data={'employee_purchase_account': self.employee_purchase.pk},
            partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_an_account_without_an_employee_policy_is_refused(self):
        _, Update, _ = self._serializers()
        bare = Account.objects.create(
            company=self.company, code='1181', name='Unpolicied Asset',
            account_type='ASSET', normal_balance='DEBIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': bare.pk}, partial=True,
        )
        self.assertFalse(serializer.is_valid())
        message = str(serializer.errors['employee_purchase_account'][0])
        self.assertIn('EMPLOYEE sub-ledger policy', message)
        # The message has to name the account and where to go, or Finance cannot act on it.
        self.assertIn('1181', message)
        self.assertIn('Sub-ledger Policies', message)

    def test_a_policy_that_does_not_allow_employees_does_not_count(self):
        _, Update, _ = self._serializers()
        supplier_only = Account.objects.create(
            company=self.company, code='1182', name='Supplier Tagged Asset',
            account_type='ASSET', normal_balance='DEBIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        AccountSubLedgerPolicy.objects.create(
            company=self.company, account=supplier_only,
            strictness=SubLedgerStrictness.REQUIRED, allow_supplier=True,
        )
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': supplier_only.pk}, partial=True,
        )
        self.assertFalse(serializer.is_valid())

    def test_a_deactivated_policy_does_not_count(self):
        _, Update, _ = self._serializers()
        self.policy.is_active = False
        self.policy.save(update_fields=['is_active'])
        self.addCleanup(
            lambda: AccountSubLedgerPolicy.objects.filter(pk=self.policy.pk).update(is_active=True)
        )
        serializer = Update(
            self.proc_config,
            data={'employee_purchase_account': self.employee_purchase.pk},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())

    def test_a_non_asset_account_is_refused(self):
        _, Update, _ = self._serializers()
        AccountSubLedgerPolicy.objects.create(
            company=self.company, account=self.ap,
            strictness=SubLedgerStrictness.REQUIRED, allow_employee=True,
        )
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': self.ap.pk}, partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn(
            'ASSET', str(serializer.errors['employee_purchase_account'][0]),
        )

    def test_clearing_the_account_is_always_allowed(self):
        """Turning the feature back off must never be blocked."""
        _, Update, _ = self._serializers()
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': None}, partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_create_validates_the_account_too(self):
        Create, _, _ = self._serializers()
        other_company = CompanyModelSnapShot.objects.create(
            company_name='Second Co', reference_id='EDP03',
        )
        bare = Account.objects.create(
            company=self.company, code='1183', name='Another Unpolicied Asset',
            account_type='ASSET', normal_balance='DEBIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        serializer = Create(data={
            'company': other_company.pk,
            'default_ap_account': self.grir.pk,
            'employee_purchase_account': bare.pk,
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn('employee_purchase_account', serializer.errors)

    def test_a_policy_belonging_to_another_company_does_not_count(self):
        """A policy is per company, so another company's policy must not satisfy this one."""
        _, Update, _ = self._serializers()
        other_company = CompanyModelSnapShot.objects.create(
            company_name='Third Co', reference_id='EDP04',
        )
        shared_code = Account.objects.create(
            company=self.company, code='1184', name='Cross Company Asset',
            account_type='ASSET', normal_balance='DEBIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        AccountSubLedgerPolicy.objects.create(
            company=other_company, account=shared_code,
            strictness=SubLedgerStrictness.REQUIRED, allow_employee=True,
        )
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': shared_code.pk}, partial=True,
        )
        self.assertFalse(serializer.is_valid())

    def test_the_detail_payload_reports_readiness_for_the_ui(self):
        _, _, Detail = self._serializers()
        data = Detail(self.proc_config).data
        self.assertIs(data['employee_purchase_account_subledger_ready'], True)
        self.assertEqual(data['employee_purchase_account_subledger_strictness'], 'REQUIRED')

    def test_readiness_is_null_when_no_account_is_configured(self):
        """"Not configured" and "misconfigured" must look different in the UI."""
        _, _, Detail = self._serializers()
        ProcurementAccountingConfig.objects.filter(pk=self.proc_config.pk).update(
            employee_purchase_account=None,
        )
        self.proc_config.refresh_from_db()
        data = Detail(self.proc_config).data
        self.assertIsNone(data['employee_purchase_account_subledger_ready'])
        self.assertIsNone(data['employee_purchase_account_subledger_strictness'])

    def test_readiness_is_false_for_a_config_saved_before_this_validation_existed(self):
        _, _, Detail = self._serializers()
        bare = Account.objects.create(
            company=self.company, code='1185', name='Legacy Unpolicied Asset',
            account_type='ASSET', normal_balance='DEBIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        ProcurementAccountingConfig.objects.filter(pk=self.proc_config.pk).update(
            employee_purchase_account=bare,
        )
        self.proc_config.refresh_from_db()
        data = Detail(self.proc_config).data
        self.assertIs(data['employee_purchase_account_subledger_ready'], False)
        self.assertIsNone(data['employee_purchase_account_subledger_strictness'])

    def test_a_header_account_is_refused(self):
        """A header groups children and is never posted to, so it can never be the control account."""
        _, Update, _ = self._serializers()
        header = Account.objects.create(
            company=self.company, code='1186', name='Employee Advances (group)',
            account_type='ASSET', normal_balance='DEBIT', is_header=True,
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        AccountSubLedgerPolicy.objects.create(
            company=self.company, account=header,
            strictness=SubLedgerStrictness.REQUIRED, allow_employee=True,
        )
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': header.pk}, partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('header account', str(serializer.errors['employee_purchase_account'][0]))

    def test_an_inactive_account_is_refused(self):
        _, Update, _ = self._serializers()
        dormant = Account.objects.create(
            company=self.company, code='1187', name='Retired Employee Control',
            account_type='ASSET', normal_balance='DEBIT', is_active=False,
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        AccountSubLedgerPolicy.objects.create(
            company=self.company, account=dormant,
            strictness=SubLedgerStrictness.REQUIRED, allow_employee=True,
        )
        serializer = Update(
            self.proc_config, data={'employee_purchase_account': dormant.pk}, partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('inactive', str(serializer.errors['employee_purchase_account'][0]))
