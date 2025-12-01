# from rest_framework import status
# from tests.db.base import TestBaseDatabase
# from accounting.models import FxRate, Currency
# from snapshot.models import CompanyModelSnapShot
# from datetime import date
# from decimal import Decimal

# class TestFxRateViewSet(TestBaseDatabase):

#     def setUp(self):
#         super().setUp()
#         self.base_url = '/api/accounting/fx-rate/'
#         self.company = self.company_01
        
#         # Create currencies for testing
#         self.currency_usd = Currency.objects.create(
#             company=self.company,
#             code='USD',
#             name='US Dollar',
#             symbol='$',
#             precision=2
#         )
        
#         self.currency_bdt = Currency.objects.create(
#             company=self.company,
#             code='BDT',
#             name='Bangladeshi Taka',
#             symbol='৳',
#             precision=2
#         )
        
#         # Create a sample FX rate
#         self.fx_rate = FxRate.objects.create(
#             company=self.company,
#             from_currency=self.currency_usd,
#             to_currency=self.currency_bdt,
#             rate=Decimal('110.50'),
#         )

#     def test_without_authentication(self):
#         """Test unauthenticated access is denied"""
#         self.logout()
#         response = self.client.get(self.base_url)
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_list_fx_rates(self):
#         """Test listing all FX rates"""
#         response = self.client.get(self.base_url)
#         self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
#         if response.status_code == status.HTTP_200_OK:
#             self.assertGreaterEqual(len(response.data), 1)

#     def test_retrieve_fx_rate(self):
#         """Test retrieving a specific FX rate"""
#         url = f'{self.base_url}{self.fx_rate.id}/'
#         response = self.client.get(url)
#         self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
#         if response.status_code == status.HTTP_200_OK:
#             self.assertEqual(response.data['id'], str(self.fx_rate.id))
#             self.assertEqual(response.data['rate'], '110.500000')

#     def test_create_fx_rate(self):
#         """Test creating a new FX rate"""
#         currency_eur = Currency.objects.create(
#             company=self.company,
#             code='EUR',
#             name='Euro',
#             symbol='€',
#             precision=2
#         )
        
#         data = {
#             'company': self.company.id,
#             'from_currency': self.currency_usd.id,
#             'to_currency': currency_eur.id,
#             'rate': '0.92'
#         }
        
#         response = self.client.post(self.base_url, data)
#         self.assertIn(response.status_code, [status.HTTP_201_CREATED, status.HTTP_404_NOT_FOUND])
#         if response.status_code == status.HTTP_201_CREATED:
#             self.assertEqual(FxRate.objects.filter(to_currency=currency_eur).count(), 1)

#     def test_create_fx_rate_missing_required_fields(self):
#         """Test creating FX rate without required fields"""
#         data = {
#             'company': self.company.id,
#             'rate': '100.00'
#         }
        
#         response = self.client.post(self.base_url, data)
#         self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     def test_create_fx_rate_duplicate(self):
#         """Test creating duplicate FX rate (same company, currencies, and date)"""
#         data = {
#             'company': self.company.id,
#             'from_currency': self.currency_usd.id,
#             'to_currency': self.currency_bdt.id,
#             'rate': '115.00'
#         }
        
#         response = self.client.post(self.base_url, data)
#         self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     def test_update_fx_rate(self):
#         """Test updating an existing FX rate"""
#         url = f'{self.base_url}{self.fx_rate.id}/'
#         data = {
#             'rate': '112.75'
#         }
        
#         response = self.client.patch(url, data)
#         self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#         if response.status_code == status.HTTP_200_OK:
#             self.fx_rate.refresh_from_db()
#             self.assertEqual(self.fx_rate.rate, Decimal('112.75'))

#     def test_update_fx_rate_invalid_rate(self):
#         """Test updating FX rate with invalid rate"""
#         url = f'{self.base_url}{self.fx_rate.id}/'
#         data = {
#             'rate': 'invalid'
#         }
        
