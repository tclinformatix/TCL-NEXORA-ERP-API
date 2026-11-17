"""Phase 1: customer master, groups, payment terms, credit, Customer 360, bulk import, project links."""
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType
from accounting.tax_management.models import TaxCode, TaxType
from customer_management.models import Customer, CustomerGroup, CustomerType, PaymentTerm, PaymentTermInstallment
from customer_management.utils import credit_service
from customer_management.utils.credit_service import check_credit, customer_exposure, register_exposure_provider
from customer_management.utils.customer_ledger import balances_by_customer, customer_entity, ledger_balance
from customer_management.utils.customer_overview import customer_overview
from customer_management.utils.payment_terms import due_schedule, final_due_date, validate_installments
from sales.sales_setup.models import CreditCheckMode

from tests.sales_management.base import D, TODAY, APIMixin, SalesTestBase, build_world


def post_receivable(w, customer, amount, status='SUBMITTED'):
    """A voucher owing ``amount`` from ``customer`` (Dr AR tagged / Cr revenue)."""
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    # Any saved row can stand in for the source document; each voucher needs its own.
    document = PaymentTerm.objects.create(
        company=w.company, code=f'DOC{PaymentTerm.objects.count()}', name='Voucher source')
    entry = build_system_voucher(
        company=w.company, journal=w.sales_journal, date=TODAY, source='SALES_INVOICE', document=document,
        lines=[{'account': w.ar, 'debit': amount, 'subsidiary_entity': customer_entity(customer)},
               {'account': w.revenue, 'credit': amount}], cost_center=w.cost_center)
    if status != 'SUBMITTED':
        entry.status = status
        entry.save(update_fields=['status'])
    return entry


class PaymentTermTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.w = build_world('PT01', 'PTC')

    def test_schedules(self):
        day = date(2026, 1, 31)
        self.assertEqual(due_schedule(None, day, '100'), [(day, D('100'))])
        net30 = PaymentTerm.objects.create(company=self.w.company, code='N30', name='Net 30', due_days=30)
        self.assertEqual(due_schedule(net30, day, 100), [(day + timedelta(days=30), D('100'))])
        split = PaymentTerm.objects.create(company=self.w.company, code='SPLIT', name='Thirds')
        for seq, days in enumerate((0, 30, 60), start=1):
            PaymentTermInstallment.objects.create(term=split, sequence=seq, percent=D('33.333'), due_days=days)
        schedule = due_schedule(split, day, '100.000')
        self.assertEqual([a for _, a in schedule], [D('33.333'), D('33.333'), D('33.334')])
        self.assertEqual(final_due_date(split, day), day + timedelta(days=60))

    def test_installments_must_add_to_100(self):
        validate_installments([])
        validate_installments([{'percent': '60'}, {'percent': '40'}])
        with self.assertRaisesMessage(ValidationError, 'add up to 90'):
            validate_installments([{'percent': '60'}, {'percent': '30'}])


class CustomerModelTests(SalesTestBase):

    def test_code_and_subledger_party_are_created_on_save(self):
        w = self.w
        first = Customer.objects.create(company=w.company, customer_name='Alpha Builders')
        second = Customer.objects.create(company=w.company, customer_name='Beta Builders')
        self.assertEqual((first.customer_code, second.customer_code), ('SLS-CUS-0001', 'SLS-CUS-0002'))
        entity = SubsidiaryEntity.objects.get(object_id=str(first.pk))
        self.assertEqual((entity.entity_type, entity.code, entity.display_name),
                         (SubsidiaryEntityType.CUSTOMER, 'SLS-CUS-0001', 'Alpha Builders'))
        self.assertEqual(customer_entity(first), entity)
        self.assertIn('Alpha Builders', str(first))

    def test_effective_term_falls_back_to_group(self):
        w = self.w
        term = PaymentTerm.objects.create(company=w.company, code='N15', name='Net 15', due_days=15)
        group = CustomerGroup.objects.create(company=w.company, code='DEV', name='Developers', default_payment_term=term)
        customer = Customer.objects.create(company=w.company, customer_name='Gamma', customer_group=group)
        self.assertEqual(customer.effective_payment_term, term)
        self.assertEqual(str(group), 'Developers')
        self.assertIn('N15', str(term))


