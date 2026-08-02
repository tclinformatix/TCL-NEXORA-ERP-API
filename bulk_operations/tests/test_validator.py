"""
Phase one: a verdict per row, and nothing else.

Two things matter here above all. First, **validation writes no business records**
— that is the whole promise of the two-phase design. Second, every error is
`{field, message}` against the row number the user can see, because "row 7:
Symbol is required" is the difference between a usable feature and a shrug.
"""
import io

from django.test import TestCase

from bulk_operations.constants import BulkJobStatus, RowCommitState, UploadFormat
from bulk_operations.engine.parser import parse_upload
from bulk_operations.engine.validator import validate_job_rows
from bulk_operations.jobs import build_context, validate_job
from bulk_operations.spec import SpecContext
from inventory_management.models import UnitOfMeasure

from .support import (
    RESERVED,
    BulkTestMixin,
    FlatTestSpec,
    csv_payload,
    json_payload,
    make_company,
    make_job,
)

FLAT = FlatTestSpec()


class ValidatorTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _validate(self, rows, fmt=UploadFormat.CSV):
        """Run phase one over `rows` and return the job with its rows attached."""
        payload = (
            csv_payload(FLAT, rows) if fmt == UploadFormat.CSV
            else json_payload(FLAT, rows)
        )
        job = make_job(FLAT, self.company, upload_format=fmt, payload=payload)
        validate_job(str(job.pk))
        job.refresh_from_db()
        return job

    @staticmethod
    def _errors(job, row_number):
        row = job.rows.get(row_number=row_number)
        return row.errors

    @staticmethod
    def _messages(job, row_number):
        return [e['message'] for e in ValidatorTests._errors(job, row_number)]

    # ── The happy path ───────────────────────────────────────────────────────

    def test_a_clean_file_ends_validated_with_counters(self):
        job = self._validate([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': 'Pieces', 'symbol': 'PCS'},
        ])
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual((job.total_rows, job.valid_rows, job.invalid_rows), (2, 2, 0))
        self.assertEqual(job.progress_percent, 100)
        self.assertIsNotNone(job.validated_at)
        self.assertIn('Ready to import', job.status_message)

    def test_validation_writes_no_business_records(self):
        self._validate([{'name': 'Kilogram', 'symbol': 'KG'}])
        self.assertEqual(UnitOfMeasure.objects.count(), 0)

    def test_rows_are_left_pending_for_the_commit_phase(self):
        job = self._validate([{'name': 'Kilogram', 'symbol': 'KG'}])
        self.assertEqual(
            {row.commit_state for row in job.rows.all()}, {RowCommitState.PENDING},
        )

    def test_normalized_values_survive_the_json_round_trip(self):
        # Commit replays `normalized` rather than re-reading the file, so anything
        # that cannot survive JSON would be lost between the phases.
        job = self._validate([{
            'name': 'Kilogram', 'symbol': 'KG', 'size': '5', 'weight': '1.250',
            'grade': 'a', 'active': 'yes', 'start_date': '2026-07-01',
        }])
        normalized = job.rows.get(row_number=1).normalized
        self.assertEqual(normalized['size'], 5)
        self.assertEqual(normalized['weight'], '1.250')
        self.assertEqual(normalized['grade'], 'A')        # canonical case
        self.assertIs(normalized['active'], True)
        self.assertEqual(normalized['start_date'], '2026-07-01')

    def test_raw_values_keep_what_the_user_actually_typed(self):
        job = self._validate([{'name': 'Kilogram', 'symbol': 'KG', 'size': '5'}])
        self.assertEqual(job.rows.get(row_number=1).raw['size'], '5')

    def test_declared_default_fills_a_blank_cell(self):
        job = self._validate([{'name': 'Kilogram', 'symbol': 'KG'}])
        self.assertIs(job.rows.get(row_number=1).normalized['active'], True)

    # ── Error shape and addressing ───────────────────────────────────────────

    def test_every_error_is_field_plus_message(self):
        job = self._validate([{'name': '', 'symbol': '', 'size': 'five'}])
        errors = self._errors(job, 1)
        self.assertEqual(len(errors), 3)
        for entry in errors:
            self.assertEqual(set(entry), {'field', 'message'})
            self.assertTrue(entry['message'])
            self.assertTrue(entry['field'])

    def test_an_entirely_blank_row_is_skipped_not_reported(self):
        # The Excel template ships thousands of empty rows; reporting them as
        # "Name is required" would bury the real errors. A row counts as data only
        # if at least one cell has something in it.
        job = self._validate([
            {'name': 'Kilogram', 'symbol': 'KG'}, {}, {'name': 'Pieces', 'symbol': 'PCS'},
        ])
        self.assertEqual(job.total_rows, 2)
        self.assertEqual(job.invalid_rows, 0)

    def test_required_columns_are_named_by_their_header(self):
        job = self._validate([{'name': '', 'symbol': 'KG'}])
        self.assertIn('Name is required.', self._messages(job, 1))
        self.assertEqual(self._errors(job, 1)[0]['field'], 'name')

    def test_the_failing_row_is_the_one_reported(self):
        job = self._validate([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': '', 'symbol': 'PCS'},
            {'name': 'Litre', 'symbol': 'L'},
        ])
        self.assertEqual(job.invalid_rows, 1)
        self.assertFalse(job.rows.get(row_number=2).is_valid)
        self.assertTrue(job.rows.get(row_number=1).is_valid)
        self.assertTrue(job.rows.get(row_number=3).is_valid)

    def test_type_errors_speak_to_the_person_who_filled_the_sheet(self):
        job = self._validate([{'name': 'Kilogram', 'symbol': 'KG', 'size': 'five'}])
        self.assertIn('"five" is not a whole number.', self._messages(job, 1))

    def test_choice_errors_list_the_allowed_values(self):
        job = self._validate([{'name': 'K', 'symbol': 'KG', 'grade': 'Z'}])
        message = ' '.join(self._messages(job, 1))
        self.assertIn('A, B', message)

    def test_date_errors_state_the_expected_format(self):
        job = self._validate([{'name': 'K', 'symbol': 'KG', 'start_date': '31/31/2026'}])
        self.assertIn('YYYY-MM-DD', ' '.join(self._messages(job, 1)))

    def test_boolean_errors_are_phrased_as_yes_no(self):
        job = self._validate([{'name': 'K', 'symbol': 'KG', 'active': 'maybe'}])
        self.assertIn('Yes/No', ' '.join(self._messages(job, 1)))

    def test_a_bad_cell_does_not_suppress_the_spec_s_own_rules(self):
        # Coercion failures are collected per column, then the row still gets the
        # required-field pass, so the user sees everything wrong at once.
        job = self._validate([{'name': '', 'symbol': 'KG', 'size': 'five'}])
        messages = ' '.join(self._messages(job, 1))
        self.assertIn('not a whole number', messages)
        self.assertIn('Name is required', messages)

    def test_spec_business_rules_run(self):
        job = self._validate([{'name': RESERVED, 'symbol': 'KG'}])
        self.assertIn(f'"{RESERVED}" is not an allowed name.', self._messages(job, 1))

    def test_a_spec_that_raises_fails_only_its_own_row(self):
        class Exploding(FlatTestSpec):
            def validate_row(self, ctx, row, errors):
                if row['name'] == 'BAD':
                    raise RuntimeError('lookup table missing')
                return row

        spec = Exploding()
        payload = csv_payload(spec, [
            {'name': 'BAD', 'symbol': 'KG'}, {'name': 'Good', 'symbol': 'PCS'},
        ])
        job = make_job(spec, self.company, upload_format=UploadFormat.CSV,
                       payload=payload)
        parsed = parse_upload(spec, io.BytesIO(payload), UploadFormat.CSV)
        validate_job_rows(job, spec, build_context(job), parsed)
        job.refresh_from_db()

        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 1))
        self.assertIn('Could not be checked',
                      job.rows.get(row_number=1).errors[0]['message'])

    # ── Whole-file checks ────────────────────────────────────────────────────

    def test_duplicates_within_one_file_are_caught_and_point_at_each_other(self):
        # Neither row exists in the database yet, so only a whole-file check can
        # see this. UoM has no DB unique constraint at all, which is why it matters.
        job = self._validate([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': 'Kilogram', 'symbol': 'KGS'},
        ])
        self.assertTrue(job.rows.get(row_number=1).is_valid)
        self.assertFalse(job.rows.get(row_number=2).is_valid)
        self.assertIn('same value as row 1', ' '.join(self._messages(job, 2)))

    def test_duplicate_detection_ignores_case_and_padding(self):
        job = self._validate([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': '  kilogram ', 'symbol': 'KGS'},
        ])
        self.assertFalse(job.rows.get(row_number=2).is_valid)

    def test_blank_values_are_not_duplicates_of_each_other(self):
        job = self._validate([{'name': '', 'symbol': 'KG'}, {'name': '', 'symbol': 'PCS'}])
        for number in (1, 2):
            self.assertNotIn('Duplicate', ' '.join(self._messages(job, number)))

    # ── Whole-file failures ──────────────────────────────────────────────────

    def test_a_file_with_no_data_rows_fails_with_an_instruction(self):
        job = self._validate([])
        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('No data rows', job.status_message)
        self.assertEqual(job.total_rows, 0)

    def test_an_unreadable_file_fails_the_job_not_a_row(self):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.XLSX,
                       payload=b'this is not a workbook')
        validate_job(str(job.pk))
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('Excel', job.status_message)
        self.assertEqual(job.rows.count(), 0)

    def test_a_missing_spec_fails_readably(self):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(FLAT, [{'name': 'K', 'symbol': 'KG'}]))
        job.spec_key = 'no-such-spec'
        job.save(update_fields=['spec_key'])

        validate_job(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('no-such-spec', job.status_message)

    def test_revalidating_replaces_the_previous_verdicts(self):
        job = self._validate([{'name': 'Kilogram', 'symbol': 'KG'}])
        first_ids = {str(row.pk) for row in job.rows.all()}

        validate_job(str(job.pk))
        job.refresh_from_db()

        self.assertEqual(job.rows.count(), 1)
        self.assertFalse(first_ids & {str(row.pk) for row in job.rows.all()})

    def test_a_cancelled_job_is_not_validated(self):
        job = self._validate([{'name': 'Kilogram', 'symbol': 'KG'}])
        job.touch(status=BulkJobStatus.CANCELLED)
        job.rows.all().delete()

        validate_job(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.CANCELLED)
        self.assertEqual(job.rows.count(), 0)


class ContextTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def test_the_job_s_company_is_the_only_company_in_scope(self):
        # Scope is checked once at upload; from then on the job's company is
        # authoritative, and every reference loader and lookup filters by it.
        company = make_company()
        job = make_job(FLAT, company, upload_format=UploadFormat.CSV, payload=b'')
        ctx = build_context(job)

        self.assertEqual(ctx.company_id, company.id)
        self.assertEqual(ctx.user_companies, [company])

    def test_context_cache_is_per_run(self):
        ctx = SpecContext(company=make_company())
        self.assertEqual(ctx.cache, {})
