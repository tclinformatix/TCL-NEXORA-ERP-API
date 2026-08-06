"""
Integration coverage for the project_management bulk upload specs: work_type,
work_breakdown, project_type, project, project_work, boq_header, boq_item (with
its Budget Header + Version 1 side effect), budget_item (update + revision
modes) and project_master (the sectioned "everything in one file" spec).

Exercises each spec's `validate_row` / `commit_row` (or `commit_document[_sections]`)
directly against a `SpecContext` built from a real `BulkUploadJob`, rather than
round-tripping through a generated file — the generic xlsx/csv/json engine path
is already covered by `bulk_operations/tests/`. This is what actually exercises
the domain logic these specs add: the auto-created Budget Header, the two
budget-item modes, and the master template's cross-sheet linking.
"""
from decimal import Decimal

from django.test import TestCase

from bulk_operations.constants import BulkJobKind, BulkJobStatus, UploadFormat
from bulk_operations.jobs import build_context
from bulk_operations.models import BulkUploadJob
from bulk_operations.spec import RowErrors

from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from project_management.boq_management.bulk_upload.specs.boq_header import boq_header_bulk_spec
from project_management.boq_management.bulk_upload.specs.boq_item import boq_item_bulk_spec
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.budgeting_and_estimation.bulk_upload.specs.budget_item import (
    budget_item_bulk_spec,
)
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader,
    BOQBudgetingLine,
    BOQBudgetVersion,
)
from project_management.bulk_upload.specs.project import project_bulk_spec
from project_management.bulk_upload.specs.project_master import project_master_bulk_spec
from project_management.bulk_upload.specs.project_type import project_type_bulk_spec
from project_management.bulk_upload.specs.project_work import project_work_bulk_spec
from project_management.bulk_upload.specs.work_breakdown import work_breakdown_bulk_spec
from project_management.bulk_upload.specs.work_type import work_type_bulk_spec
from project_management.models import Project, ProjectType, ProjectWorks, WorkBreakdown, WorkType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

from bulk_operations.spec import SpecContext
from bulk_operations.templates_engine import build_template


class BulkSpecTestCase(TestCase):
    """Shared fixtures: one company, project, item and UoM every spec test needs."""

    def setUp(self):
        self.company = CompanyModelSnapShot.objects.create(
            reference_id='1', company_name='Test Co',
        )
        self.location = LocationModelSnapshot.objects.create(
            reference_id='1', company_reference_id='1', company_name='Test Co',
            location_name='HQ', location_code='HQ',
        )
        self.employee = EmployeeModelSnapshot.objects.create(
            employee_id='EMP-1', employee_full_name='Alice', employee_status='active',
            company_reference_id='1',
        )
        self.project_type = ProjectType.objects.create(
            company=self.company, type_name='Infrastructure',
        )
        self.project = Project.objects.create(
            project_name='Test Project', short_name='TP',
            project_type=self.project_type, project_location=self.location,
        )
        self.uom = UnitOfMeasure.objects.create(company=self.company, symbol='KG', name='Kilogram')
        self.category = ItemCategory.objects.create(
            company=self.company, code='IC-1', name='Materials',
        )
        self.subcategory = ItemSubCategory.objects.create(
            category=self.category, code='IC-1-1', name='Steel',
        )
        self.item = Item.objects.create(
            company=self.company, sub_category=self.subcategory, name='Rebar 10mm',
            sku='SKU-1', base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom,
            is_stock_item=True,
        )

    def make_ctx(self, spec, **params):
        job = BulkUploadJob.objects.create(
            feature=spec.feature, spec_key=spec.key, kind=BulkJobKind.UPLOAD,
            upload_format=UploadFormat.XLSX, company=self.company,
            status=BulkJobStatus.QUEUED, params=params, created_by=self.employee,
        )
        return build_context(job)


class WorkTypeSpecTests(BulkSpecTestCase):
    def test_commit_creates_work_type(self):
        ctx = self.make_ctx(work_type_bulk_spec)
        row = {'project_code': self.project.project_code, 'work_type': 'Civil Works'}
        instance, label = work_type_bulk_spec.commit_row(ctx, row)
        self.assertEqual(instance.work_type, 'Civil Works')
        self.assertEqual(instance.project_id, self.project.pk)
        self.assertEqual(instance.company_id, self.company.pk)

    def test_validate_flags_unknown_project(self):
        ctx = self.make_ctx(work_type_bulk_spec)
        errors = RowErrors()
        work_type_bulk_spec.validate_row(ctx, {'project_code': 'NOPE', 'work_type': 'X'}, errors)
        self.assertTrue(errors)


