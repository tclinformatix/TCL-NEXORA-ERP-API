import uuid
from datetime import date, timedelta
from django.test import TestCase
from accounting.models import FiscalYear, FiscalPeriod
from snapshot.models import CompanyModelSnapShot

class FiscalPeriodAPITest(TestCase):
    """Test FiscalPeriod CRUD and validations"""

    def setUp(self):
        # Create a company snapshot
        self.company = CompanyModelSnapShot.objects.create(
            id=uuid.uuid4(),
            company_name="Test Company"
        )

        # Create an active fiscal year
        self.fy = FiscalYear.objects.create(
            company=self.company,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            is_active=True
        )

    def test_create_fiscal_period_success(self):
        """Successfully create a fiscal period within fiscal year"""
        fp = FiscalPeriod.objects.create(
            fiscal_year=self.fy,
            name="FP Jan",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 31),
            status='OPEN'
        )
        self.assertEqual(fp.fiscal_year, self.fy)
        self.assertEqual(fp.name, "FP Jan")
        self.assertEqual(fp.status, 'OPEN')

    def test_create_period_outside_fiscal_year_fail(self):
        """Creating a period outside fiscal year should fail"""
        with self.assertRaises(Exception) as context:
            FiscalPeriod.objects.create(
                fiscal_year=self.fy,
                name="FP Invalid",
                start_date=date(2025, 12, 1),
                end_date=date(2025, 12, 31),
                status='OPEN'
            )
        self.assertIn("Start date must be within the fiscal year", str(context.exception))

    def test_overlapping_period_fail(self):
        """Overlapping periods within same fiscal year should fail"""
        FiscalPeriod.objects.create(
            fiscal_year=self.fy,
            name="FP Feb",
            start_date=date(2026, 2, 1),
            end_date=date(2026, 2, 28),
            status='OPEN'
        )
        with self.assertRaises(Exception) as context:
            FiscalPeriod.objects.create(
                fiscal_year=self.fy,
                name="FP Feb Overlap",
                start_date=date(2026, 2, 15),
                end_date=date(2026, 3, 15),
                status='OPEN'
            )
        self.assertIn("overlaps with another fiscal period", str(context.exception))

    def test_find_for_date_success(self):
        """find_for_date returns correct fiscal period"""
        fp = FiscalPeriod.objects.create(
            fiscal_year=self.fy,
            name="FP Mar",
            start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 31),
            status='OPEN'
        )
        found = FiscalPeriod.find_for_date(company=self.company, on_date=date(2026, 3, 15))
        self.assertEqual(found.id, fp.id)

    def test_find_for_date_no_open_fail(self):
        """find_for_date should fail if no open period found"""
        FiscalPeriod.objects.create(
            fiscal_year=self.fy,
            name="FP Apr",
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 30),
            status='CLOSED'
        )
        with self.assertRaises(Exception) as context:
            FiscalPeriod.find_for_date(company=self.company, on_date=date(2026, 4, 15))
        self.assertIn("No fiscal period found", str(context.exception))

    def test_update_fiscal_period(self):
        """Updating a fiscal period should succeed"""
        fp = FiscalPeriod.objects.create(
            fiscal_year=self.fy,
            name="FP May",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 31),
            status='OPEN'
        )
        fp.status = 'CLOSED'
        fp.save()
        self.assertEqual(FiscalPeriod.objects.get(id=fp.id).status, 'CLOSED')

    def test_delete_fiscal_period(self):
        """Deleting a fiscal period should succeed"""
        fp = FiscalPeriod.objects.create(
            fiscal_year=self.fy,
            name="FP Jun",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 30),
            status='OPEN'
        )
        fp_id = fp.id
        fp.delete()
        with self.assertRaises(FiscalPeriod.DoesNotExist):
            FiscalPeriod.objects.get(id=fp_id)