class CreditTests(SalesTestBase):

    def setUp(self):
        self.customer = Customer.objects.create(
            company=self.w.company, customer_name='Credit Co', credit_limit=D('1000'))

    def test_ledger_counts_live_vouchers_only(self):
        w, c = self.w, self.customer
        self.assertEqual(ledger_balance(c), D('0'))
        post_receivable(w, c, '400')
        archived = post_receivable(w, c, '999', status='ARCHIVED')
        self.assertEqual(ledger_balance(c), D('400'))
        self.assertEqual(ledger_balance(c, posted_only=True), D('0'))
        self.assertEqual(ledger_balance(c, as_of=TODAY - timedelta(days=1)), D('0'))
        self.assertEqual(balances_by_customer(w.company)[str(c.pk)], D('400'))
        self.assertEqual(balances_by_customer(w.company, as_of=TODAY)[str(c.pk)], D('400'))
        self.assertTrue(archived.lines.exists())
        SubsidiaryEntity.objects.filter(object_id=str(c.pk)).update(object_id='gone')
        self.assertIsNone(customer_entity(c, create=False))
        self.assertEqual(ledger_balance(c), D('0'))

    def test_modes_hold_and_providers(self):
        w, c = self.w, self.customer
        post_receivable(w, c, '700')
        self.assertTrue(check_credit(c, '300').allowed)
        blocked = check_credit(c, '301')
        self.assertEqual((blocked.allowed, blocked.needs_release), (False, True))
        self.assertIn('exceed the credit limit', blocked.message)
        warn = check_credit(c, '301', mode=CreditCheckMode.WARN)
        self.assertEqual((warn.allowed, bool(warn.message)), (True, True))
        self.assertTrue(check_credit(c, '5000', mode=CreditCheckMode.NONE).allowed)

        c.credit_hold, c.credit_hold_reason = True, 'Cheque bounced'
        decision = check_credit(c, '1')
        self.assertFalse(decision.allowed)
        self.assertIn('Cheque bounced', decision.message)

        self.addCleanup(credit_service._PROVIDERS.pop, 'test_orders', None)
        register_exposure_provider('test_orders', 'Open orders', lambda customer, exclude=None: D('250'))
        exposure = customer_exposure(c)
        self.assertEqual(exposure['total'], D('950'))
        self.assertEqual(exposure['available'], D('50'))
        self.assertEqual([p['key'] for p in exposure['parts']][:1], ['ledger'])

    def test_mode_comes_from_config_or_defaults_to_block(self):
        from sales.sales_setup.models import SalesAccountingConfig
        c = self.customer
        SalesAccountingConfig.objects.filter(company=self.w.company).update(credit_check_mode=CreditCheckMode.NONE)
        self.assertTrue(check_credit(c, '99999').allowed)
        SalesAccountingConfig.objects.filter(company=self.w.company).delete()
        self.assertFalse(check_credit(c, '99999').allowed)

    def test_overview_sections(self):
        from project_management.models import Project, ProjectType
        w, c = self.w, self.customer
        ptype = ProjectType.objects.create(company=w.company, type_name='Building')
        Project.objects.create(project_code='P-1', project_name='Tower', project_type=ptype, customer=c)
        data = customer_overview(c)
        sections = {s['key']: s['rows'] for s in data['sections']}
        self.assertEqual(sections['projects'][0]['name'], 'Tower')
        self.assertEqual(sections['receipts'], [])
        self.assertEqual(sections['contracts'], [])
        self.assertEqual(data['credit']['credit_limit'], D('1000'))