class WorkBreakdownSpecTests(BulkSpecTestCase):
    def setUp(self):
        super().setUp()
        self.work_type = WorkType.objects.create(
            company=self.company, project=self.project, work_type='Civil Works',
        )

    def test_commit_creates_work_breakdown_with_generated_code(self):
        ctx = self.make_ctx(work_breakdown_bulk_spec, project_code=self.project.project_code)
        row = {'work_type_code': str(self.work_type.pk), 'name': 'Excavation'}
        instance, label = work_breakdown_bulk_spec.commit_row(ctx, row)
        self.assertEqual(instance.name, 'Excavation')
        self.assertTrue(instance.code.startswith('WBD-'))

    def test_parent_from_different_work_type_is_rejected(self):
        other_work_type = WorkType.objects.create(
            company=self.company, project=self.project, work_type='MEP',
        )
        parent = WorkBreakdown.objects.create(work_type=other_work_type, name='Ducting')
        ctx = self.make_ctx(work_breakdown_bulk_spec, project_code=self.project.project_code)
        errors = RowErrors()
        row = {
            'work_type_code': str(self.work_type.pk), 'name': 'Sub-item',
            'parent_code': parent.code,
        }
        work_breakdown_bulk_spec.validate_row(ctx, row, errors)
        self.assertTrue(errors)


class ProjectTypeSpecTests(BulkSpecTestCase):
    def test_commit_creates_project_type(self):
        ctx = self.make_ctx(project_type_bulk_spec)
        instance, label = project_type_bulk_spec.commit_row(ctx, {'type_name': 'Renovation'})
        self.assertEqual(instance.type_name, 'Renovation')
        self.assertEqual(instance.company_id, self.company.pk)


class ProjectSpecTests(BulkSpecTestCase):
    def test_commit_creates_project_with_generated_code(self):
        ctx = self.make_ctx(project_bulk_spec)
        row = {
            'project_name': 'New Bridge', 'short_name': 'BRG',
            'project_type_code': str(self.project_type.pk),
        }
        instance, label = project_bulk_spec.commit_row(ctx, row)
        self.assertEqual(instance.project_name, 'New Bridge')
        self.assertTrue(instance.project_code)
        self.assertNotIn('--', instance.project_code)


class ProjectWorkSpecTests(BulkSpecTestCase):
    def test_commit_creates_project_work(self):
        ctx = self.make_ctx(project_work_bulk_spec, project_code=self.project.project_code)
        row = {'project_code': self.project.project_code, 'project_work_name': 'Foundation'}
        instance, label = project_work_bulk_spec.commit_row(ctx, row)
        self.assertEqual(instance.project_work_name, 'Foundation')
        self.assertEqual(instance.project_id, self.project.pk)
        self.assertEqual(instance.project_work_status, 'pending')


class BOQHeaderSpecTests(BulkSpecTestCase):
    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )

    def test_commit_creates_boq_header(self):
        ctx = self.make_ctx(boq_header_bulk_spec, project_code=self.project.project_code)
        row = {
            'project_code': self.project.project_code,
            'project_work_id': self.work.pk, 'title': 'Foundation BOQ',
        }
        instance, label = boq_header_bulk_spec.commit_row(ctx, row)
        self.assertEqual(instance.title, 'Foundation BOQ')
        self.assertEqual(instance.project_work_id, self.work.pk)

    def test_second_header_for_same_work_is_rejected(self):
        BOQHeader.objects.create(project=self.project, project_work=self.work, title='Existing')
        ctx = self.make_ctx(boq_header_bulk_spec, project_code=self.project.project_code)
        errors = RowErrors()
        row = {
            'project_code': self.project.project_code,
            'project_work_id': self.work.pk, 'title': 'Duplicate',
        }
        boq_header_bulk_spec.validate_row(ctx, row, errors)
        self.assertTrue(errors)
        self.assertIn('already has a', errors[0]['message'])


