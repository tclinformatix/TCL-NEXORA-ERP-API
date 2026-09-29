"""
The rows-as-JSON ingress: `POST <entity>/bulk/rows/json`.

This endpoint exists so Nexora AI can write in bulk. That service signs an HMAC
over the serialised JSON body, so it cannot send multipart — without this it
could read a BOQ out of a PDF and then have no way to record it.

The thing worth testing is not the HTTP plumbing, it is the claim the endpoint
makes: that rows in a request body reach **the same** parser, the same
`validate_row`, and the same VALIDATED pause as rows in an uploaded file. So
these tests build the envelope the way `_upload_rows` does and run the real
`validate_job` over it, rather than asserting on a mock. If the envelope shape
and `_parse_json` ever drift apart, this is what fails.
"""
from decimal import Decimal

from django.core.files.base import ContentFile

from bulk_operations.constants import BulkJobKind, BulkJobStatus, UploadFormat
from bulk_operations.jobs import commit_job, validate_job
from bulk_operations.models import BulkUploadJob, BulkUploadJobRow
from bulk_operations.viewsets import BulkJobActionsMixin

from project_management.boq_management.bulk_upload.specs.boq_item import boq_item_bulk_spec
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader,
    BOQBudgetVersion,
)
from project_management.bulk_upload.specs.project_master import project_master_bulk_spec
from project_management.models import ProjectWorks

from .test_bulk_upload_specs import BulkSpecTestCase


class RowsEnvelopeTests(BulkSpecTestCase):
    """`_rows_envelope` — refusing the wrong shape early, with a usable message."""

    def setUp(self):
        super().setUp()
        self.mixin = BulkJobActionsMixin()

    def test_flat_spec_wraps_rows(self):
        document, error = self.mixin._rows_envelope(
            boq_item_bulk_spec, {'rows': [{'item_name': 'Excavation'}]},
        )
        self.assertIsNone(error)
        self.assertEqual(document, {'rows': [{'item_name': 'Excavation'}]})

    def test_flat_spec_rejects_missing_rows(self):
        document, error = self.mixin._rows_envelope(boq_item_bulk_spec, {})
        self.assertIsNone(document)
        self.assertEqual(error.status_code, 400)
        self.assertIn('rows', error.data['error'])

    def test_flat_spec_rejects_non_list_rows(self):
        _document, error = self.mixin._rows_envelope(
            boq_item_bulk_spec, {'rows': {'item_name': 'Excavation'}},
        )
        self.assertEqual(error.status_code, 400)

    def test_sectioned_spec_requires_sections_and_names_them(self):
        """A caller sending the flat shape to a multi-sheet spec is told which
        sections to send — the whole point of checking here rather than letting
        the job body fail with a ParseError the caller has to poll to find."""
        _document, error = self.mixin._rows_envelope(
            project_master_bulk_spec, {'rows': [{'work_key': 'W1'}]},
        )
        self.assertEqual(error.status_code, 400)
        for section in project_master_bulk_spec.sections:
            self.assertIn(section.key, error.data['error'])

    def test_sectioned_spec_accepts_bare_arrays_and_row_objects(self):
        """Both `{"works": [...]}` and `{"works": {"rows": [...]}}` — the file
        parser accepts either, so refusing one here would be a difference
        between the two transports."""
        keys = [section.key for section in project_master_bulk_spec.sections]
        supplied = {keys[0]: [{'work_key': 'W1'}]}
        supplied.update({key: {'rows': []} for key in keys[1:]})

        document, error = self.mixin._rows_envelope(
            project_master_bulk_spec, {'sections': supplied},
        )
        self.assertIsNone(error)
        self.assertEqual(document['sections'][keys[0]], {'rows': [{'work_key': 'W1'}]})
        self.assertEqual(document['sections'][keys[1]], {'rows': []})

    def test_row_count_handles_both_shapes(self):
        self.assertEqual(self.mixin._row_count({'rows': [1, 2, 3]}), 3)
        self.assertEqual(
            self.mixin._row_count({'sections': {'a': {'rows': [1]}, 'b': {'rows': [2, 3]}}}),
            3,
        )