class CustomerAPITests(APIMixin, SalesTestBase):
    URL = '/api/customer-management/customers/'

    def setUp(self):
        super().setUp()
        w = self.w
        self.term = PaymentTerm.objects.create(company=w.company, code='N30', name='Net 30', due_days=30)
        self.group = CustomerGroup.objects.create(company=w.company, code='DEV', name='Developers')
        self.vat = TaxCode.objects.create(company=w.company, code='VAT15', name='VAT 15%',
                                          tax_type=TaxType.VAT_OUTPUT, rate=15, gl_account=w.output_vat)
        from project_management.models import Project, ProjectType
        self.project = Project.objects.create(
            project_code='SITE-1', project_name='Gulshan Tower',
            project_type=ProjectType.objects.create(company=w.company, type_name='Building'))

    def payload(self, **overrides):
        data = {
            'company': str(self.w.company.pk), 'customer_name': 'Rupayan Developers', 'customer_type': 'COMPANY',
            'customer_group': str(self.group.pk), 'payment_term': str(self.term.pk),
            'default_tax_code': str(self.vat.pk), 'credit_limit': '500000', 'bin_no': '000123456',
            'salesperson': str(self.w.employee.pk), 'vds_applicable': True,
            'contacts': [{'name': 'Karim', 'phone': '017', 'is_primary': True}, {'name': 'Rahim'}],
            'addresses': [
                {'address_type': 'BILLING', 'address_line': 'Gulshan 2', 'is_default': True},
                {'address_type': 'SITE', 'address_line': 'Plot 7', 'label': 'Tower site',
                 'project': self.project.pk, 'is_default': True},
            ],
        }
        data.update(overrides)
        return data

    def test_full_lifecycle(self):
        response = self.client.post(f'{self.URL}create/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        data = response.data['data']
        self.assertEqual(data['customer_code'], 'SLS-CUS-0001')
        self.assertEqual(len(data['contacts']), 2)
        self.assertEqual(data['addresses'][1]['project_name'], 'Gulshan Tower')
        self.assertEqual(data['payment_term_name'], 'Net 30')
        self.assertEqual(data['created_by_name'], self.w.employee.employee_full_name)
        pk = data['id']

        response = self.client.put(f'{self.URL}{pk}/update/', {
            'trade_name': 'Rupayan', 'contacts': [{'name': 'Only one', 'is_primary': True}]}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['data']['trade_name'], 'Rupayan')
        self.assertEqual(len(response.data['data']['contacts']), 1)
        self.assertEqual(len(response.data['data']['addresses']), 2)

        listing = self.client.get(f'{self.URL}fetch/', {'company': str(self.w.company.pk), 'search': 'rupayan',
                                                        'is_active': 'true', 'credit_hold': 'false',
                                                        'customer_group': str(self.group.pk)})
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data['pagination']['total_count'], 1)
        self.assertEqual(listing.data['results'][0]['balance'], 0)
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'with_balance': 'false'}).data['results'][0]['balance'],
                         None)

        dropdown = self.client.get(f'{self.URL}dropdown/', {'search': 'Rup', 'customer_type': 'COMPANY'}).data['data']
        self.assertEqual(dropdown[0]['payment_term'], str(self.term.pk))
        self.assertEqual(self.client.get(f'{self.URL}{pk}/detail/').data['data']['bin_no'], '000123456')
        self.assertEqual(self.client.get(f'{self.URL}{pk}/credit/').data['data']['credit_limit'], D('500000'))
        self.assertIn('sections', self.client.get(f'{self.URL}{pk}/overview/').data['data'])
        self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)

        lookups = self.client.get(f'{self.URL}lookups/', {'company': str(self.w.company.pk)}).data['data']
        self.assertEqual([t['code'] for t in lookups['tax_codes']], ['VAT15'])
        self.assertEqual(lookups['projects'][0]['project_name'], 'Gulshan Tower')

        hold = self.client.post(f'{self.URL}{pk}/credit-hold/', {'hold': True}, format='json')
        self.assertEqual(hold.status_code, 400)
        hold = self.client.post(f'{self.URL}{pk}/credit-hold/', {'hold': True, 'reason': 'Overdue'}, format='json')
        self.assertTrue(hold.data['data']['credit_hold'])
        release = self.client.post(f'{self.URL}{pk}/credit-hold/', {'hold': False}, format='json')
        self.assertEqual(release.data['data']['credit_hold_reason'], '')

        self.project.customer_id = pk
        self.project.save()
        self.assertEqual(self.client.delete(f'{self.URL}{pk}/delete/').status_code, 400)
        self.project.customer_id = None
        self.project.save()
        self.assertEqual(self.client.delete(f'{self.URL}{pk}/delete/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}{pk}/detail/').status_code, 404)

    def test_update_audit_records_only_what_changed(self):
        from audit.models import CRUDLog
        pk = self.client.post(f'{self.URL}create/', self.payload(), format='json').data['data']['id']
        self.client.put(f'{self.URL}{pk}/update/', self.payload(credit_limit='750000'), format='json')
        log = CRUDLog.objects.filter(object_id=pk, action='UPDATE').latest('timestamp')
        self.assertEqual(set(log.changes), {'credit_limit'})
        self.assertEqual(log.changes['credit_limit'], {'old': '500000.000', 'new': '750000.000'})

        self.client.post(f'{self.URL}{pk}/credit-hold/', {'hold': True, 'reason': 'Overdue'}, format='json')
        log = CRUDLog.objects.filter(object_id=pk, action='UPDATE').latest('timestamp')
        self.assertEqual(log.changes['credit_hold'], {'old': False, 'new': True})

    def test_validation(self):
        foreign = build_world('SL88', 'FGN', 'Foreign Co')
        foreign_group = CustomerGroup.objects.create(company=foreign.company, code='X', name='X')
        input_vat = TaxCode.objects.create(company=self.w.company, code='IN15', name='In', tax_type=TaxType.VAT_INPUT)
        cases = [
            ({'customer_group': str(foreign_group.pk)}, 'customer_group'),
            ({'default_tax_code': str(input_vat.pk)}, 'output VAT'),
            ({'customer_type': 'INTERCOMPANY'}, 'sister company'),
            ({'customer_type': 'INTERCOMPANY', 'intercompany_company': str(self.w.company.pk)}, 'its own'),
            ({'intercompany_company': str(foreign.company.pk)}, 'Only an inter-company'),
            ({'contacts': [{'name': 'A', 'is_primary': True}, {'name': 'B', 'is_primary': True}]}, 'primary'),
            ({'addresses': [{'address_type': 'BILLING', 'address_line': 'x', 'is_default': True},
                            {'address_type': 'BILLING', 'address_line': 'y', 'is_default': True}]}, 'default'),
            ({'credit_limit': '-1'}, 'negative'),
            ({'salesperson': str(foreign.employee.pk)}, 'another company'),
        ]
        for overrides, message in cases:
            with self.subTest(message=message):
                response = self.client.post(f'{self.URL}create/', self.payload(**overrides), format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.data['error'])
        foreign_project = __import__('project_management.models', fromlist=['Project']).Project.objects.create(
            project_code='F-1', project_name='Foreign', project_type=__import__(
                'project_management.models', fromlist=['ProjectType']).ProjectType.objects.create(
                company=foreign.company, type_name='T'))
        response = self.client.post(f'{self.URL}create/', self.payload(addresses=[
            {'address_type': 'SITE', 'address_line': 'x', 'project': foreign_project.pk}]), format='json')
        self.assertIn('project of this company', response.data['error'])

        self.client.post(f'{self.URL}create/', self.payload(), format='json')
        duplicate = self.client.post(f'{self.URL}create/', self.payload(customer_name='rupayan developers'),
                                     format='json')
        self.assertIn('already exists', duplicate.data['error'])
        self.assertEqual(self.client.post(f'{self.URL}create/', self.payload(company=str(foreign.company.pk)),
                                          format='json').status_code, 400)

    def test_intercompany_customer(self):
        sister = build_world('SL66', 'SIS', 'Sister Co')
        from unittest.mock import patch
        with patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
                   return_value=(self.w.company, [self.w.company, sister.company])):
            response = self.client.post(f'{self.URL}create/', self.payload(
                customer_name='Sister Co', customer_type='INTERCOMPANY',
                intercompany_company=str(sister.company.pk)), format='json')
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data['data']['intercompany_company_name'], 'Sister Co')
            lookups = self.client.get(f'{self.URL}lookups/', {'company': str(self.w.company.pk)}).data['data']
            self.assertEqual(lookups['sister_companies'][0]['company_name'], 'Sister Co')


