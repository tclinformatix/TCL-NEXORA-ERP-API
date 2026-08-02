"""
The template filename contract.

    {company_short_name}-{Feature-Name}-Bulk-Upload-Template-{DD-MM-YYYY_HHMMSS}.{ext}

This was an explicit requirement, and it is the one part of the feature a user can
check at a glance, so it is pinned here rather than left to inspection.
"""
import re
from datetime import datetime

from django.test import SimpleTestCase
from django.utils import timezone

from bulk_operations.utils.filenames import (
    build_error_report_filename,
    build_template_filename,
    company_short_label,
    sanitize_token,
)


class _Company:
    """Stands in for a CompanyModelSnapShot — only two attributes are read."""

    def __init__(self, short=None, full=None):
        self.company_short_name = short
        self.company_name = full


FIXED = timezone.make_aware(datetime(2026, 7, 30, 14, 5, 9))


class TemplateFilenameTests(SimpleTestCase):

    def test_matches_the_required_shape(self):
        name = build_template_filename(
            _Company(short='TCL'), 'Item Sub-Category', 'xlsx', when=FIXED,
        )
        self.assertEqual(
            name, 'TCL-Item-Sub-Category-Bulk-Upload-Template-30-07-2026_140509.xlsx',
        )

    def test_every_part_is_present_for_any_input(self):
        name = build_template_filename(_Company(short='TCL'), 'Unit of Measurement', 'json')
        self.assertRegex(
            name,
            r'^TCL-Unit-of-Measurement-Bulk-Upload-Template-'
            r'\d{2}-\d{2}-\d{4}_\d{6}\.json$',
        )

    def test_falls_back_to_the_full_company_name_when_short_is_blank(self):
        # `company_short_name` is nullable and plenty of synced companies leave it
        # empty; a filename starting with a dash would be the alternative.
        name = build_template_filename(
            _Company(short='   ', full='Tech Consortium Ltd.'), 'Item', 'xlsx',
            when=FIXED,
        )
        self.assertTrue(name.startswith('Tech-Consortium-Ltd-Item-'), name)

    def test_falls_back_again_when_the_company_is_missing_entirely(self):
        name = build_template_filename(None, 'Item', 'xlsx', when=FIXED)
        self.assertTrue(name.startswith('Company-Item-'), name)

    def test_no_character_that_windows_rejects_survives(self):
        name = build_template_filename(
            _Company(short='A/B:C*D?E"F<G>H|I'), 'Goods Receipt / Note', 'xlsx',
            when=FIXED,
        )
        self.assertNotRegex(name, r'[\\/:*?"<>|]')
        self.assertNotIn('--', name)

    def test_extension_is_normalised(self):
        for given in ('xlsx', '.xlsx'):
            self.assertTrue(
                build_template_filename(_Company(short='T'), 'X', given).endswith('.xlsx'),
            )

    def test_error_report_is_distinguishable_at_a_glance(self):
        company, label = _Company(short='TCL'), 'Material Issue'
        template = build_template_filename(company, label, 'xlsx', when=FIXED)
        report = build_error_report_filename(company, label, 'xlsx', when=FIXED)
        self.assertNotEqual(template, report)
        self.assertIn('-Bulk-Upload-Errors-', report)
        self.assertIn('-Bulk-Upload-Template-', template)

    def test_timestamp_is_local_time(self):
        # Project TZ is Asia/Dhaka; a UTC stamp would misreport by six hours and
        # make two downloads sort wrongly against each other.
        name = build_template_filename(_Company(short='T'), 'X', 'xlsx', when=FIXED)
        stamp = re.search(r'(\d{2}-\d{2}-\d{4}_\d{6})', name).group(1)
        self.assertEqual(stamp, timezone.localtime(FIXED).strftime('%d-%m-%Y_%H%M%S'))


class SanitiserTests(SimpleTestCase):

    def test_collapses_runs_of_punctuation_into_one_dash(self):
        self.assertEqual(sanitize_token('Goods   Receipt // Note'), 'Goods-Receipt-Note')

    def test_trims_leading_and_trailing_dashes(self):
        self.assertEqual(sanitize_token('  --Item--  '), 'Item')

    def test_uses_the_fallback_when_nothing_survives(self):
        self.assertEqual(sanitize_token('///', fallback='Records'), 'Records')

    def test_company_label_prefers_short_name(self):
        self.assertEqual(
            company_short_label(_Company(short='TCL', full='Tech Consortium Ltd')),
            'TCL',
        )