class BOQItemSpecTests(BulkSpecTestCase):
    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )
        self.boq_header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Foundation BOQ',
        )

    def test_commit_creates_item_and_auto_creates_budget_header_and_version_1(self):
        ctx = self.make_ctx(boq_item_bulk_spec, boq_header_id=str(self.boq_header.pk))
        row = {
            'boq_header_code': self.boq_header.code,
            'reference_to_client_BOQ': 'CL-001',
            'item_name': 'Excavation', 'description': 'Bulk excavation',
            'unit_code': self.uom.symbol, 'quantity': Decimal('100'), 'rate': Decimal('50'),
        }
        instance, label = boq_item_bulk_spec.commit_row(ctx, row)
        self.assertEqual(instance.estimated_cost, Decimal('5000.000'))

        budget_header = BOQBudgetingHeader.objects.get(boq_header_line=instance)
        self.assertEqual(budget_header.status, 'draft')
        version = BOQBudgetVersion.objects.get(budget_header=budget_header)
        self.assertEqual(version.version_no, 1)
        self.assertEqual(version.created_by_id, self.employee.pk)

    def test_estimated_cost_mismatch_is_rejected(self):
        ctx = self.make_ctx(boq_item_bulk_spec, boq_header_id=str(self.boq_header.pk))
        errors = RowErrors()
        row = {
            'boq_header_code': self.boq_header.code,
            'reference_to_client_BOQ': 'CL-002',
            'item_name': 'Backfill', 'description': 'Backfill work',
            'unit_code': self.uom.symbol, 'quantity': Decimal('10'), 'rate': Decimal('10'),
            'estimated_cost': Decimal('999'),
        }
        boq_item_bulk_spec.validate_row(ctx, row, errors)
        self.assertTrue(errors)

    def test_fractional_quantity_is_allowed(self):
        """Phase 0 fix #2 — quantity only has to be > 0, not >= 1."""
        ctx = self.make_ctx(boq_item_bulk_spec, boq_header_id=str(self.boq_header.pk))
        errors = RowErrors()
        row = {
            'boq_header_code': self.boq_header.code,
            'reference_to_client_BOQ': 'CL-003',
            'item_name': 'Concrete', 'description': 'Concrete pour',
            'unit_code': self.uom.symbol, 'quantity': Decimal('0.5'), 'rate': Decimal('10'),
        }
        boq_item_bulk_spec.validate_row(ctx, row, errors)
        self.assertFalse(errors)