class GroupAndTermAPITests(APIMixin, SalesTestBase):

    def test_groups(self):
        url = '/api/customer-management/customer-groups/'
        created = self.client.post(f'{url}create/', {
            'company': str(self.w.company.pk), 'code': 'GOV', 'name': 'Government', 'ar_account': str(self.w.ar.pk)},
            format='json')
        self.assertEqual(created.status_code, 201, created.data)
        pk = created.data['data']['id']
        self.assertEqual(created.data['data']['ar_account_name'], f'{self.w.ar.code} — {self.w.ar.name}')
        self.assertEqual(self.client.put(f'{url}{pk}/update/', {'name': 'Govt'}, format='json').data['data']['name'],
                         'Govt')
        self.assertEqual(self.client.get(f'{url}fetch/', {'search': 'gov'}).data['pagination']['total_count'], 1)
        self.assertEqual(len(self.client.get(f'{url}dropdown/').data['data']), 1)
        self.assertEqual(self.client.get(f'{url}get-model-history/').status_code, 200)
        foreign = build_world('SL55', 'FG2', 'Foreign 2')
        bad = self.client.put(f'{url}{pk}/update/', {'ar_account': str(foreign.ar.pk)}, format='json')
        self.assertEqual(bad.status_code, 400)
        Customer.objects.create(company=self.w.company, customer_name='Member', customer_group_id=pk)
        self.assertEqual(self.client.delete(f'{url}{pk}/delete/').status_code, 400)

    def test_terms(self):
        url = '/api/customer-management/payment-terms/'
        base = {'company': str(self.w.company.pk), 'code': 'split', 'name': 'Split', 'due_days': 60}
        bad = self.client.post(f'{url}create/', {**base, 'installments': [{'percent': '50', 'due_days': 0}]},
                               format='json')
        self.assertIn('add up to 100', bad.data['error'])
        bad = self.client.post(f'{url}create/', {**base, 'discount_percent': '2', 'discount_days': 90}, format='json')
        self.assertIn('discount window', bad.data['error'])
        created = self.client.post(f'{url}create/', {**base, 'installments': [
            {'percent': '50', 'due_days': 0}, {'percent': '50', 'due_days': 60}]}, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        pk = created.data['data']['id']
        self.assertEqual(created.data['data']['code'], 'SPLIT')
        self.assertEqual(len(created.data['data']['installments']), 2)
        self.assertIn('already exists', self.client.post(f'{url}create/', base, format='json').data['error'])
        schedule = self.client.get(f'{url}{pk}/schedule/', {'date': '2026-01-01', 'amount': '1000'}).data['data']
        self.assertEqual([str(r['due_date']) for r in schedule], ['2026-01-01', '2026-03-02'])
        self.assertEqual(self.client.get(f'{url}{pk}/schedule/', {'date': 'bad'}).status_code, 400)
        updated = self.client.put(f'{url}{pk}/update/', {'installments': []}, format='json')
        self.assertEqual(updated.data['data']['installments'], [])
        self.assertEqual(self.client.get(f'{url}fetch/', {'search': 'spl'}).data['pagination']['total_count'], 1)
        self.assertEqual(len(self.client.get(f'{url}dropdown/').data['data']), 1)
        self.assertEqual(self.client.get(f'{url}get-model-history/').status_code, 200)
        self.assertEqual(self.client.delete(f'{url}{pk}/delete/').status_code, 200)

    def test_permission_gates(self):
        gates = [
            ('get', '/api/customer-management/customers/fetch/', ('customers', 'view')),
            ('post', '/api/customer-management/customers/create/', ('customers', 'create')),
            ('put', '/api/customer-management/customers/00000000-0000-0000-0000-000000000000/update/',
             ('customers', 'update')),
            ('delete', '/api/customer-management/customers/00000000-0000-0000-0000-000000000000/delete/',
             ('customers', 'delete')),
            ('post', '/api/customer-management/customers/00000000-0000-0000-0000-000000000000/credit-hold/',
             ('customers', 'credit-hold')),
            ('get', '/api/customer-management/customers/00000000-0000-0000-0000-000000000000/get-history/',
             ('customers', 'audit-view')),
            ('post', '/api/customer-management/customer-groups/create/', ('customer-groups', 'create')),
            ('get', '/api/customer-management/customer-groups/00000000-0000-0000-0000-000000000000/get-history/',
             ('customer-groups', 'audit-view')),
            ('get', '/api/customer-management/payment-terms/00000000-0000-0000-0000-000000000000/get-history/',
             ('payment-terms', 'audit-view')),
            ('post', '/api/customer-management/payment-terms/create/', ('payment-terms', 'create')),
            ('get', '/api/customer-management/customers/bulk/options/', ('customers', 'view')),
        ]
        self.check_permission.return_value = False
        for method, url, gate in gates:
            with self.subTest(url=url):
                self.check_permission.reset_mock()
                self.assertEqual(getattr(self.client, method)(url, {}, format='json').status_code, 403)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in self.check_permission.call_args_list}
                self.assertEqual(checked, {gate})


