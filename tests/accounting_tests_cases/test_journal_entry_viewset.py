# """
# Minimal Test Cases for JournalEntryViewset
# All data setup in setUp method
# """

# from rest_framework.test import APITestCase
# from rest_framework import status
# from accounting.models import (
#     FiscalYear, FiscalPeriod, Journal, JournalSequence, 
#     JournalEntry, Currency, CompanyAccountingConfig,
#     JournalEntryDraftUpdateInfo
# )
# from snapshot.models import CompanyModelSnapShot
# from django.contrib.contenttypes.models import ContentType
# from unittest.mock import patch
# from datetime import date


# class TestJournalEntryViewset(APITestCase):
#     """Test JournalEntryViewset endpoints"""
    
#     def setUp(self):
#         """Setup all test data"""
#         # Mock authentication
#         self.patcher = patch('authentication.client.HRMAuthClient.validate_token')
#         self.mock_validate = self.patcher.start()
#         self.mock_validate.return_value = {'user_id': '123', 'company_id': '1'}
        
#         # Create company
#         self.company = CompanyModelSnapShot.objects.create(
#             reference_id="1",
#             company_name="Test Company"
#         )
        
#         # Create currency
#         self.currency = Currency.objects.create(
#             company=self.company,
#             code="BDT",
#             name="Taka",
#             symbol="৳",
#             precision=2
#         )
        
#         # Create accounting config
#         self.config = CompanyAccountingConfig.objects.create(
#             company=self.company,
#             currency=self.currency,
#             coa_type='SINGLE'
#         )
        
#         # Create fiscal year
#         self.fiscal_year = FiscalYear.objects.create(
#             company=self.company,
#             start_date=date(2024, 7, 1),
#             end_date=date(2025, 6, 30),
#             is_active=True
#         )
        
#         # Create fiscal period
#         self.fiscal_period = FiscalPeriod.objects.create(
#             fiscal_year=self.fiscal_year,
#             name='Q1',
#             start_date=date(2025, 1, 1),
#             end_date=date(2025, 3, 31),
#             status="OPEN"
#         )
        
#         # Create journal
#         self.journal = Journal.objects.create(
#             company=self.company,
#             code="GEN",
#             name="General Journal",
#             category="GENERAL",
#             sequence_prefix="GEN",
#             default_currency=self.currency
#         )
        
#         # Set credentials
#         self.client.credentials(HTTP_AUTHORIZATION='Bearer token')
        
#         # Base URL
#         self.url = '/api/accounting/journal-entry'
    
#     def tearDown(self):
#         """Cleanup"""
#         self.patcher.stop()
    
#     def test_get_next_journal_doc_no(self):
#         """Test get next document number"""
#         response = self.client.get(
#             f'{self.url}/get-next-journal-doc-no/',
#             {'journal_pk': str(self.journal.id), 'tx_date': '2025-01-15'}
#         )
        
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('GEN-2025-000001', response.data)
    
#     def test_fetch_entries(self):
#         """Test fetch journal entries"""
#         # Create test entries
#         JournalEntry.objects.create(
#             company=self.company,
#             journal=self.journal,
#             date=date(2025, 1, 15),
#             period=self.fiscal_period,
#             doc_no="GEN-2025-000001",
#             status='DRAFT',
#             currency=self.currency
#         )
        
#         JournalEntry.objects.create(
#             company=self.company,
#             journal=self.journal,
#             date=date(2025, 1, 20),
#             period=self.fiscal_period,
#             doc_no="GEN-2025-000002",
#             status='POSTED',
#             currency=self.currency
#         )
        
#         # Test fetch all
#         response = self.client.get(f'{self.url}/fetch-entries/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(len(response.data), 2)
        
#         # Test filter by status
#         response = self.client.get(f'{self.url}/fetch-entries/', {'status': 'DRAFT'})
#         self.assertEqual(len(response.data), 1)
#         self.assertEqual(response.data[0]['status'], 'DRAFT')
    
#     @patch('authentication.user_handler.UserHandler.prepare_user_data')
#     def test_create_draft_entry(self, mock_user):
#         """Test create draft journal entry"""
#         mock_user.return_value = {
#             'user_type': 'DJANGO_AUTH',
#             'user_content_type': ContentType.objects.get_for_model(CompanyModelSnapShot).id,
#             'user_id': '123',
#             'user_display_name': 'Test User'
#         }
        
#         payload = {
#             'journal': str(self.journal.id),
#             'date': '2025-01-15',
#             'narration': 'Test entry',
#             'reference': 'REF001'
#         }
        
#         response = self.client.post(
#             f'{self.url}/create-journal-entry/',
#             payload,
#             format='json'
#         )
        
#         # Assert
#         self.assertEqual(response.status_code, status.HTTP_201_CREATED)
#         self.assertEqual(response.data['status'], 'DRAFT')
#         self.assertIsNotNone(response.data['doc_no'])
#         self.assertRegex(response.data['doc_no'], r'^GEN-2025-\d{6}$')
        
#         # Verify database
#         entry = JournalEntry.objects.get(id=response.data['id'])
#         self.assertEqual(entry.status, 'DRAFT')
        
#         # Verify draft info created
#         self.assertTrue(
#             JournalEntryDraftUpdateInfo.objects.filter(journal_entry=entry).exists()
#         )
        
#         # Test sequence increment
#         payload['narration'] = 'Second entry'
#         response2 = self.client.post(f'{self.url}/create-journal-entry/', payload, format='json')
        
#         num1 = int(response.data['doc_no'].split('-')[-1])
#         num2 = int(response2.data['doc_no'].split('-')[-1])
#         self.assertEqual(num2, num1 + 1)


# if __name__ == '__main__':
#     import unittest
#     unittest.main()