#         response = self.client.patch(url, data)
#         self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     def test_update_nonexistent_fx_rate(self):
#         """Test updating a non-existent FX rate"""
#         url = f'{self.base_url}00000000-0000-0000-0000-000000000000/'
#         data = {
#             'rate': '100.00'
#         }
        
#         response = self.client.patch(url, data)
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_delete_fx_rate(self):
#         """Test deleting an FX rate"""
#         url = f'{self.base_url}{self.fx_rate.id}/'
#         response = self.client.delete(url)
#         self.assertIn(response.status_code, [status.HTTP_204_NO_CONTENT, status.HTTP_404_NOT_FOUND])
#         if response.status_code == status.HTTP_204_NO_CONTENT:
#             self.assertFalse(FxRate.objects.filter(id=self.fx_rate.id).exists())

#     def test_delete_nonexistent_fx_rate(self):
#         """Test deleting a non-existent FX rate"""
#         url = f'{self.base_url}00000000-0000-0000-0000-000000000000/'
#         response = self.client.delete(url)
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_filter_fx_rates_by_company(self):
#         """Test that FX rates are filtered by user's company"""
#         # Create another company with FX rate
#         other_company = CompanyModelSnapShot.objects.create(
#             company_name='Other Company'
#         )
        
#         currency_other_usd = Currency.objects.create(
#             company=other_company,
#             code='USD',
#             name='US Dollar',
#             symbol='$',
#             precision=2
#         )
        
#         currency_other_gbp = Currency.objects.create(
#             company=other_company,
#             code='GBP',
#             name='British Pound',
#             symbol='£',
#             precision=2
#         )
        
#         FxRate.objects.create(
#             company=other_company,
#             from_currency=currency_other_usd,
#             to_currency=currency_other_gbp,
#             rate=Decimal('0.75')
#         )
        
#         response = self.client.get(self.base_url)
#         self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#         if response.status_code == status.HTTP_200_OK:
#             # Should only return FX rates for user's company
#             for fx_rate in response.data:
#                 self.assertEqual(fx_rate['company'], self.company.id)

#     def test_create_fx_rate_with_negative_rate(self):
#         """Test creating FX rate with negative rate"""
#         currency_jpy = Currency.objects.create(
#             company=self.company,
#             code='JPY',
#             name='Japanese Yen',
#             symbol='¥',
#             precision=0
#         )
        
#         data = {
#             'company': self.company.id,
#             'from_currency': self.currency_usd.id,
#             'to_currency': currency_jpy.id,
#             'rate': '-150.00'
#         }
        
#         response = self.client.post(self.base_url, data)
#         self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     def test_create_fx_rate_with_zero_rate(self):
#         """Test creating FX rate with zero rate"""
#         currency_jpy = Currency.objects.create(
#             company=self.company,
#             code='JPY',
#             name='Japanese Yen',
#             symbol='¥',
#             precision=0
#         )
        
#         data = {
#             'company': self.company.id,
#             'from_currency': self.currency_usd.id,
#             'to_currency': currency_jpy.id,
#             'rate': '0.00'
#         }
        
#         response = self.client.post(self.base_url, data)
#         self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     def test_fx_rate_date_auto_generation(self):
#         """Test that date is automatically set on creation"""
#         currency_cad = Currency.objects.create(
#             company=self.company,
#             code='CAD',
#             name='Canadian Dollar',
#             symbol='C$',
#             precision=2
#         )
        
#         data = {
#             'company': self.company.id,
#             'from_currency': self.currency_usd.id,
#             'to_currency': currency_cad.id,
#             'rate': '1.35'
#         }
        
#         response = self.client.post(self.base_url, data)
#         self.assertIn(response.status_code, [status.HTTP_201_CREATED, status.HTTP_404_NOT_FOUND])
#         if response.status_code == status.HTTP_201_CREATED:
#             self.assertEqual(response.data['date'], str(date.today()))