class CustomerBulkSpecTests(SalesTestBase):

    def test_validate_and_commit(self):
        from bulk_operations.spec import RowErrors, SpecContext
        from customer_management.bulk_upload.specs.customer import customer_bulk_spec as spec
        w = self.w
        PaymentTerm.objects.create(company=w.company, code='N30', name='Net 30', due_days=30)
        CustomerGroup.objects.create(company=w.company, code='DEV', name='Developers')
        ctx = SpecContext(company=w.company, employee=w.employee)
        self.assertEqual(spec.sample_row(ctx)['customer_type'], CustomerType.COMPANY)
        self.assertEqual(spec.references[0].loader(ctx)[0]['code'], 'DEV')
        self.assertEqual(spec.references[1].loader(ctx)[0]['code'], 'N30')

        errors = RowErrors()
        spec.validate_row(ctx, {'customer_name': 'X', 'group_code': 'NOPE', 'payment_term_code': 'NOPE'}, errors)
        self.assertEqual(len(errors), 2)
        errors = RowErrors()
        spec.validate_row(ctx, {'customer_name': ''}, errors)
        self.assertTrue(errors)
        with self.assertRaises(ValueError):
            spec.commit_row(ctx, {'customer_name': 'X', 'group_code': 'NOPE'})

        row = {'customer_name': 'Imported Ltd', 'group_code': 'dev', 'payment_term_code': 'n30',
               'credit_limit': D('1000'), 'billing_address': 'Dhaka', 'is_active': None}
        errors = RowErrors()
        spec.validate_row(ctx, row, errors)
        self.assertFalse(errors)
        from unittest.mock import patch
        with patch('bulk_operations.utils.audit.log_bulk_action'):
            instance, label = spec.commit_row(ctx, row)
        self.assertEqual(label, f'{instance.customer_code} — Imported Ltd')
        self.assertEqual((instance.customer_group.code, instance.payment_term.code, instance.is_active),
                         ('DEV', 'N30', True))
        self.assertEqual(instance.addresses.get().address_line, 'Dhaka')


