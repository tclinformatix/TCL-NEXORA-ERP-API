from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase

from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import ProjectType, Project, ProjectWorks
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.requisition_summary.models import (
    DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem, RequisitionSummaryHeader,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

SHEET_DATE = date(2026, 9, 15)


class SummaryFixture(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(reference_id="91", company_name="Sheet & Co", company_short_name="SCO")
        cls.other_company = CompanyModelSnapShot.objects.create(reference_id="92", company_name="Other Co", company_short_name="OCO")
        cls.location = LocationModelSnapshot.objects.create(reference_id="L1", location_name="Dhaka")
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-SUM-1", company_reference_id="91", employee_full_name="Sheet QS", employee_status="active",
        )
        cls.bag = UnitOfMeasure.objects.create(company=cls.company, name="Bag", symbol="bag")
        cls.ltr = UnitOfMeasure.objects.create(company=cls.company, name="Litre", symbol="ltr")
        category = ItemCategory.objects.create(company=cls.company, code="CAT-SUM", name="Materials")
        sub = ItemSubCategory.objects.create(category=category, name="Civil")
        cls.cement = Item.objects.create(company=cls.company, sku="SKU-CEM", sub_category=sub, name="Portland Cement",
                                         base_uom=cls.bag, purchase_uom=cls.bag, sale_uom=cls.bag)
        cls.diesel = Item.objects.create(company=cls.company, sku="SKU-DSL", sub_category=sub, name="Diesel",
                                         base_uom=cls.ltr, purchase_uom=cls.ltr, sale_uom=cls.ltr)
        cls.warehouse = Warehouse.objects.create(code="SUM-WH", name="Site Store")

        project_type = ProjectType.objects.create(company=cls.company, type_name="Construction")
        other_type = ProjectType.objects.create(company=cls.other_company, type_name="Construction")
        cls.project_a = Project.objects.create(project_code="PRJ-A", project_type=project_type, project_name="Alpha Tower",
                                               short_name="ALPHA", project_location=cls.location)
        cls.project_b = Project.objects.create(project_code="PRJ-B", project_type=project_type, project_name="Beta Bridge",
                                               short_name="BETA", project_location=cls.location)
        cls.project_other = Project.objects.create(project_code="PRJ-O", project_type=other_type, project_name="Other Site",
                                                   short_name="OTH", project_location=cls.location)
        cls.work_a = ProjectWorks.objects.create(project=cls.project_a, project_work_name="Slab")

    def setUp(self):
        cache.clear()
        self._req_counter = 0

    def make_line(self, project, item, qty, rate, remarks="", unit=None, total=None):
        self._req_counter += 1
        requisition = Requisition.objects.create(
            requisition_no=f"260915-{project.project_code}-{self._req_counter}", project=project,
            from_store=self.warehouse, to_store=self.warehouse,
            requested_by=self.employee, created_by=self.employee, requisition_status="SUBMITTED",
        )
        qty, rate = Decimal(qty), Decimal(rate)
        line = RequisitionLineItem(
            requisition=requisition, line_no=1, requisition_item=item,
            requisition_item_type="GENERAL_ITEMS", requisition_quantity=qty,
            unit=unit or item.base_uom, unit_price=rate,
            line_total=Decimal(total) if total is not None else qty * rate,
            requisition_remarks=remarks,
        )
        RequisitionLineItem.objects.bulk_create([line])  # skip clean(); the invariant isn't under test here
        return RequisitionLineItem.objects.get(requisition=requisition)

    def stage(self, project, line, header_type=RequisitionSummaryHeader.BOQ_ITEM, staged=None, paid="0", on=SHEET_DATE):
        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(date=on, project=project)
        staged = Decimal(staged) if staged is not None else line.requisition_quantity
        amount = (staged * line.unit_price) if staged != line.requisition_quantity else line.line_total
        item = DailyRequisitionSummaryLineItem.objects.create(
            summary_header=header, header_type=header_type, requisition_line=line,
            staged_quantity=staged, amount=amount, paid=Decimal(paid), due=amount - Decimal(paid),
        )
        totals = DailyRequisitionSummaryLineItem.objects.filter(summary_header=header)
        header.total_requisition_amount = sum(i.amount for i in totals)
        header.alread_paid_amount = sum(i.paid for i in totals)
        header.total_requisition_due_amount = sum(i.due for i in totals)
        header.save()
        return item
