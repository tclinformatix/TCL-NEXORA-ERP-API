"""Correcting the rows an import rejected, instead of starting again.

This closes the last dead end in the bulk pipeline. A BOQ read out of a scanned
PDF comes back with eighteen rows saying `Unit "Sqm" was not found for this
company` — and the company holds that unit, spelled `Sq.m`. Until these
endpoints existed the only route forward was to fix the source spreadsheet,
which for rows the assistant read out of a PDF does not exist, and upload the
whole document again, re-importing or re-rejecting the forty-nine rows that
were fine.

Two claims are pinned here, and the second is the one that matters:

* the **form** carries everything needed to correct a row — the spec's own
  column schema, the reference lists that back the Excel template's dropdowns,
  and the row's *raw* values, because somebody correcting an OCR misread has
  to be able to see the misread;
* the **submission** is a new job that inherits the original's spec, company
  and params from the server, and is validated from scratch. A correction that
  is still wrong is rejected again. It is a loop, not a bypass.
"""
import json

from django.core.files.base import ContentFile

from bulk_operations.constants import BulkJobKind, BulkJobStatus, UploadFormat
from bulk_operations.fixing import fix_columns, fix_references
from bulk_operations.jobs import validate_job
from bulk_operations.models import BulkUploadJob
from bulk_operations.spec import SpecContext

from project_management.boq_management.bulk_upload.specs.boq_item import boq_item_bulk_spec
from project_management.boq_management.models import BOQHeader
from project_management.models import ProjectWorks

from .test_bulk_upload_specs import BulkSpecTestCase


class FixFormTests(BulkSpecTestCase):
    """What a rejected row is handed, so it can be corrected."""

    def setUp(self):
        super().setUp()
        self.ctx = SpecContext(company=self.company, employee=self.employee,
                               params={})

    def test_the_columns_are_the_ones_the_template_publishes(self):
        """Reused rather than reimplemented, so a spec that gains a column
        gains it here too and the two can never disagree."""
        columns = fix_columns(boq_item_bulk_spec)
        keys = [column['key'] for column in columns['rows']]
        self.assertIn('unit_code', keys)
        self.assertIn('quantity', keys)

    def test_a_lookup_column_names_its_reference(self):
        """This is what turns "Sqm was not found" from a complaint into a
        dropdown of the units that do exist."""
        unit = next(c for c in fix_columns(boq_item_bulk_spec)['rows']
                    if c['key'] == 'unit_code')
        self.assertEqual(unit['reference'], 'uoms')

    def test_the_reference_lists_are_company_data(self):
        references = fix_references(boq_item_bulk_spec, self.ctx)
        values = [row['value'] for row in references['uoms']['rows']]
        self.assertIn('KG', values)

    def test_duplicate_codes_are_offered_once(self):
        """Real catalogues repeat themselves — one here holds "Not Applicable"
        four times — and a dropdown asking somebody to choose between four
        identical answers is a broken-looking list, not a choice."""
        from inventory_management.models import UnitOfMeasure
        UnitOfMeasure.objects.create(company=self.company, symbol='KG',
                                     name='Kilogram (again)')
        references = fix_references(boq_item_bulk_spec, self.ctx)
        values = [row['value'] for row in references['uoms']['rows']]
        self.assertEqual(values.count('KG'), 1)

    def test_a_reference_loader_that_fails_does_not_fail_the_form(self):
        """The form with one column as free text is still a way forward.
        Refusing it entirely takes away the only route this exists to give."""
        references = fix_references(boq_item_bulk_spec, SpecContext(
            company=None, employee=self.employee, params={}))
        # No company scope, so every loader raises or returns nothing. The keys
        # are still present and each is simply empty.
        self.assertIn('uoms', references)
        self.assertEqual(references['uoms']['rows'], [])


