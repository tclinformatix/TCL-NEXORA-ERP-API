"""Chart of accounts export: which accounts the filters select, the three files, and the gates."""
import json
from io import BytesIO
from unittest.mock import patch

import pypdfium2 as pdfium
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from accounting.models import Account, CompanyAccountingConfig, Currency
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

URL = '/api/accounting/account/export/{}/'
PERMISSION = 'permission_manager.client.HRMPermissionClient.check_user_permission'
COMPANIES = 'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company'
PDF_LOGO = ('requisition_management.reports.requisition.pdf_export_utils.'
            'RequisitionPDFExportUtil._fetch_company_logo_bytes')
XLSX_LOGO = 'report_engine.excel_export_utils.SectionReportExcelExportUtil._company_logo_stream'


class COAExportBase(TestCase):
    COA_TYPE = 'SINGLE'

    def setUp(self):
        self.company = self.make_company('COAX1', 'Rahman & Sons', self.COA_TYPE)
        self.granted = {'export', 'export-json'}
        for target, options in (
            (PERMISSION, {'side_effect': self._is_granted}),
            (COMPANIES, {'return_value': (self.company, [self.company])}),
            (PDF_LOGO, {'return_value': None}),
            (XLSX_LOGO, {'return_value': None}),
            ('authentication.client.HRMAuthClient.validate_token', {'return_value': {
                'valid': True, 'user_id': 'COAX-EMP', 'username': 'exporter',
                'employee_id': 'COAX-EMP', 'company_reference_id': 'COAX1', 'is_admin': False,
                'is_blocked': False, 'is_verified': True, 'is_active': True, 'is_staff': False,
                'is_superuser': False, 'permissions': [], 'groups': []}}),
            ('authentication.user_handler.UserHandler.prepare_user_data',
             {'return_value': {'user_id': 'COAX-EMP'}}),
        ):
            patcher = patch(target, **options)
            patcher.start()
            self.addCleanup(patcher.stop)
        EmployeeModelSnapshot.objects.create(
            employee_id='COAX-EMP', company_reference_id='COAX1',
            employee_full_name='Exporter', employee_status='active')
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer coa-export-test')

    def _is_granted(self, *args, **kwargs):
        return bool(self.granted & {*args, *kwargs.values()})

    @staticmethod
    def make_company(ref, name, coa_type):
        company = CompanyModelSnapShot.objects.create(
            reference_id=ref, company_name=name, company_short_name=ref)
        currency = Currency.objects.create(
            company=company, code='BDT', name='Taka', symbol='BDT', precision=2)
        CompanyAccountingConfig.objects.create(
            company=company, coa_type=coa_type, currency=currency, sync_depth=2,
            coa_entity_type='LOCATION' if coa_type == 'MULTIPLE' else '')
        return company

    def account(self, code, name, parent=None, type_='ASSET', company=None, **extra):
        return Account.objects.create(
            company=company or self.company, code=code, name=name, parent=parent,
            account_type=type_, normal_balance='DEBIT', created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM', **extra)

    def get(self, fmt, **params):
        params.setdefault('company_id', str(self.company.id))
        return self.client.get(URL.format(fmt), params)

    def export_json(self, **params):
        response = self.get('json', **params)
        self.assertEqual(response.status_code, 200, response.content[:300])
        return json.loads(response.content)

    def codes(self, **params):
        """``{code: is_match}`` for everything exported."""
        found = {}

        def walk(node):
            found[node['code']] = node['is_match']
            for child in node['children']:
                walk(child)

        for chart in self.export_json(**params)['charts']:
            for root in chart['accounts']:
                walk(root)
        return found


class SingleCOAExportTests(COAExportBase):

    def setUp(self):
        super().setUp()
        assets = self.account('1', 'Assets', is_header=True)
        current = self.account('11', 'Current Assets', assets, is_header=True)
        self.account('111', 'Cash in Hand', current, description='Petty cash ৳ & float')
        self.account('112', 'Old Cash Box', current, is_active=False)
        self.account('12', 'Fixed Assets', assets)
        costs = self.account('8', 'Expenses', type_='EXPENSE', is_header=True)
        self.account('81', 'Cash Shortage', costs, type_='EXPENSE', description='=1+1')

    # ── filters ─────────────────────────────────────────────────────────────
    def test_defaults_export_every_active_account(self):
        self.assertEqual(self.codes(), dict.fromkeys(['1', '11', '111', '12', '8', '81'], True))

    def test_show_inactive(self):
        self.assertIn('112', self.codes(show_inactive='true'))

    def test_account_type(self):
        self.assertEqual(set(self.codes(account_type='EXPENSE')), {'8', '81'})

    def test_search_keeps_the_parents_of_a_match(self):
        self.assertEqual(self.codes(search='cash in'), {'1': False, '11': False, '111': True})

    def test_search_matches_code(self):
        self.assertEqual(self.codes(search='81'), {'8': False, '81': True})

    def test_filters_combine(self):
        self.assertEqual(set(self.codes(search='cash')), {'1', '11', '111', '8', '81'})
        self.assertEqual(set(self.codes(search='cash', account_type='ASSET')), {'1', '11', '111'})
        self.assertEqual(set(self.codes(search='cash', account_type='ASSET', show_inactive='true')),
                         {'1', '11', '111', '112'})

    def test_an_inactive_parent_is_kept_for_its_active_child(self):
        Account.objects.filter(code='11').update(is_active=False)
        self.assertEqual(self.codes(account_type='ASSET'),
                         {'1': True, '11': False, '111': True, '12': True})

    # ── files ───────────────────────────────────────────────────────────────
    def test_json_is_a_nested_download_without_ids(self):
        response = self.get('json')
        self.assertRegex(response['Content-Disposition'],
                         r'^attachment; filename="COAX1-Chart-of-Accounts-[\d-]+\.json"$')
        payload = json.loads(response.content)
        self.assertEqual((payload['company'], payload['total_accounts']), ('Rahman & Sons', 6))
        self.assertEqual([c['label'] for c in payload['charts']], ['Mother COA'])
        assets = payload['charts'][0]['accounts'][0]
        self.assertNotIn('id', assets)
        self.assertEqual([c['code'] for c in assets['children']], ['11', '12'])
        self.assertEqual(assets['children'][0]['children'][0]['description'],
                         'Petty cash ৳ & float')

    def test_excel_is_indented_grouped_and_has_no_formulas(self):
        response = self.get('excel')
        self.assertEqual(response.status_code, 200)
        ws = load_workbook(BytesIO(response.content)).active
        rows = {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1)}
        self.assertEqual([cell.value for cell in ws[rows['Account']]],
                         ['Account', 'Level', 'Type', 'Normal Balance', 'Status', 'Description'])
        cash = rows['111 - Cash in Hand']
        self.assertEqual([ws.row_dimensions[r].outlineLevel for r in
                          (rows['1 - Assets'], rows['11 - Current Assets'], cash)], [0, 1, 2])
        self.assertEqual(ws.cell(cash, 1).alignment.indent, 4)
        self.assertEqual(ws.cell(cash, 2).value, 3)
        self.assertTrue(ws.auto_filter.ref.startswith(f"A{rows['Account']}:"))
        self.assertEqual(ws.cell(rows['81 - Cash Shortage'], 6).value, '=1+1')
        self.assertFalse([c.coordinate for row in ws for c in row if c.data_type == 'f'])

    def test_pdf_is_landscape_and_repeats_its_headings(self):
        parent = Account.objects.get(code='12')
        for n in range(120):
            self.account(f'12{n:03}', f'Vehicle <{n}> & spare parts ' * (4 if n % 9 == 0 else 1),
                         parent, description='A long description ' * 12)
        response = self.get('pdf')
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response['Content-Disposition'].startswith('inline'))
        document = pdfium.PdfDocument(response.content)
        self.addCleanup(document.close)
        self.assertGreater(len(document), 2)
        text = ''
        for page in document:
            self.assertGreater(page.get_width(), page.get_height())
            page_text = page.get_textpage().get_text_range()
            self.assertIn('Description', page_text)
            text += page_text
        self.assertIn('12119 - Vehicle <119> & spare parts', text)

    def test_nothing_matching_still_gives_a_file(self):
        self.assertEqual(self.export_json(search='zzz')['charts'], [])
        self.assertEqual(self.get('excel', search='zzz').status_code, 200)
        document = pdfium.PdfDocument(self.get('pdf', search='zzz').content)
        self.addCleanup(document.close)
        self.assertIn('No accounts match', document[0].get_textpage().get_text_range())

    # ── access ──────────────────────────────────────────────────────────────
    def test_each_format_needs_its_permissions(self):
        for granted, expected in (
            (set(), (403, 403, 403)),
            ({'export'}, (200, 200, 403)),
            ({'export-json'}, (403, 403, 403)),
            ({'export', 'export-json'}, (200, 200, 200)),
        ):
            with self.subTest(granted=granted):
                self.granted = granted
                self.assertEqual(
                    tuple(self.get(f).status_code for f in ('pdf', 'excel', 'json')), expected)

    def test_another_company_is_refused(self):
        other = self.make_company('COAX2', 'Other', 'SINGLE')
        self.account('9', 'Secret', company=other)
        for fmt in ('pdf', 'excel', 'json'):
            response = self.get(fmt, company_id=str(other.id))
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(b'Secret', response.content)

    def test_company_is_required(self):
        self.assertEqual(self.client.get(URL.format('json')).status_code, 400)


