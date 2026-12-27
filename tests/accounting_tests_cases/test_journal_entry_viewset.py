"""
Essential Test Cases for JournalEntryViewset
Uses TestBaseDatabase for common setup
All test data created once in setUp() and reused
"""

from rest_framework import status
from accounting.models import (
    Journal, JournalEntry, JournalLine, 
    Currency, CompanyAccountingConfig, Account
)
from cost_center.models import CostCenter
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from unittest.mock import patch
from datetime import date
from decimal import Decimal
from tests.db.base import TestBaseDatabase

User = get_user_model()


class TestJournalEntryViewset(TestBaseDatabase):
    """Essential tests for JournalEntryViewset - Reusable setup"""
    
    def setUp(self):
        """Setup all test data once"""
        super().setUp()
        
        # ==================== USER & AUTH ====================
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123'
        )
        
        # Mock authentication permission
        self.auth_patcher = patch('authentication.permissions.IsAuthenticated.has_permission')
        self.mock_auth = self.auth_patcher.start()
        self.mock_auth.return_value = True
        
        # ==================== CURRENCY & CONFIG ====================
        self.currency = Currency.objects.create(
            company=self.company_01,
            code="BDT",
            name="Taka",
            symbol="৳",
            precision=2
        )
        
        self.config = CompanyAccountingConfig.objects.create(
            company=self.company_01,
            currency=self.currency,
            coa_type='SINGLE'
        )
        
        # ==================== JOURNAL ====================
        self.journal = Journal.objects.create(
            company=self.company_01,
            code="GEN",
            name="General Journal",
            category="GENERAL",
            sequence_prefix="GEN",
            default_currency=self.currency
        )
        
        # ==================== COST CENTER ====================
        self.cost_center = CostCenter.objects.create(
            cost_center_name="Default Cost Center",
            short_name="DCC"
        )
        
        # ==================== ACCOUNTS ====================
        self.account1 = Account.objects.create(
            company=self.company_01,
            code="1000",
            name="Cash",
            account_type="ASSET",
            normal_balance="DEBIT",
            is_header=False,
            created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM'
        )
        
        self.account2 = Account.objects.create(
            company=self.company_01,
            code="4000",
            name="Revenue",
            account_type="REVENUE",
            normal_balance="CREDIT",
            is_header=False,
            created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM'
        )
        
        self.account3 = Account.objects.create(
            company=self.company_01,
            code="5000",
            name="Expense",
            account_type="EXPENSE",
            normal_balance="DEBIT",
            is_header=False,
            created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM'
        )
        
        # ==================== JOURNAL ENTRIES ====================
        # Draft entry (empty)
        self.draft_entry_empty = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 15),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000001",
            status='DRAFT',
            currency=self.currency,
            narration='Draft empty entry'
        )
        
        # Draft entry (balanced)
        self.draft_entry_balanced = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 16),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000002",
            status='DRAFT',
            currency=self.currency,
            narration='Draft balanced entry'
        )
        
        # Draft entry (unbalanced)
        self.draft_entry_unbalanced = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 17),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000003",
            status='DRAFT',
            currency=self.currency,
            narration='Draft unbalanced entry'
        )
        
        # Submitted entry
        self.submitted_entry = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 18),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000004",
            status='SUBMITTED',
            currency=self.currency,
            narration='Submitted entry'
        )
        
        # Archived entry
        self.archived_entry = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 19),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000005",
            status='ARCHIVED',
            currency=self.currency,
            narration='Archived entry'
        )
        
        # ==================== JOURNAL LINES ====================
        # Lines for balanced entry
        self.line_balanced_1 = JournalLine.objects.create(
            entry=self.draft_entry_balanced,
            line_no=1,
            account=self.account1,
            cost_center=self.cost_center,
            description='Debit line',
            debit=Decimal('1000.00'),
            credit=Decimal('0.00')
        )
        
        self.line_balanced_2 = JournalLine.objects.create(
            entry=self.draft_entry_balanced,
            line_no=2,
            account=self.account2,
            cost_center=self.cost_center,
            description='Credit line',
            debit=Decimal('0.00'),
            credit=Decimal('1000.00')
        )
        
        # Lines for unbalanced entry
        self.line_unbalanced_1 = JournalLine.objects.create(
            entry=self.draft_entry_unbalanced,
            line_no=1,
            account=self.account1,
            cost_center=self.cost_center,
            description='Debit line',
            debit=Decimal('1000.00'),
            credit=Decimal('0.00')
        )
        
        self.line_unbalanced_2 = JournalLine.objects.create(
            entry=self.draft_entry_unbalanced,
            line_no=2,
            account=self.account2,
            cost_center=self.cost_center,
            description='Credit line',
            debit=Decimal('0.00'),
            credit=Decimal('500.00')
        )
        
        # Lines for submitted entry
        self.line_submitted_1 = JournalLine.objects.create(
            entry=self.submitted_entry,
            line_no=1,
            account=self.account1,
            cost_center=self.cost_center,
            description='Submitted debit',
            debit=Decimal('2000.00'),
            credit=Decimal('0.00')
        )
        
        self.line_submitted_2 = JournalLine.objects.create(
            entry=self.submitted_entry,
            line_no=2,
            account=self.account2,
            cost_center=self.cost_center,
            description='Submitted credit',
            debit=Decimal('0.00'),
            credit=Decimal('2000.00')
        )
        
        # ==================== MOCKS ====================
        self.company_patcher = patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company'
        )
        self.mock_get_company = self.company_patcher.start()
        # get_user_company() returns (user's company, companies the user may see).
        self.mock_get_company.return_value = self.mock_get_user_company
        
        # Mock UserHandler
        self.user_data_patcher = patch(
            'authentication.user_handler.UserHandler.prepare_user_data'
        )
        self.mock_user_data = self.user_data_patcher.start()
        self.mock_user_data.return_value = {
            'user_type': 'DJANGO_AUTH',
            'user_content_type': ContentType.objects.get_for_model(User),
            'user_id': str(self.user.id),
            'user_display_name': 'Test User'
        }
        
        # ==================== CLIENT ====================
        self.client.force_authenticate(user=self.user)
        self.url = '/api/accounting/journal-entry'
    
    def tearDown(self):
        """Cleanup"""
        self.auth_patcher.stop()
        self.company_patcher.stop()
        self.user_data_patcher.stop()
        super().tearDown()
    
    # ==================== FETCH TESTS ====================
    
    def _fetch(self, **params):
        # The list is scoped by an explicit company_id and comes back paginated.
        params.setdefault('company_id', str(self.company_01.id))
        return self.client.get(f'{self.url}/fetch-journal-entries/', params)

    def test_fetch_all_entries(self):
        """Test fetch all journal entries"""
        response = self._fetch()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 5)
        self.assertEqual(len(response.data['results']), 5)

    def test_fetch_entries_requires_company(self):
        """company_id is required"""
        response = self.client.get(f'{self.url}/fetch-journal-entries/')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_entries_filter_by_status_draft(self):
        """Test fetch entries filtered by DRAFT status"""
        response = self._fetch(status='DRAFT')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 3)  # 3 draft entries

        for entry in response.data['results']:
            self.assertEqual(entry['status'], 'DRAFT')

    def test_fetch_entries_filter_by_status_submitted(self):
        """Test fetch entries filtered by SUBMITTED status"""
        response = self._fetch(status='SUBMITTED')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['status'], 'SUBMITTED')

    def test_fetch_entries_filter_by_status_archived(self):
        """Test fetch entries filtered by ARCHIVED status"""
        response = self._fetch(status='ARCHIVED')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['status'], 'ARCHIVED')
    
    
    # ==================== CREATE TESTS ====================
    
    def test_create_draft_entry(self):
        """Test create draft entry with sequence"""
        payload = {
            'journal': str(self.journal.id),
            'date': '2024-01-20',  # inside the open fiscal period
            'narration': 'New test entry',
            'reference': 'REF001'
        }

        response = self.client.post(
            f'{self.url}/create-journal-entry/',
            payload,
            format='json'
        )

        # The endpoint answers with the new id only; read the rest back.
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        entry = JournalEntry.objects.get(pk=response.data['id'])
        self.assertEqual(entry.status, 'DRAFT')
        self.assertTrue(entry.doc_no)
        self.assertEqual(entry.narration, 'New test entry')

    def test_create_entry_outside_open_period_fails(self):
        """A date with no open fiscal period is a 400, not a 500"""
        response = self.client.post(
            f'{self.url}/create-journal-entry/',
            {'journal': str(self.journal.id), 'date': '2030-01-20', 'narration': 'x'},
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_entry_sequence_increment(self):
        """Test sequential doc_no generation"""
        payload = {
            'journal': str(self.journal.id),
            'date': '2024-01-20',
            'narration': 'First new entry'
        }

        response1 = self.client.post(
            f'{self.url}/create-journal-entry/',
            payload,
            format='json'
        )

        payload['narration'] = 'Second new entry'
        response2 = self.client.post(
            f'{self.url}/create-journal-entry/',
            payload,
            format='json'
        )

        self.assertEqual(response1.status_code, status.HTTP_201_CREATED, response1.data)
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED, response2.data)
        doc1 = JournalEntry.objects.get(pk=response1.data['id']).doc_no
        doc2 = JournalEntry.objects.get(pk=response2.data['id']).doc_no
        num1 = int(doc1.split('-')[-1])
        num2 = int(doc2.split('-')[-1])
        self.assertEqual(num2, num1 + 1)
    
    # ==================== UPDATE TESTS ====================
    
    def test_update_draft_entry(self):
        """Test update draft entry"""
        response = self.client.patch(
            f'{self.url}/{self.draft_entry_empty.id}/update-journal-entry/',
            {'narration': 'Updated narration', 'reference': 'NEW-REF'},
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.draft_entry_empty.refresh_from_db()
        self.assertEqual(self.draft_entry_empty.narration, 'Updated narration')
        self.assertEqual(self.draft_entry_empty.reference, 'NEW-REF')
    
    def test_update_submitted_entry_fails(self):
        """Test cannot update submitted entry"""
        response = self.client.patch(
            f'{self.url}/{self.submitted_entry.id}/update-journal-entry/',
            {'narration': 'Should not update'},
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.submitted_entry.refresh_from_db()
        self.assertEqual(self.submitted_entry.narration, 'Submitted entry')

    # ==================== VOUCHER DATE NUMBERING ====================

    def _create(self, voucher_date, narration='Voucher date entry'):
        response = self.client.post(
            f'{self.url}/create-journal-entry/',
            {'journal': str(self.journal.id), 'date': voucher_date, 'narration': narration},
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return JournalEntry.objects.get(pk=response.data['id'])

    def test_create_numbers_in_the_voucher_date_month(self):
        """A backdated voucher is numbered in its voucher-date month, not today's"""
        entry = self._create('2024-02-10')
        self.assertEqual(entry.date, date(2024, 2, 10))
        self.assertEqual(entry.doc_no, 'GEN-2402-0001')
        self.assertEqual(self._create('2024-01-31').doc_no, 'GEN-2401-0001')
        self.assertEqual(self._create('2024-02-29').doc_no, 'GEN-2402-0002')

    def test_next_doc_no_preview_follows_the_voucher_date(self):
        response = self.client.get(
            f'{self.url}/get-next-journal-doc-no/',
            {'journal_pk': str(self.journal.id), 'tx_date': '2024-03-05'},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data, 'GEN-2403-0001')
        self.assertEqual(self._create('2024-03-05').doc_no, 'GEN-2403-0001')

    def test_moving_a_draft_to_another_month_renumbers_it_and_keeps_created_at(self):
        entry = self._create('2024-01-20')
        created_at = entry.created_at
        response = self.client.patch(
            f'{self.url}/{entry.id}/update-journal-entry/',
            {'date': '2024-03-05'},
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        entry.refresh_from_db()
        self.assertEqual(entry.doc_no, 'GEN-2403-0001')
        self.assertEqual(entry.created_at, created_at)  # audit timestamp is untouched

    def test_moving_a_draft_within_its_month_keeps_its_number(self):
        entry = self._create('2024-01-20')
        response = self.client.patch(
            f'{self.url}/{entry.id}/update-journal-entry/',
            {'date': '2024-01-28', 'narration': 'Same month'},
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        entry.refresh_from_db()
        self.assertEqual(entry.doc_no, 'GEN-2401-0001')
        self.assertEqual(self._create('2024-01-29').doc_no, 'GEN-2401-0002')  # nothing burned

    def test_export_pdf_renders_narration_with_markup_characters(self):
        """Narration moved into the PDF sub-header; '&' and '<' must not break the render"""
        entry = self._create('2024-02-10', narration='Rent & utilities <Feb>')
        response = self.client.get(f'{self.url}/{entry.id}/export-journal-entry/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_export_excel_returns_workbook(self):
        """Excel export returns a real xlsx that carries the voucher number and narration"""
        from io import BytesIO
        from openpyxl import load_workbook

        entry = self._create('2024-02-11', narration='Rent & utilities <Feb>')
        response = self.client.get(f'{self.url}/{entry.id}/excel-export-journal-entry/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        self.assertTrue(response.content.startswith(b'PK'))
        self.assertIn('.xlsx', response['Content-Disposition'])

        ws = load_workbook(BytesIO(response.content)).active
        values = {str(c.value) for row in ws.iter_rows() for c in row if c.value is not None}
        entry.refresh_from_db()
        self.assertIn(entry.doc_no, values)
        self.assertIn('Rent & utilities <Feb>', values)
        self.assertIn('TOTAL:', values)

    # ==================== ARCHIVE TESTS ====================
    
    def test_archive_draft_entry(self):
        """Test archive draft entry"""
        # Get current status
        original_status = self.draft_entry_empty.status
        self.assertEqual(original_status, 'DRAFT')
        
        response = self.client.patch(
            f'{self.url}/{self.draft_entry_empty.id}/archive-journal-entry/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.draft_entry_empty.refresh_from_db()
        self.assertEqual(self.draft_entry_empty.status, 'ARCHIVED')
    
    def test_archive_submitted_entry(self):
        """Test archive submitted entry"""
        # Create a new submitted entry for this test
        new_submitted = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 21),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000100",
            status='SUBMITTED',
            currency=self.currency
        )
        
        response = self.client.patch(
            f'{self.url}/{new_submitted.id}/archive-journal-entry/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        new_submitted.refresh_from_db()
        self.assertEqual(new_submitted.status, 'ARCHIVED')
    
    # ==================== FETCH LINES TESTS ====================
    
    def test_fetch_journal_lines_balanced(self):
        """Test fetch lines with balanced totals"""
        response = self.client.get(
            f'{self.url}/{self.draft_entry_balanced.id}/fetch-journal-lines/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['journal_lines']), 2)
        self.assertEqual(Decimal(str(response.data['total_debit'])), Decimal('1000'))
        self.assertEqual(Decimal(str(response.data['total_credit'])), Decimal('1000'))
        # self.assertTrue(response.data['is_balanced'])
    
    
    # ==================== ADD LINE TESTS ====================
    
    def test_add_journal_line_first_line(self):
        """Test add first line with auto line number"""
        payload = {
            'entry_id': str(self.draft_entry_empty.id),
            'account_id': str(self.account1.id),
            'cost_center_id': str(self.cost_center.id),
            'description': 'First line',
            'debit': '1500.00',
            'credit': '0.00'
        }
        
        response = self.client.post(
            f'{self.url}/add-journal-line/',
            payload,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['line_no'], 1)
        self.assertEqual(response.data['description'], 'First line')
    
    def test_add_journal_line_sequential(self):
        """Test add multiple lines with sequential numbering"""
        # Add to balanced entry (already has 2 lines)
        payload = {
            'entry_id': str(self.draft_entry_balanced.id),
            'account_id': str(self.account3.id),
            'cost_center_id': str(self.cost_center.id),
            'description': 'Third line',
            'debit': '500.00',
            'credit': '0.00'
        }
        
        response = self.client.post(
            f'{self.url}/add-journal-line/',
            payload,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['line_no'], 3)
    
    def test_add_line_to_submitted_entry_fails(self):
        """Test cannot add line to submitted entry"""
        payload = {
            'entry_id': str(self.submitted_entry.id),
            'account_id': str(self.account1.id),
            'cost_center_id': str(self.cost_center.id),
            'description': 'Should fail',
            'debit': '1000.00',
            'credit': '0.00'
        }
        
        response = self.client.post(
            f'{self.url}/add-journal-line/',
            payload,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    # ==================== UPDATE LINE TESTS ====================
    
    def test_update_journal_line(self):
        """Test update journal line"""
        response = self.client.patch(
            f'{self.url}/{self.line_balanced_1.id}/update-journal-line/',
            {
                'description': 'Updated description',
                'debit': '1500.00'
            },
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.line_balanced_1.refresh_from_db()
        self.assertEqual(self.line_balanced_1.description, 'Updated description')
        self.assertEqual(self.line_balanced_1.debit, Decimal('1500.00'))
    
    def test_update_line_in_submitted_entry_fails(self):
        """Test cannot update line in submitted entry"""
        response = self.client.patch(
            f'{self.url}/{self.line_submitted_1.id}/update-journal-line/',
            {'description': 'Should not update'},
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.line_submitted_1.refresh_from_db()
        self.assertEqual(self.line_submitted_1.description, 'Submitted debit')
    
    # ==================== DELETE LINE TESTS ====================
    
    
    def test_delete_line_from_submitted_entry_fails(self):
        """Test cannot delete line from submitted entry"""
        response = self.client.delete(
            f'{self.url}/{self.line_submitted_1.id}/delete-journal-line/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Verify line still exists
        self.assertTrue(JournalLine.objects.filter(id=self.line_submitted_1.id).exists())
    
    # ==================== SUBMIT TESTS ====================
    
    def test_submit_balanced_journal(self):
        """Test submit balanced journal entry"""
        # Use a fresh balanced entry
        balanced_entry = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal,
            date=date(2025, 1, 22),
            period=self.fiscal_period_01,
            doc_no="GEN-2025-000200",
            status='DRAFT',
            currency=self.currency
        )
        
        JournalLine.objects.create(
            entry=balanced_entry,
            line_no=1,
            account=self.account1,
            cost_center=self.cost_center,
            description='Debit',
            debit=Decimal('3000.00'),
            credit=Decimal('0.00')
        )
        
        JournalLine.objects.create(
            entry=balanced_entry,
            line_no=2,
            account=self.account2,
            cost_center=self.cost_center,
            description='Credit',
            debit=Decimal('0.00'),
            credit=Decimal('3000.00')
        )
        
        # Submitting hands the voucher to the company's approval chain.
        from system_manager.signatory_layer.models import ERPSignatoryEngine
        ERPSignatoryEngine.objects.create(
            company=self.company_01,
            task_content_type=ContentType.objects.get_for_model(JournalEntry),
            is_active=True,
        )
        with patch('system_manager.signatory_layer.erp_signatory_approval.utils.'
                   'ERPSignatoryApprovalUtils.create_approvals_for_task') as mock_approvals:
            response = self.client.post(
                f'{self.url}/{balanced_entry.id}/submit-journal-entry/'
            )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        mock_approvals.assert_called_once()
        balanced_entry.refresh_from_db()
        self.assertEqual(balanced_entry.status, 'SUBMITTED')

    def test_submit_with_a_paused_approval_chain_fails(self):
        """A paused signatory engine takes no new vouchers"""
        from system_manager.signatory_layer.models import ERPSignatoryEngine
        ERPSignatoryEngine.objects.create(
            company=self.company_01,
            task_content_type=ContentType.objects.get_for_model(JournalEntry),
            is_active=False,
        )
        with patch('system_manager.signatory_layer.erp_signatory_approval.utils.'
                   'ERPSignatoryApprovalUtils.create_approvals_for_task') as mock_approvals:
            response = self.client.post(
                f'{self.url}/{self.draft_entry_balanced.id}/submit-journal-entry/'
            )

        mock_approvals.assert_not_called()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.draft_entry_balanced.refresh_from_db()
        self.assertEqual(self.draft_entry_balanced.status, 'DRAFT')

    def test_submit_without_approval_chain_fails(self):
        """No signatory engine for vouchers: refused with a 400 and left in DRAFT"""
        response = self.client.post(
            f'{self.url}/{self.draft_entry_balanced.id}/submit-journal-entry/'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.draft_entry_balanced.refresh_from_db()
        self.assertEqual(self.draft_entry_balanced.status, 'DRAFT')
    
    def test_submit_unbalanced_journal_fails(self):
        """Test cannot submit unbalanced journal"""
        response = self.client.post(
            f'{self.url}/{self.draft_entry_unbalanced.id}/submit-journal-entry/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.draft_entry_unbalanced.refresh_from_db()
        self.assertEqual(self.draft_entry_unbalanced.status, 'DRAFT')
    
    
    
    # ==================== STATUS RESTRICTION TESTS ====================
    
    def test_status_restrictions_comprehensive(self):
        """Test all operations are blocked on submitted entries"""
        # Test 1: Cannot update entry
        response = self.client.patch(
            f'{self.url}/{self.submitted_entry.id}/update-journal-entry/',
            {'narration': 'Try to update'},
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test 2: Cannot add line
        response = self.client.post(
            f'{self.url}/add-journal-line/',
            {
                'entry_id': str(self.submitted_entry.id),
                'account_id': str(self.account1.id),
                'cost_center_id': str(self.cost_center.id),
                'description': 'Try to add',
                'debit': '100.00',
                'credit': '0.00'
            },
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test 3: Cannot update line
        response = self.client.patch(
            f'{self.url}/{self.line_submitted_1.id}/update-journal-line/',
            {'description': 'Try to update'},
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test 4: Cannot delete line
        response = self.client.delete(
            f'{self.url}/{self.line_submitted_1.id}/delete-journal-line/'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    # ==================== VALIDATION TESTS ====================
    
    def test_validation_negative_amounts(self):
        """Test validation rejects negative amounts"""
        payload = {
            'entry_id': str(self.draft_entry_empty.id),
            'account_id': str(self.account1.id),
            'cost_center_id': str(self.cost_center.id),
            'description': 'Negative test',
            'debit': '-100.00',
            'credit': '0.00'
        }
        
        response = self.client.post(
            f'{self.url}/add-journal-line/',
            payload,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_validation_both_debit_credit(self):
        """Test validation rejects non-zero debit and credit"""
        payload = {
            'entry_id': str(self.draft_entry_empty.id),
            'account_id': str(self.account1.id),
            'cost_center_id': str(self.cost_center.id),
            'description': 'Both non-zero',
            'debit': '100.00',
            'credit': '100.00'
        }
        
        response = self.client.post(
            f'{self.url}/add-journal-line/',
            payload,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


if __name__ == '__main__':
    import unittest
    unittest.main()