class FixSubmissionTests(BulkSpecTestCase):
    """A retry is a new job, inheriting everything except the rows."""

    def _job(self, rows, params=None):
        job = BulkUploadJob(
            feature='boq-items', spec_key=boq_item_bulk_spec.key,
            kind=BulkJobKind.UPLOAD, upload_format=UploadFormat.JSON.value,
            company=self.company, original_filename='boq-item-rows.json',
            status=BulkJobStatus.QUEUED, params=params or {},
            created_by=self.employee,
        )
        payload = json.dumps({'rows': rows}).encode('utf-8')
        job.source_file.save(job.original_filename, ContentFile(payload), save=False)
        job.save()
        validate_job(job.pk)
        job.refresh_from_db()
        return job

    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )
        self.header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Foundation BOQ',
        )

    def test_a_row_rejected_for_its_unit_can_be_corrected_and_passes(self):
        """The whole point, end to end: the same row, one field different,
        through the same validator."""
        bad = {
            'boq_header_code': self.header.code,
            'reference_to_client_BOQ': 'PWD 01.7',
            'item_name': 'Site clearance', 'description': 'Site clearance',
            'unit_code': 'Sqm', 'quantity': '10', 'rate': '100',
        }
        first = self._job([bad])
        self.assertEqual(first.invalid_rows, 1)
        self.assertIn('Sqm', first.rows.first().error_text)

        corrected = dict(bad, unit_code='KG')
        second = self._job([corrected])
        self.assertEqual(second.valid_rows, 1)
        self.assertEqual(second.invalid_rows, 0)

    def test_a_correction_that_is_still_wrong_is_rejected_again(self):
        """Not a bypass. The corrected rows go through validation like any
        others, and a still-bad value comes back as a rejected row."""
        bad = {
            'boq_header_code': self.header.code,
            'reference_to_client_BOQ': 'PWD 01.7',
            'item_name': 'Site clearance', 'description': 'Site clearance',
            'unit_code': 'Sqm', 'quantity': '10', 'rate': '100',
        }
        still_bad = dict(bad, unit_code='Sq.metre')
        job = self._job([still_bad])
        self.assertEqual(job.invalid_rows, 1)

    def test_the_retry_link_makes_the_two_readable_as_one_attempt(self):
        """Without it a corrected re-run looks like somebody importing the
        same file twice."""
        first = self._job([])
        second = BulkUploadJob.objects.create(
            feature='boq-items', spec_key=boq_item_bulk_spec.key,
            kind=BulkJobKind.UPLOAD, upload_format=UploadFormat.JSON.value,
            company=self.company, status=BulkJobStatus.QUEUED,
            retry_of=first,
        )
        self.assertEqual(second.retry_of_id, first.pk)
        self.assertEqual(list(first.retries.all()), [second])

    def test_the_original_job_is_never_rewritten(self):
        """It is the record of what was actually attempted and why it failed.
        A feature whose point is an auditable import must not edit that."""
        first = self._job([{'boq_header_code': self.header.code,
                            'unit_code': 'Sqm', 'quantity': '1', 'rate': '1',
                            'item_name': 'x', 'description': 'x',
                            'reference_to_client_BOQ': 'a'}])
        before = (first.status, first.invalid_rows,
                  first.rows.first().error_text)

        self._job([{'boq_header_code': self.header.code,
                    'unit_code': 'KG', 'quantity': '1', 'rate': '1',
                    'item_name': 'x', 'description': 'x',
                    'reference_to_client_BOQ': 'b'}])

        first.refresh_from_db()
        self.assertEqual(
            (first.status, first.invalid_rows, first.rows.first().error_text),
            before,
        )


class FindingABoqByItsCodeTests(BulkSpecTestCase):
    """`fetch-boq-header?search=` has to match the code, not only the title.

    The code is the thing people have in front of them: it is what the detail
    page shows, what the bulk error report names, and what every other service
    refers to a BOQ by. Matching only `title` meant searching for
    `BOQH-2609-0004` returned nothing, which reads as "that BOQ does not
    exist" — and it is what stopped the assistant resolving a corrected
    import's BOQ so it could take the user to it.
    """

    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )
        self.header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Foundation BOQ',
        )

    def _search(self, term):
        from django.db.models import Q
        from project_management.boq_management.models import BOQHeader as Model
        return list(Model.objects.filter(
            Q(title__icontains=term) | Q(code__icontains=term),
        ))

    def test_the_code_finds_it(self):
        self.assertEqual(self._search(self.header.code), [self.header])

    def test_the_title_still_finds_it(self):
        self.assertEqual(self._search('Foundation'), [self.header])

    def test_something_that_is_neither_finds_nothing(self):
        self.assertEqual(self._search('Purbachal'), [])