class MultipleCOAExportTests(COAExportBase):
    COA_TYPE = 'MULTIPLE'

    def test_mother_chart_comes_first_then_each_entity(self):
        location = LocationModelSnapshot.objects.create(
            reference_id='LOCX', reference_source='hrm', location_name='Dhaka Branch',
            location_code='DHK', location_type='branch', city='Dhaka', country='Bangladesh',
            company_reference_id=self.company.reference_id,
            company_name=self.company.company_name, health='active')
        CostCenter.objects.create(
            cost_center_type=CostCenterType.objects.create(
                company=self.company, type_name='General'),
            cost_center_location=location, cost_center_name='Main', short_name='MCC')
        self.account('1', 'Assets')
        root = self.account('L1A', 'Branch Assets')
        child = self.account('L1B', 'Branch Cash', root)
        # Written directly: the sync service that normally creates these is not under test.
        Account.objects.filter(pk__in=[root.pk, child.pk]).update(
            reference_id='L1', coa_entity_type='LOCATION', coa_entity_id=str(location.pk),
            coa_entity_name='Dhaka Branch')

        charts = self.export_json()['charts']
        self.assertEqual([(c['label'], c['reference_id']) for c in charts],
                         [('Mother COA', ''), ('Location — Dhaka Branch (L1)', 'L1')])
        self.assertEqual(charts[1]['accounts'][0]['children'][0]['name'], 'Branch Cash')

        ws = load_workbook(BytesIO(self.get('excel').content)).active
        labels = {ws.cell(r, 1).value: ws.cell(r, 2).value for r in range(1, ws.max_row + 1)}
        self.assertEqual(labels['Account'], 'Chart')
        self.assertEqual(labels['L1B - Branch Cash'], 'Location — Dhaka Branch (L1)')
        self.assertEqual(self.get('pdf').status_code, 200)