class BudgetItemSpecTests(BulkSpecTestCase):
    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )
        self.boq_header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Foundation BOQ',
        )
        self.boq_item = BOQHeaderLineItem.objects.create(
            boq_header=self.boq_header, reference_to_client_BOQ='CL-001',
            item_name='Excavation', description='Bulk excavation',
            unit=self.uom, quantity=Decimal('100'), rate=Decimal('50'),
            estimated_cost=Decimal('5000'),
        )
        self.budget_header = BOQBudgetingHeader.objects.create(
            title='Excavation', boq_header_line=self.boq_item, created_by=self.employee,
        )
        self.version_1 = BOQBudgetVersion.objects.create(
            budget_header=self.budget_header, version_no=1, created_by=self.employee,
        )
        self.item_2 = Item.objects.create(
            company=self.company, sub_category=self.subcategory, name='Cement bag',
            sku='SKU-2', base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom,
            is_stock_item=True,
        )

    def test_update_mode_creates_and_updates_lines(self):
        # Seed one existing line, then upload a file that updates it and adds a
        # second — matched by boq_item, the only identity the sheet carries.
        existing = BOQBudgetingLine.objects.create(
            boq_budgeting_header=self.budget_header, version_id=self.version_1,
            boq_item=self.item, planned_quantity=Decimal('10'), unit=self.uom,
            planned_rate=Decimal('100'), planned_cost=Decimal('1000'),
            consumption=Decimal('0'), boq_item_type='raw_material',
        )

        ctx = self.make_ctx(
            budget_item_bulk_spec, budget_header_id=str(self.budget_header.pk), mode='update',
        )
        rows = [
            {
                'boq_item_sku': self.item.sku, 'boq_item_type': 'raw_material',
                'planned_quantity': Decimal('20'), 'unit_code': self.uom.symbol,
                'planned_rate': Decimal('100'),
            },
            {
                'boq_item_sku': self.item_2.sku, 'boq_item_type': 'raw_material',
                'planned_quantity': Decimal('5'), 'unit_code': self.uom.symbol,
                'planned_rate': Decimal('50'),
            },
        ]
        version, label = budget_item_bulk_spec.commit_document(ctx, 'DOC', rows)
        self.assertEqual(version.pk, self.version_1.pk)

        existing.refresh_from_db()
        self.assertEqual(existing.planned_quantity, Decimal('20.000'))
        self.assertEqual(existing.planned_cost, Decimal('2000.000'))
        self.assertEqual(
            BOQBudgetingLine.objects.filter(version_id=self.version_1).count(), 2,
        )

    def test_update_mode_requires_draft_header(self):
        self.budget_header.status = 'approved'
        self.budget_header.save(update_fields=['status'])
        ctx = self.make_ctx(
            budget_item_bulk_spec, budget_header_id=str(self.budget_header.pk), mode='update',
        )
        errors = RowErrors()
        row = {
            'boq_item_sku': self.item.sku, 'boq_item_type': 'raw_material',
            'planned_quantity': Decimal('1'), 'unit_code': self.uom.symbol,
            'planned_rate': Decimal('1'),
        }
        budget_item_bulk_spec.validate_row(ctx, row, errors)
        self.assertTrue(errors)

    def test_revision_mode_supersedes_and_copies_then_applies(self):
        BOQBudgetingLine.objects.create(
            boq_budgeting_header=self.budget_header, version_id=self.version_1,
            boq_item=self.item, planned_quantity=Decimal('10'), unit=self.uom,
            planned_rate=Decimal('100'), planned_cost=Decimal('1000'),
            consumption=Decimal('0'), boq_item_type='raw_material',
        )
        self.version_1.version_status = 'approved'
        self.version_1.save(update_fields=['version_status'])
        self.budget_header.status = 'approved'
        self.budget_header.save(update_fields=['status'])

        ctx = self.make_ctx(
            budget_item_bulk_spec, budget_header_id=str(self.budget_header.pk), mode='revision',
        )
        rows = [
            {
                'boq_item_sku': self.item.sku, 'boq_item_type': 'raw_material',
                'planned_quantity': Decimal('30'), 'unit_code': self.uom.symbol,
                'planned_rate': Decimal('100'),
            },
        ]
        version, label = budget_item_bulk_spec.commit_document(ctx, 'DOC', rows)

        self.version_1.refresh_from_db()
        self.assertEqual(self.version_1.version_status, 'superseded')
        self.budget_header.refresh_from_db()
        self.assertEqual(self.budget_header.status, 'draft')

        self.assertEqual(version.version_no, 2)
        self.assertEqual(version.version_status, 'draft')
        line = BOQBudgetingLine.objects.get(version_id=version, boq_item=self.item)
        self.assertEqual(line.planned_quantity, Decimal('30.000'))
        # Original version's line is untouched.
        original_line = BOQBudgetingLine.objects.get(version_id=self.version_1, boq_item=self.item)
        self.assertEqual(original_line.planned_quantity, Decimal('10.000'))

    def test_revision_mode_requires_approved_header(self):
        ctx = self.make_ctx(
            budget_item_bulk_spec, budget_header_id=str(self.budget_header.pk), mode='revision',
        )
        errors = RowErrors()
        row = {
            'boq_item_sku': self.item.sku, 'boq_item_type': 'raw_material',
            'planned_quantity': Decimal('1'), 'unit_code': self.uom.symbol,
            'planned_rate': Decimal('1'),
        }
        budget_item_bulk_spec.validate_row(ctx, row, errors)
        self.assertTrue(errors)


