"""Phase 0 foundation: numbering, voucher builder, approval registry, account resolution, configs."""
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import Account, JournalEntry
from accounting.tax_management.models import SALES_TAX_TYPES, TaxCode, TaxType
from inventory_management.reports.stock_summary.movement_groups import ISSUES, RECEIPTS, group_of
from inventory_management.stock_management.models import StockMovementType as MT
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.document_number import company_prefix, next_document_no

from tests.sales_management.base import D, TODAY, APIMixin, SalesTestBase, build_world, voucher_lines


class DocumentNumberTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(reference_id='DN1', company_name='Num Co', company_short_name='num')
        cls.other = CompanyModelSnapShot.objects.create(reference_id='DN2', company_name='Acme Trading House')

    def test_numbers_increase_per_code_date_and_company(self):
        day = date(2026, 10, 27)
        self.assertEqual(next_document_no(self.company, 'SO', day), 'NUM-SO-261027-1')
        self.assertEqual(next_document_no(self.company, 'SO', day), 'NUM-SO-261027-2')
        self.assertEqual(next_document_no(self.company, 'INV', day), 'NUM-INV-261027-1')
        self.assertEqual(next_document_no(self.company, 'SO', day + timedelta(days=1)), 'NUM-SO-261028-1')
        self.assertEqual(next_document_no(self.other, 'SO', day), 'ACMETR-SO-261027-1')

    def test_retries_when_another_transaction_creates_the_sequence_first(self):
        from types import SimpleNamespace
        from django.db import IntegrityError
        from system_manager.models import DocumentSequence
        calls = []

        def racing(**kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise IntegrityError('duplicate key')
            return DocumentSequence.objects.get_or_create(**kwargs)

        locked = SimpleNamespace(get_or_create=racing)
        with patch.object(DocumentSequence.objects, 'select_for_update', return_value=locked):
            self.assertEqual(next_document_no(self.company, 'RT', date(2026, 1, 2)), 'NUM-RT-260102-1')
        self.assertEqual(len(calls), 2)
        always = SimpleNamespace(get_or_create=lambda **kwargs: (_ for _ in ()).throw(IntegrityError('x')))
        with patch.object(DocumentSequence.objects, 'select_for_update', return_value=always):
            with self.assertRaises(IntegrityError):
                next_document_no(self.company, 'RT', date(2026, 1, 2))

    def test_defaults_to_today_and_falls_back_without_a_name(self):
        self.assertTrue(next_document_no(self.company, 'Q').startswith(f"NUM-Q-{TODAY.strftime('%y%m%d')}-"))
        self.assertEqual(company_prefix(object()), 'DOC')


class SystemVoucherBuilderTests(SalesTestBase):

    def build(self, lines, **kwargs):
        from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
        params = dict(company=self.w.company, journal=self.w.sales_journal, date=TODAY, source='SALES_INVOICE',
                      document=self.w.cement, lines=lines, cost_center=self.w.cost_center,
                      narration='Test', reference='REF-1')
        params.update(kwargs)
        return build_system_voucher(**params)

    def test_merges_lines_drops_zeros_and_routes_submitted(self):
        w = self.w
        entry = self.build([
            {'account': w.ar, 'debit': '100', 'description': 'AR'},
            {'account': w.ar, 'debit': '15', 'description': 'AR'},
            {'account': w.revenue, 'credit': '100'},
            {'account': w.output_vat, 'credit': '15', 'cost_center': w.plant_cost_center},
            {'account': w.discount, 'debit': '0', 'credit': '0'},
        ])
        self.assertEqual(entry.status, 'SUBMITTED')
        self.assertEqual(entry.system_source, 'SALES_INVOICE')
        self.assertEqual(entry.external_id, str(w.cement.pk))
        self.assertEqual(entry.external_model_content_type, ContentType.objects.get_for_model(w.cement))
        self.assertEqual(entry.lines.count(), 3)
        self.assertEqual(voucher_lines(entry)[w.ar.code], (D('115.000'), D('0')))
        self.assertEqual(entry.lines.get(account=w.output_vat).cost_center, w.plant_cost_center)
        self.assertEqual(entry.lines.get(account=w.revenue).cost_center, w.cost_center)
        self.assertBalanced(entry)

    def test_negative_amount_flips_side(self):
        w = self.w
        entry = self.build([{'account': w.ar, 'credit': '-50'}, {'account': w.revenue, 'debit': '-50'}])
        self.assertEqual(voucher_lines(entry)[w.ar.code], (D('50.000'), D('0')))
        self.assertEqual(voucher_lines(entry)[w.revenue.code], (D('0'), D('50.000')))

    def test_subledger_party_is_copied_onto_the_line(self):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType
        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
        w = self.w
        party = ResolversAndValidators().resolve_subsidiary_entity(
            company=w.company, entity_type=SubsidiaryEntityType.CUSTOMER, obj=w.cement)
        entry = self.build([{'account': w.ar, 'debit': '10', 'subsidiary_entity': party},
                            {'account': w.revenue, 'credit': '10'}])
        line = entry.lines.get(account=w.ar)
        self.assertEqual(line.subsidiary_entity, party)
        self.assertEqual(line.subsidiary_entity_type, SubsidiaryEntityType.CUSTOMER)

    def test_refuses_what_cannot_post(self):
        w = self.w
        with self.assertRaisesMessage(ValidationError, 'An account is missing for "VAT"'):
            self.build([{'account': None, 'credit': '1', 'description': 'VAT'}, {'account': w.ar, 'debit': '1'}])
        with self.assertRaisesMessage(ValidationError, 'No journal is configured'):
            self.build([{'account': w.ar, 'debit': '1'}], journal=None)
        with self.assertRaisesMessage(ValidationError, 'Nothing to post'):
            self.build([{'account': w.ar, 'debit': '0'}])
        with self.assertRaisesMessage(ValidationError, 'No OPEN fiscal period'):
            self.build([{'account': w.ar, 'debit': '1'}, {'account': w.revenue, 'credit': '1'}],
                       date=date(TODAY.year + 3, 1, 1))
        with self.assertRaises(ValidationError):
            self.build([{'account': w.ar, 'debit': '2'}, {'account': w.revenue, 'credit': '1'}])
        self.assertFalse(JournalEntry.objects.filter(reference='REF-1').exists())

    def test_falls_back_to_any_company_cost_center(self):
        from accounting.journal.util_funcs.system_voucher_builder import base_currency, fallback_cost_center
        w = self.w
        entry = self.build([{'account': w.ar, 'debit': '1'}, {'account': w.revenue, 'credit': '1'}], cost_center=None)
        self.assertEqual(entry.lines.first().cost_center, fallback_cost_center(w.company))
        self.assertEqual(base_currency(w.company), w.currency)
        orphan = CompanyModelSnapShot.objects.create(reference_id='ORPH', company_name='No Config')
        with self.assertRaises(ValidationError):
            base_currency(orphan)


class _FakeHandler:
    calls = []

    @staticmethod
    def post_approval_logic(pk):
        _FakeHandler.calls.append(('approve', pk))

    @staticmethod
    def post_rejection_logic(pk):
        _FakeHandler.calls.append(('reject', pk))

    @staticmethod
    def get_main_status(pk):
        return 'pending_approval'


class ApprovalRegistryTests(SalesTestBase):

    def setUp(self):
        from analytics.approvals.service import MODULE_BY_MODEL
        from system_manager.signatory_layer import handler_registry
        from system_manager.signatory_layer.models import NOTIFICATION_APPROVAL_LINK_DICT
        from inventory_management.models import UnitOfMeasure
        self.model = UnitOfMeasure
        self.addCleanup(handler_registry._HANDLERS.pop, 'unitofmeasure', None)
        self.addCleanup(MODULE_BY_MODEL.pop, 'unitofmeasure', None)
        self.addCleanup(NOTIFICATION_APPROVAL_LINK_DICT.pop, 'Unit of Measure', None)
        handler_registry.register_approval_handler(
            UnitOfMeasure, 'tests.sales_management.test_foundation._FakeHandler', 'uom/{id}', 'Testing')
        _FakeHandler.calls = []

    def test_dispatch_links_and_module_come_from_the_registration(self):
        from analytics.approvals.service import MODULE_BY_MODEL
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils as U
        from system_manager.signatory_layer.handler_registry import registered_models
        from system_manager.signatory_layer.models import NOTIFICATION_APPROVAL_LINK_DICT
        ct = ContentType.objects.get_for_model(self.model)
        U.post_signatory_approval_business_logic(ct, 'X1')
        U.post_signatory_reject_business_logic(ct, 'X2')
        self.assertEqual(_FakeHandler.calls, [('approve', 'X1'), ('reject', 'X2')])
        self.assertEqual(U.get_main_status(ct, 'X3'), 'pending_approval')
        self.assertEqual(MODULE_BY_MODEL['unitofmeasure'], 'Testing')
        self.assertIn('uom/{id}', NOTIFICATION_APPROVAL_LINK_DICT.values())
        self.assertIn(self.model, registered_models())

    def test_a_second_model_cannot_take_the_same_name(self):
        from system_manager.signatory_layer import handler_registry
        fake = type('UnitOfMeasure', (), {'_meta': self.model._meta})
        with self.assertRaises(ValueError):
            handler_registry.register_approval_handler(fake, 'x.Y', 'r', 'M')
        self.assertIsNone(handler_registry.get_approval_handler('nothing'))


class DocumentWorkflowTests(SalesTestBase):

    def test_submit_without_an_engine_explains_the_setup_gap(self):
        from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory
        config = self.w.sales_config
        with self.assertRaisesMessage(ValidationError, 'No approval chain is configured'):
            submit_for_signatory(config, self.w.employee, 'Title', 'Description')
        self.assertIsNone(final_approver(config))
        self.assertEqual(rejection_of(config), (None, ''))


class TaxAndMovementTypeTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(reference_id='TX1', company_name='Tax Co')

    def test_sales_tax_types_set_their_flags(self):
        expected = {TaxType.VAT_OUTPUT: (False, False), TaxType.VDS_RECEIVABLE: (True, True),
                    TaxType.AIT_RECEIVABLE: (True, True), TaxType.VAT_INPUT: (False, True)}
        for tax_type, flags in expected.items():
            code = TaxCode.objects.create(company=self.company, code=tax_type[:10], name=tax_type,
                                          tax_type=tax_type, rate=D('5'))
            self.assertEqual((code.is_withholding, code.is_recoverable), flags, tax_type)
        self.assertEqual(set(SALES_TAX_TYPES), {TaxType.VAT_OUTPUT, TaxType.VDS_RECEIVABLE, TaxType.AIT_RECEIVABLE})

    def test_new_movement_types_roll_up_in_stock_reports(self):
        self.assertEqual(group_of(MT.PRODUCTION_ISSUE), (ISSUES, 1))
        self.assertEqual(group_of(MT.PRODUCTION_RETURN), (ISSUES, -1))
        self.assertEqual(group_of(MT.SALES_ISSUE_REVERSAL), (ISSUES, -1))
        self.assertEqual(group_of(MT.PRODUCTION_RECEIPT), (RECEIPTS, 1))
        self.assertEqual(group_of(MT.BYPRODUCT_RECEIPT), (RECEIPTS, 1))
        self.assertEqual(group_of(MT.SCRAP_RECEIPT), (RECEIPTS, 1))
        self.assertEqual(group_of(MT.PRODUCTION_RECEIPT_REVERSAL), (RECEIPTS, -1))
        self.assertEqual(group_of(MT.SALES_RETURN_REVERSAL), (RECEIPTS, -1))

    def test_new_sources_are_locked_against_hand_edits(self):
        from accounting.journal.util_funcs.system_voucher_workflow import is_locked_system_voucher
        for source in ('SALES_INVOICE', 'SALES_DELIVERY', 'PRODUCTION_RECEIPT', 'OVERHEAD_TRUE_UP'):
            entry = JournalEntry(is_system_generated=True, system_source=source)
            self.assertTrue(is_locked_system_voucher(entry), source)


class SalesAccountsTests(SalesTestBase):

    def accounts(self):
        from sales.sales_setup.utils.sales_accounts import SalesAccounts
        return SalesAccounts(self.w.company)

    def test_resolution_prefers_category_then_config(self):
        w, a = self.w, self.accounts()
        self.assertEqual(a.receivable(), w.ar)
        self.assertEqual(a.advance(), w.advance)
        self.assertEqual(a.revenue(w.cement), w.revenue)
        self.assertEqual(a.revenue(w.pumping), w.service_revenue)
        self.assertEqual(a.returns(w.cement), w.returns)
        self.assertEqual(a.discount(w.cement), None)
        self.assertEqual(a.cogs(w.concrete), w.cogs)
        self.assertEqual(a.inventory(w.concrete), w.fg_inventory)
        self.assertEqual(a.journal(), w.sales_journal)
        self.assertEqual(a.delivery_journal(), w.delivery_journal)
        self.assertEqual(a.cost_center(), w.cost_center)
        self.assertEqual(a.for_field('bad_debt_account', 'bad debt'), w.bad_debt)

    def test_customer_and_group_accounts_win(self):
        from types import SimpleNamespace
        w, a = self.w, self.accounts()
        self.assertEqual(a.receivable(SimpleNamespace(ar_account=w.vds, customer_group=None)), w.vds)
        group = SimpleNamespace(ar_account=w.accrued)
        self.assertEqual(a.receivable(SimpleNamespace(ar_account=None, customer_group=group)), w.accrued)

    def test_falls_back_to_treasury_and_reports_gaps(self):
        from accounting.bank_management.models import TreasuryAccountingConfig
        from sales.sales_setup.models import SalesAccountingConfig
        w = self.w
        SalesAccountingConfig.objects.filter(pk=w.sales_config.pk).update(
            ar_account=None, customer_advance_account=None, default_revenue_account=None,
            service_revenue_account=None, delivery_journal=None, sales_return_account=None,
            output_vat_account=None)
        a = self.accounts()
        with self.assertRaisesMessage(ValidationError, 'No accounts receivable account'):
            a.receivable()
        TreasuryAccountingConfig.objects.create(
            company=w.company, default_ar_control=w.ar, customer_advance_account=w.advance)
        a = self.accounts()
        self.assertEqual(a.receivable(), w.ar)
        self.assertEqual(a.advance(), w.advance)
        self.assertEqual(a.delivery_journal(), w.sales_journal)
        with self.assertRaisesMessage(ValidationError, 'No sales revenue account'):
            a.revenue(w.pumping)
        with self.assertRaisesMessage(ValidationError, 'No sales revenue account'):
            a.returns(w.concrete)
        vat = TaxCode.objects.create(company=w.company, code='VAT15', name='VAT', tax_type=TaxType.VAT_OUTPUT, rate=15)
        with self.assertRaisesMessage(ValidationError, 'No output VAT account'):
            a.tax(vat)
        vat.gl_account = w.output_vat
        self.assertEqual(a.tax(vat), w.output_vat)

    def test_unconfigured_company_is_refused(self):
        from sales.sales_setup.utils.sales_accounts import SalesAccounts
        from production.production_setup.utils.production_accounts import ProductionAccounts
        other = build_world('SL99', 'OTH', 'Other Co')
        with self.assertRaisesMessage(ValidationError, 'Sales accounting is not configured'):
            SalesAccounts(other.company)
        with self.assertRaisesMessage(ValidationError, 'Production accounting is not configured'):
            ProductionAccounts(other.company)


class ProductionAccountsTests(SalesTestBase):

    def test_resolution_and_gaps(self):
        from production.production_setup.models import ProductionAccountingConfig
        from production.production_setup.utils.production_accounts import ProductionAccounts
        w = self.w
        a = ProductionAccounts(w.company)
        self.assertEqual(a.journal(), w.production_journal)
        self.assertEqual(a.wip(), w.wip)
        self.assertEqual(a.absorbed('LABOUR'), w.absorbed_labour)
        self.assertEqual(a.absorbed('MACHINE'), w.absorbed_machine)
        self.assertEqual(a.absorbed('OVERHEAD'), w.absorbed_overhead)
        self.assertEqual(a.variance(), w.prod_variance)
        self.assertEqual(a.overhead_variance(), w.oh_variance)
        self.assertEqual(a.scrap_loss(), w.scrap_loss)
        self.assertEqual(a.inventory(w.concrete), w.fg_inventory)
        self.assertEqual(a.cost_center(), w.plant_cost_center)
        with self.assertRaises(ValidationError):
            a.inventory(w.pumping)
        ProductionAccountingConfig.objects.filter(company=w.company).update(wip_account=None)
        with self.assertRaisesMessage(ValidationError, 'No production WIP account'):
            ProductionAccounts(w.company).wip()


class ConfigAPITests(APIMixin, SalesTestBase):
    SALES = '/api/sales/sales-config/'
    PRODUCTION = '/api/production/production-config/'

    def test_fetch_and_save_sales_config(self):
        from sales.sales_setup.models import SalesAccountingConfig
        w = self.w
        response = self.client.get(f'{self.SALES}fetch/', {'company': str(w.company.pk)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['ar_account_name'], f'{w.ar.code} — {w.ar.name}')

        SalesAccountingConfig.objects.all().delete()
        response = self.client.get(f'{self.SALES}fetch/', {'company': str(w.company.pk)})
        self.assertIsNone(response.data['data'])
        response = self.client.post(f'{self.SALES}save/', {
            'company': str(w.company.pk), 'ar_account': str(w.ar.pk), 'sales_journal': str(w.sales_journal.pk),
            'credit_check_mode': 'WARN'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        config = SalesAccountingConfig.objects.get(company=w.company)
        self.assertEqual((config.ar_account, config.credit_check_mode, config.last_updated_by),
                         (w.ar, 'WARN', w.employee))
        response = self.client.post(f'{self.SALES}save/', {
            'company': str(w.company.pk), 'credit_check_mode': 'BLOCK'}, format='json')
        self.assertEqual(response.status_code, 200)
        config.refresh_from_db()
        self.assertEqual((config.ar_account, config.credit_check_mode), (w.ar, 'BLOCK'))
        from audit.models import CRUDLog
        log = CRUDLog.objects.filter(object_id=str(config.pk), action='UPDATE').latest('timestamp')
        self.assertEqual(log.changes, {'credit_check_mode': {'old': 'WARN', 'new': 'BLOCK'}})
        self.assertEqual(self.client.get(f'{self.SALES}get-model-history/').status_code, 200)

    def test_rejects_other_company_accounts_and_companies(self):
        w = self.w
        foreign = build_world('SL77', 'FRN', 'Foreign Co')
        response = self.client.post(f'{self.SALES}save/', {
            'company': str(w.company.pk), 'ar_account': str(foreign.ar.pk)}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('same company', response.data['error'])
        response = self.client.post(f'{self.SALES}save/', {'company': str(foreign.company.pk)}, format='json')
        self.assertEqual(response.status_code, 400)
        response = self.client.get(f'{self.SALES}fetch/', {'company': str(foreign.company.pk)})
        self.assertEqual(response.status_code, 400)

    def test_rejects_an_account_of_the_wrong_type(self):
        w = self.w
        response = self.client.post(f'{self.SALES}save/', {
            'company': str(w.company.pk), 'default_revenue_account': str(w.ar.pk)}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('expected REVENUE / INCOME', response.data['error'])
        response = self.client.post(f'{self.PRODUCTION}save/', {
            'company': str(w.company.pk), 'wip_account': str(w.revenue.pk)}, format='json')
        self.assertEqual(response.status_code, 400)
        # Contra accounts accept either P&L side.
        response = self.client.post(f'{self.SALES}save/', {
            'company': str(w.company.pk), 'sales_return_account': str(w.cogs.pk)}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def test_production_config_round_trip(self):
        w = self.w
        response = self.client.post(f'{self.PRODUCTION}save/', {
            'company': str(w.company.pk), 'allow_over_production_percent': '5'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        data = self.client.get(f'{self.PRODUCTION}fetch/', {'company': str(w.company.pk)}).data['data']
        self.assertEqual(data['allow_over_production_percent'], '5.000')
        self.assertEqual(data['wip_account'], w.wip.pk)
        self.assertEqual(self.client.get(f'{self.PRODUCTION}get-model-history/').status_code, 200)

    def test_lookups(self):
        w = self.w
        sales = self.client.get(f'{self.SALES}lookups/', {'company': str(w.company.pk)}).data['data']
        self.assertIn(w.ar.code, [a['code'] for a in sales['accounts']])
        self.assertIn('Sales Journal', [j['name'] for j in sales['journals']])
        self.assertIn(w.cost_center.pk, [c['id'] for c in sales['cost_centers']])
        self.assertEqual(sales['account_rules']['default_revenue_account'], ['REVENUE', 'INCOME'])
        self.assertEqual(sales['account_rules']['sales_return_account'],
                         ['REVENUE', 'INCOME', 'EXPENSE', 'EXPENDITURE'])
        production = self.client.get(f'{self.PRODUCTION}lookups/', {'company': str(w.company.pk)}).data['data']
        self.assertEqual({x['warehouse_type'] for x in production['warehouses']}, {'CENTRAL', 'PLANT'})
        self.assertEqual(self.client.get(f'{self.SALES}lookups/', {'company': 'nope'}).status_code, 400)

    def test_permission_gates(self):
        gates = [
            ('get', f'{self.SALES}fetch/', ('sales-configuration', 'view')),
            ('post', f'{self.SALES}save/', ('sales-configuration', 'update')),
            ('get', f'{self.SALES}get-model-history/', ('sales-configuration', 'audit-view-model')),
            ('get', f'{self.PRODUCTION}fetch/', ('production-configuration', 'view')),
            ('post', f'{self.PRODUCTION}save/', ('production-configuration', 'update')),
        ]
        self.check_permission.return_value = False
        for method, url, gate in gates:
            with self.subTest(url=url):
                self.check_permission.reset_mock()
                response = getattr(self.client, method)(url, {}, format='json')
                self.assertEqual(response.status_code, 403)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in self.check_permission.call_args_list}
                self.assertEqual(checked, {gate})
