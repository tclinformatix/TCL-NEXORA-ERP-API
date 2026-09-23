from rest_framework import status
from accounting.models import Journal, Currency, JournalEntry, FiscalPeriod, CompanyAccountingConfig
from django.core.exceptions import ValidationError
from unittest.mock import patch
from tests.db.base import TestBaseDatabase


class JournalViewsetTests(TestBaseDatabase):
    """Test cases for Journal Viewset"""
    
    def setUp(self):
        super().setUp()
        self.mock_user_data['company_id'] = self.company_01.id
        self.mock_validate_token.return_value = self.mock_user_data
        
        # Create currencies for testing
        self.currency_01 = Currency.objects.create(
            company=self.company_01,
            code="BDT",
            name="Bangladeshi Taka",
            symbol="৳",
            precision=2
        )
        
        self.currency_02 = Currency.objects.create(
            company=self.company_02,
            code="USD",
            name="US Dollar",
            symbol="$",
            precision=2
        )
        
        # Create accounting configs (REQUIRED for create/update operations)
        self.config_01 = CompanyAccountingConfig.objects.create(
            company=self.company_01,
            currency=self.currency_01,
            coa_type='SINGLE'
        )
        
        self.config_02 = CompanyAccountingConfig.objects.create(
            company=self.company_02,
            currency=self.currency_02,
            coa_type='SINGLE'
        )
        self.company_patcher = patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company'
        )
        self.mock_get_company = self.company_patcher.start()
        # Stopped after each test: left running, it leaked into every suite that ran later.
        self.addCleanup(self.company_patcher.stop)
        # get_user_company() returns (own_company, allowed_companies).
        self.mock_get_company.return_value = (self.company_01, [self.company_01])
        
        # Create test journals
        self.journal_01 = Journal.objects.create(
            company=self.company_01,
            name="General Journal",
            category="GENERAL",
            default_currency=self.currency_01,
            sequence_prefix="GEN"
        )
        
        self.journal_02 = Journal.objects.create(
            company=self.company_01,
            name="Sales Journal",
            category="SALES",
            default_currency=self.currency_01,
            sequence_prefix="SAL"
        )
        
        # Journal for different company
        self.journal_03 = Journal.objects.create(
            company=self.company_02,
            name="Purchase Journal",
            category="PURCHASE",
            default_currency=self.currency_02,
            sequence_prefix="PUR"
        )
        
        # Base URL
        self.url_fetch = '/api/accounting/journal/fetch-journals/'
        self.url_create = '/api/accounting/journal/create-journal/'
        self.url_update = lambda pk: f'/api/accounting/journal/{pk}/update-journal/'
        self.url_delete = lambda pk: f'/api/accounting/journal/{pk}/delete-journal/'
    
    # ==================== FETCH JOURNALS TESTS ====================
    
    def test_fetch_journals_success(self):
        """Test fetching journals for authenticated user's company"""
        # The list is scoped by an explicit company_id and comes back paginated.
        response = self.client.get(self.url_fetch, {'company_id': str(self.company_01.id)})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 2)
        
        journal_ids = [str(j['id']) for j in results]
        self.assertIn(str(self.journal_01.id), journal_ids)
        self.assertIn(str(self.journal_02.id), journal_ids)
        # company_02's journal never leaks into company_01's list
        self.assertNotIn(str(self.journal_03.id), journal_ids)

    def test_fetch_journals_requires_company(self):
        """company_id is required"""
        response = self.client.get(self.url_fetch)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_journals_other_company_refused(self):
        """A company the user has no access to is refused"""
        response = self.client.get(self.url_fetch, {'company_id': str(self.company_02.id)})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_fetch_journals_unauthenticated(self):
        """Test fetching journals without authentication"""
        self.logout()
        response = self.client.get(self.url_fetch)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    # ==================== CREATE JOURNAL TESTS ====================
    
    def test_create_journal_success(self):
        """Test successful journal creation"""
        
        initial_count = Journal.objects.count()
        
        data = {
            'company': str(self.company_01.id),
            'name': 'Test Sales Journal',
            'category': 'SALES',
            'allow_manual': True,
            'default_currency': str(self.currency_01.id),
        }
        
        response = self.client.post(
            self.url_create,
            data=data,
            format='json'
        )
        
        # Debug output if fails
        if response.status_code != status.HTTP_201_CREATED:
            print(f"Status Code: {response.status_code}")
            print(f"Response Data: {response.data}")
        
        # Assertions
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Journal.objects.count(), initial_count + 1)
        
        # Check response structure
        self.assertIn('id', response.data)
        self.assertIn('code', response.data)
        self.assertIn('sequence_prefix', response.data)
        self.assertIn('name', response.data)
        self.assertIn('category', response.data)
        self.assertIn('default_currency', response.data)
        
        # Verify data correctness
        self.assertEqual(response.data['name'], 'Test Sales Journal')
        self.assertEqual(response.data['category'], 'SALES')
        self.assertEqual(response.data['allow_manual'], True)
        
        # Verify sequence_prefix is auto-generated correctly
        # For "Test Sales Journal" -> remove non-alphanumeric -> "TESTSALESJOURNAL" -> first 3 -> "TES"
        self.assertEqual(response.data['sequence_prefix'], 'TES')
        
        # Verify code is auto-generated and not empty
        self.assertIsNotNone(response.data['code'])
        self.assertTrue(len(response.data['code']) > 0)
        
        # Verify the journal is actually in database with correct values
        created_journal = Journal.objects.get(id=response.data['id'])
        self.assertEqual(created_journal.name, 'Test Sales Journal')
        self.assertEqual(created_journal.sequence_prefix, 'TES')
        self.assertEqual(created_journal.category, 'SALES')
        self.assertEqual(created_journal.allow_manual, True)
        
    def test_create_journal_invalid_company(self):
        """Test journal creation with non-existent company"""
        data = {
            'company': 99999,  # Non-existent company
            'name': 'Test Journal',
            'category': 'GENERAL',
            'default_currency': self.currency_01.id,
        }
        
        response = self.client.post(self.url_create, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        self.assertIn('You do not have access to this company', response.data['error'])
        
    
    def test_create_journal_unauthenticated(self):
        """Test journal creation without authentication"""
        self.logout()
        data = {
            'company': self.company_01.id,
            'name': 'Test Journal',
            'category': 'GENERAL',
            'default_currency': self.currency_01.id,
        }
        
        response = self.client.post(self.url_create, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    # ==================== UPDATE JOURNAL TESTS ====================
    
    def test_update_journal_success(self):
        """Test successful journal update with PUT (partial update)"""
        # Minimal update - only change what needs to be changed
        data = {
            'name': 'Updated General Journal'
        }

        response = self.client.put(
            self.url_update(self.journal_01.id),
            data,
            format='json'
        )

        if response.status_code != 200:
            print("Status code:", response.status_code)
            print("Response data:", response.data)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated General Journal')
        # self.assertEqual(response.data['allow_manual'], False)

        self.journal_01.refresh_from_db()
        self.assertEqual(self.journal_01.name, 'Updated General Journal')
        # self.assertEqual(self.journal_01.allow_manual, False) 
        
    def test_update_journal_not_found(self):
        """Test updating non-existent journal"""
        import uuid
        fake_id = uuid.uuid4()
        
        data = {
            'name': 'Updated Name'
        }
        
        response = self.client.put(
            self.url_update(fake_id),
            data,
            format='json'
        )
        
        # Out-of-scope and non-existent are answered identically ("Permission
        # Denied."), so the response cannot be used to probe which ids exist.
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_update_journal_unauthenticated(self):
        """Test updating journal without authentication"""
        self.logout()
        data = {
            'name': 'Updated Name'
        }
        
        response = self.client.put(
            self.url_update(self.journal_01.id),
            data,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    # ==================== DELETE JOURNAL TESTS ====================
    
    def test_delete_journal_success(self):
        """Test successful journal deletion"""
        journal_id = self.journal_02.id
        
        response = self.client.delete(self.url_delete(journal_id))
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('success', response.data)
        self.assertFalse(Journal.objects.filter(id=journal_id).exists())
    
    def test_delete_journal_with_entries(self):
        """Test deleting journal that has journal entries (ProtectedError)"""
        # Ensure fiscal period exists for the journal entry
        if not hasattr(self, 'fiscal_period_01'):
            # Create a fiscal period if it doesn't exist
            fiscal_period = FiscalPeriod.objects.create(
                company=self.company_01,
                name="2025 Q1",
                start_date="2025-01-01",
                end_date="2025-03-31",
                status="OPEN"
            )
            self.fiscal_period_01 = fiscal_period
        
        # Create a journal entry for this journal
        journal_entry = JournalEntry.objects.create(
            company=self.company_01,
            journal=self.journal_01,
            date="2025-01-15",
            period=self.fiscal_period_01,
            currency=self.currency_01,
            status='DRAFT'
        )
        
        response = self.client.delete(self.url_delete(self.journal_01.id))
        
        # A voucher type that still has entries is refused before the delete is attempted.
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('entries', response.data['error'].lower())
        
        # Verify journal still exists
        self.assertTrue(Journal.objects.filter(id=self.journal_01.id).exists())
    
    def test_delete_journal_not_found(self):
        """Test deleting non-existent journal"""
        import uuid
        fake_id = uuid.uuid4()
        
        response = self.client.delete(self.url_delete(fake_id))

        # Same as update: a scope check that fails closed answers 400 for both
        # "not yours" and "not there", rather than confirming non-existence.
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_delete_journal_unauthenticated(self):
        """Test deleting journal without authentication"""
        self.logout()
        response = self.client.delete(self.url_delete(self.journal_01.id))
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)