class ProjectMasterSpecTests(BulkSpecTestCase):
    def test_commit_document_sections_creates_full_chain(self):
        ctx = self.make_ctx(project_master_bulk_spec, project_code=self.project.project_code)
        rows_by_section = {
            'works': [{
                'work_key': 'W1', 'work_name': 'Foundation', 'status': 'pending',
            }],
            'boq_items': [{
                'work_key': 'W1', 'item_ref': 'I1',
                'reference_to_client_BOQ': 'CL-001',
                'item_name': 'Excavation', 'description': 'Bulk excavation',
                'unit_code': self.uom.symbol, 'quantity': Decimal('100'), 'rate': Decimal('50'),
            }],
            'budget_items': [{
                'work_key': 'W1', 'item_ref': 'I1', 'boq_item_sku': self.item.sku,
                'boq_item_type': 'raw_material', 'planned_quantity': Decimal('20'),
                'unit_code': self.uom.symbol, 'planned_rate': Decimal('400'),
            }],
        }
        project_work, label = project_master_bulk_spec.commit_document_sections(
            ctx, 'W1', rows_by_section,
        )

        self.assertEqual(project_work.project_work_name, 'Foundation')
        boq_header = BOQHeader.objects.get(project_work=project_work)
        boq_item = BOQHeaderLineItem.objects.get(boq_header=boq_header)
        self.assertEqual(boq_item.estimated_cost, Decimal('5000.000'))

        budget_header = BOQBudgetingHeader.objects.get(boq_header_line=boq_item)
        version = BOQBudgetVersion.objects.get(budget_header=budget_header)
        self.assertEqual(version.version_no, 1)
        budget_line = BOQBudgetingLine.objects.get(boq_budgeting_header=budget_header)
        self.assertEqual(budget_line.planned_cost, Decimal('8000.000'))

    def test_cross_validate_flags_unknown_work_key_and_item_ref(self):
        ctx = self.make_ctx(project_master_bulk_spec, project_code=self.project.project_code)
        works_errors = RowErrors()
        boq_errors = RowErrors()
        budget_errors = RowErrors()
        rows_by_section = {
            'works': [(1, {'work_key': 'W1'}, works_errors)],
            'boq_items': [(2, {'work_key': 'MISSING', 'item_ref': 'I1'}, boq_errors)],
            'budget_items': [(3, {'work_key': 'W1', 'item_ref': 'MISSING'}, budget_errors)],
        }
        project_master_bulk_spec.cross_validate_sections(ctx, rows_by_section)
        self.assertTrue(boq_errors)
        self.assertTrue(budget_errors)


class TemplateGenerationSmokeTests(BulkSpecTestCase):
    """
    Every real spec's template must actually build, in all three formats —
    including the sectioned master spec's cross-sheet dynamic dropdowns and
    every flat spec's dependent dropdowns. `bulk_operations/tests/` proves the
    engine works generically; this proves these specific column/reference
    declarations don't blow it up.
    """

    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )
        self.boq_header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Foundation BOQ',
        )
        self.boq_item = BOQHeaderLineItem.objects.create(
            boq_header=self.boq_header, reference_to_client_BOQ='CL-001',
            item_name='Excavation', description='Bulk excavation',
            unit=self.uom, quantity=Decimal('100'), rate=Decimal('50'),
            estimated_cost=Decimal('5000'),
        )
        self.budget_header = BOQBudgetingHeader.objects.create(
            title='Excavation', boq_header_line=self.boq_item, created_by=self.employee,
        )
        BOQBudgetVersion.objects.create(
            budget_header=self.budget_header, version_no=1, created_by=self.employee,
        )

    def _ctx(self, **params):
        return SpecContext(company=self.company, employee=self.employee, params=params)

    def _assert_all_formats_build(self, spec, ctx):
        for fmt in (UploadFormat.XLSX, UploadFormat.CSV, UploadFormat.JSON):
            payload, extension = build_template(spec, ctx, fmt)
            self.assertTrue(payload, f'{spec.key} produced no bytes for {fmt.value}')
            self.assertIn(extension, ('xlsx', 'zip', 'json'))

    def test_work_type_template(self):
        self._assert_all_formats_build(work_type_bulk_spec, self._ctx())

    def test_work_breakdown_template(self):
        WorkType.objects.create(company=self.company, project=self.project, work_type='Civil')
        self._assert_all_formats_build(
            work_breakdown_bulk_spec, self._ctx(project_code=self.project.project_code),
        )

    def test_project_type_template(self):
        self._assert_all_formats_build(project_type_bulk_spec, self._ctx())

    def test_project_template(self):
        self._assert_all_formats_build(project_bulk_spec, self._ctx())

    def test_project_work_template(self):
        self._assert_all_formats_build(
            project_work_bulk_spec, self._ctx(project_code=self.project.project_code),
        )

    def test_boq_header_template(self):
        self._assert_all_formats_build(
            boq_header_bulk_spec, self._ctx(project_code=self.project.project_code),
        )

    def test_boq_item_template(self):
        self._assert_all_formats_build(
            boq_item_bulk_spec, self._ctx(boq_header_id=str(self.boq_header.pk)),
        )

    def test_budget_item_template_update_mode(self):
        self._assert_all_formats_build(
            budget_item_bulk_spec,
            self._ctx(mode='update', budget_header_id=str(self.budget_header.pk)),
        )

    def test_project_master_template(self):
        self._assert_all_formats_build(
            project_master_bulk_spec, self._ctx(project_code=self.project.project_code),
        )