class ProjectAndContractCustomerTests(SalesTestBase):

    def test_project_and_contract_must_use_own_company_customers(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from project_management.models import ProjectType
        from project_management.serializers.project_serializers import _check_customer_company
        from project_management.planning_and_forecasting.serializers.construction_contract_serializer import (
            ContractWriteSerializer,
        )
        w = self.w
        ours = Customer.objects.create(company=w.company, customer_name='Ours')
        foreign = build_world('SL44', 'FG3', 'Foreign 3')
        theirs = Customer.objects.create(company=foreign.company, customer_name='Theirs')
        ptype = ProjectType.objects.create(company=w.company, type_name='Building')
        _check_customer_company(ours, ptype)
        _check_customer_company(None, ptype)
        with self.assertRaises(DRFValidationError):
            _check_customer_company(theirs, ptype)

        with self.assertRaises(DRFValidationError):
            ContractWriteSerializer().validate({'company': w.company, 'customer': theirs})
        attrs = ContractWriteSerializer().validate({'company': w.company, 'customer': ours})
        self.assertEqual(attrs['client_name'], 'Ours')


class CustomerBulkAPITests(APIMixin, SalesTestBase):
    URL = '/api/customer-management/customers/bulk/'

    def test_endpoints_answer(self):
        import uuid
        company = {'company_id': str(self.w.company.pk)}
        self.assertEqual(self.client.get(f'{self.URL}options/', company).status_code, 200)
        for fmt in ('excel', 'csv', 'json'):
            with self.subTest(fmt=fmt):
                self.assertEqual(self.client.get(f'{self.URL}template/{fmt}/', company).status_code, 200)
                self.assertNotEqual(self.client.post(f'{self.URL}upload/{fmt}/', company).status_code, 403)
        self.assertEqual(self.client.get(f'{self.URL}history/', company).status_code, 200)
        missing = uuid.uuid4()
        for suffix in ('status', 'rows', 'error-report'):
            self.assertIn(self.client.get(f'{self.URL}{missing}/{suffix}/').status_code, (400, 404))
        for suffix in ('commit', 'cancel'):
            self.assertIn(self.client.post(f'{self.URL}{missing}/{suffix}/').status_code, (400, 404))