class RowsReachTheRealValidatorTests(BulkSpecTestCase):
    """The claim that matters: body rows get the file path's validation."""

    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Foundation',
        )
        self.boq_header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Foundation BOQ',
        )

    def _job_from_rows(self, rows, **params):
        """Exactly what `_upload_rows` builds, minus the request plumbing."""
        import json

        job = BulkUploadJob(
            feature=boq_item_bulk_spec.feature,
            spec_key=boq_item_bulk_spec.key,
            kind=BulkJobKind.UPLOAD,
            upload_format=UploadFormat.JSON.value,
            company=self.company,
            original_filename=f'{boq_item_bulk_spec.key}-rows.json',
            status=BulkJobStatus.QUEUED,
            params=params,
            created_by=self.employee,
        )
        payload = json.dumps({'rows': rows}).encode('utf-8')
        job.source_file.save(job.original_filename, ContentFile(payload), save=False)
        job.save()
        return job

    def test_valid_rows_reach_validated_and_stop_there(self):
        """VALIDATED, not COMMITTED. The pause is the safety property: nothing
        is written until a separate, deliberate commit call."""
        job = self._job_from_rows([{
            'boq_header_code': self.boq_header.code,
            'reference_to_client_BOQ': '4.07.01.03',
            'item_name': 'Boring 800mm',
            'description': 'Boring by hydraulic rotary method, 800mm diameter',
            'unit_code': self.uom.symbol,
            'quantity': '873.34',
            'rate': '4728.82',
        }])
        validate_job(job.pk)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(job.total_rows, 1)
        self.assertEqual(job.valid_rows, 1)
        self.assertEqual(job.invalid_rows, 0)
        self.assertEqual(job.committed_rows, 0)

    def test_estimated_cost_is_derived_not_required(self):
        """A BOQ read out of a document often has quantity and rate but a total
        the reader could not trust. Leaving it blank must be accepted, and the
        figure derived from quantity x rate.

        Note *where* it is derived: the row that validates still carries a blank
        `estimated_cost`, because the derivation lives in
        `BOQHeaderLineItemsCreateSerializer`, which only runs at commit. So this
        asserts both halves -- validation accepts the blank, and the committed
        record carries the product. Asserting only the first would pass against
        a spec that silently stored zero."""
        job = self._job_from_rows([{
            'boq_header_code': self.boq_header.code,
            'reference_to_client_BOQ': '4.07.01.03',
            'item_name': 'Boring 800mm',
            'description': 'Boring 800mm diameter',
            'unit_code': self.uom.symbol,
            'quantity': '10',
            'rate': '100',
        }])
        validate_job(job.pk)

        row = BulkUploadJobRow.objects.get(job=job)
        self.assertTrue(row.is_valid, row.errors)
        self.assertIn(row.normalized.get('estimated_cost'), (None, ''))

        commit_job(job.pk)

        line = BOQHeaderLineItem.objects.get(boq_header=self.boq_header)
        self.assertEqual(line.estimated_cost, Decimal('1000.000'))

    def test_commit_is_a_separate_call_and_creates_the_budget_header(self):
        """The two-phase pause, end to end over the body transport -- and the
        side effect the assistant then builds a budget on. A BOQ item with no
        Budget Header is one the budgeting tools cannot touch."""
        job = self._job_from_rows([{
            'boq_header_code': self.boq_header.code,
            'reference_to_client_BOQ': '4.07.05',
            'item_name': 'RCC pile concrete',
            'description': 'Cast-in-situ pile, 30 MPa',
            'unit_code': self.uom.symbol,
            'quantity': '1235.87',
            'rate': '17430.89',
        }])
        validate_job(job.pk)
        self.assertEqual(BOQHeaderLineItem.objects.count(), 0)

        commit_job(job.pk)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(job.committed_rows, 1)

        line = BOQHeaderLineItem.objects.get(boq_header=self.boq_header)
        header = BOQBudgetingHeader.objects.get(boq_header_line=line)
        self.assertEqual(header.status, 'draft')
        self.assertEqual(
            BOQBudgetVersion.objects.filter(budget_header=header, version_no=1).count(), 1,
        )

    def test_a_bad_row_is_reported_per_row_not_as_a_failed_job(self):
        """One unusable row must not cost the other forty-five. This is exactly
        what the assistant needs to show a person: which lines it could not
        place, and why."""
        job = self._job_from_rows([
            {
                'boq_header_code': self.boq_header.code,
                'reference_to_client_BOQ': '4.07.01.03',
                'item_name': 'Good row',
                'description': 'Fine',
                'unit_code': self.uom.symbol,
                'quantity': '1', 'rate': '1',
            },
            {
                'boq_header_code': 'BOQH-NOPE-0001',
                'reference_to_client_BOQ': '4.07.01.04',
                'item_name': 'Bad row',
                'description': 'Unknown header',
                'unit_code': self.uom.symbol,
                'quantity': '1', 'rate': '1',
            },
        ])
        validate_job(job.pk)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(job.valid_rows, 1)
        self.assertEqual(job.invalid_rows, 1)

        bad = BulkUploadJobRow.objects.get(job=job, is_valid=False)
        self.assertTrue(any('BOQ Header' in e['message'] for e in bad.errors), bad.errors)

    def test_blank_rows_are_skipped_rather_than_failing(self):
        job = self._job_from_rows([
            {},
            {
                'boq_header_code': self.boq_header.code,
                'reference_to_client_BOQ': '4.07.01.03',
                'item_name': 'Only real row',
                'description': 'Fine',
                'unit_code': self.uom.symbol,
                'quantity': '1', 'rate': '1',
            },
        ])
        validate_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.total_rows, 1)
