"""
Template → filled in → parsed back.

Every one of these round-trips is a promise to the user: whatever they downloaded,
they can fill in and upload, and the row numbers in the errors they get back will
point at the right line. The tests go through the real builders rather than
hand-rolled files, because a parser that only reads files the test wrote is worth
nothing.
"""
import io
import json
import zipfile
from datetime import date

from django.test import TestCase

from bulk_operations.constants import UploadFormat
from bulk_operations.engine.parser import ParseError, parse_upload
from bulk_operations.spec import LOOKUP_LABEL_SEPARATOR, SpecContext
from bulk_operations.templates_engine import build_template
from bulk_operations.templates_engine.csv_builder import DATA_MEMBER_SUFFIX
from bulk_operations.templates_engine.xlsx_builder import (
    DATA_START_ROW,
    REFERENCE_VALUE_HEADER,
)

from .support import (
    BulkTestMixin,
    DocumentTestSpec,
    FlatTestSpec,
    TwoColumnTestSpec,
    csv_payload,
    json_payload,
    make_company,
    xlsx_payload,
    zip_payload,
)

FLAT = FlatTestSpec()
DOCUMENT = DocumentTestSpec()
NARROW = TwoColumnTestSpec()

ROWS = [
    {'name': 'Kilogram', 'symbol': 'KG', 'size': 5, 'weight': '1.250',
     'grade': 'A', 'active': 'Yes', 'start_date': '2026-07-01'},
    {'name': 'Pieces', 'symbol': 'PCS', 'size': 2, 'weight': '0.500',
     'grade': 'B', 'active': 'No', 'start_date': '2026-07-02'},
]


class ParserRoundTripTests(BulkTestMixin, TestCase):
    #: NARROW is registered alongside the others on purpose: "which template is
    #: this really?" is answered against the whole registry.
    bulk_test_specs = (FLAT, DOCUMENT, NARROW)

    def setUp(self):
        self.company = make_company()
        self.ctx = SpecContext(company=self.company)

    # ── Excel ────────────────────────────────────────────────────────────────

    def test_xlsx_round_trip_reads_back_every_value(self):
        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        parsed = parse_upload(FLAT, io.BytesIO(payload), UploadFormat.XLSX)

        self.assertEqual(len(parsed), 2)
        first = parsed[0].values
        self.assertEqual(first['name'], 'Kilogram')
        self.assertEqual(first['symbol'], 'KG')
        self.assertEqual(first['size'], 5)

    def test_xlsx_row_numbers_are_the_real_sheet_rows(self):
        # The user is told "row 6"; it has to be row 6 in their spreadsheet.
        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        parsed = parse_upload(FLAT, io.BytesIO(payload), UploadFormat.XLSX)
        self.assertEqual([row.row_number for row in parsed],
                         [DATA_START_ROW, DATA_START_ROW + 1])

    def test_xlsx_skips_blank_rows_without_consuming_a_row_number(self):
        rows = [ROWS[0], {}, {}, ROWS[1]]
        payload = xlsx_payload(FLAT, self.ctx, rows)
        parsed = parse_upload(FLAT, io.BytesIO(payload), UploadFormat.XLSX)

        self.assertEqual(len(parsed), 2)
        # The second real row keeps the row number it actually occupies, gaps and
        # all, so "row 8" still means row 8.
        self.assertEqual(parsed[1].row_number, DATA_START_ROW + 3)

    def test_xlsx_ignores_the_computed_helper_column(self):
        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        parsed = parse_upload(FLAT, io.BytesIO(payload), UploadFormat.XLSX)
        self.assertNotIn('symbol_name', parsed[0].values)

    def test_xlsx_columns_are_matched_by_header_not_position(self):
        from openpyxl import load_workbook

        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook.worksheets[0]
        # Users insert columns. Push everything one to the right and re-read.
        sheet.insert_cols(1)
        buffer = io.BytesIO()
        workbook.save(buffer)

        parsed = parse_upload(FLAT, io.BytesIO(buffer.getvalue()), UploadFormat.XLSX)
        self.assertEqual(parsed[0].values['name'], 'Kilogram')

    def test_xlsx_unknown_extra_columns_are_ignored(self):
        from openpyxl import load_workbook

        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook.worksheets[0]
        sheet.cell(row=4, column=30, value='Some Note Of Mine')
        sheet.cell(row=DATA_START_ROW, column=30, value='chatter')
        buffer = io.BytesIO()
        workbook.save(buffer)

        parsed = parse_upload(FLAT, io.BytesIO(buffer.getvalue()), UploadFormat.XLSX)
        self.assertEqual(parsed[0].values['name'], 'Kilogram')
        self.assertNotIn('chatter', parsed[0].values.values())

    # ── CSV ──────────────────────────────────────────────────────────────────

    def test_bare_csv_round_trip(self):
        parsed = parse_upload(
            FLAT, io.BytesIO(csv_payload(FLAT, ROWS)), UploadFormat.CSV,
        )
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0].values['symbol'], 'KG')

    def test_csv_row_numbers_count_data_rows(self):
        parsed = parse_upload(
            FLAT, io.BytesIO(csv_payload(FLAT, ROWS)), UploadFormat.CSV,
        )
        # Documented choice: CSV and JSON report the Nth *data* row, since neither
        # has a fixed header position the way the Excel template does.
        self.assertEqual([row.row_number for row in parsed], [1, 2])

    def test_csv_survives_the_bom_excel_writes(self):
        payload = csv_payload(FLAT, ROWS)
        self.assertTrue(payload.startswith(b'\xef\xbb\xbf'))
        parsed = parse_upload(FLAT, io.BytesIO(payload), UploadFormat.CSV)
        self.assertEqual(parsed[0].values['name'], 'Kilogram')

    def test_csv_headers_match_with_or_without_the_required_star(self):
        with_star = parse_upload(
            FLAT, io.BytesIO(csv_payload(FLAT, ROWS, star_required=True)),
            UploadFormat.CSV,
        )
        without = parse_upload(
            FLAT, io.BytesIO(csv_payload(FLAT, ROWS, star_required=False)),
            UploadFormat.CSV,
        )
        self.assertEqual(with_star[0].values['name'], without[0].values['name'])

    def test_csv_zip_reads_the_data_member(self):
        parsed = parse_upload(
            FLAT, io.BytesIO(zip_payload(FLAT, ROWS)), UploadFormat.CSV,
        )
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[1].values['name'], 'Pieces')

    def test_downloaded_csv_template_is_a_zip_whose_data_member_parses(self):
        payload, extension = build_template(FLAT, self.ctx, UploadFormat.CSV)
        self.assertEqual(extension, 'zip')

        archive = zipfile.ZipFile(io.BytesIO(payload))
        data_members = [n for n in archive.namelist() if n.endswith(DATA_MEMBER_SUFFIX)]
        self.assertEqual(len(data_members), 1)
        # An empty template parses to no rows rather than raising.
        self.assertEqual(
            parse_upload(FLAT, io.BytesIO(payload), UploadFormat.CSV), [],
        )

    def test_csv_zip_ignores_the_reference_members(self):
        # The reference csvs have a `code,name` header that must not be mistaken
        # for the data header.
        parsed = parse_upload(
            FLAT, io.BytesIO(zip_payload(FLAT, ROWS)), UploadFormat.CSV,
        )
        self.assertEqual([r.values['symbol'] for r in parsed], ['KG', 'PCS'])

    def test_semicolon_delimited_csv_is_sniffed(self):
        payload = csv_payload(FLAT, ROWS).decode('utf-8-sig').replace(',', ';')
        parsed = parse_upload(FLAT, io.BytesIO(payload.encode('utf-8')),
                              UploadFormat.CSV)
        self.assertEqual(parsed[0].values['name'], 'Kilogram')

    # ── JSON ─────────────────────────────────────────────────────────────────

    def test_json_envelope_round_trip(self):
        parsed = parse_upload(
            FLAT, io.BytesIO(json_payload(FLAT, ROWS)), UploadFormat.JSON,
        )
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0].values['grade'], 'A')

    def test_bare_json_array_round_trip(self):
        parsed = parse_upload(
            FLAT, io.BytesIO(json_payload(FLAT, ROWS, envelope=False)),
            UploadFormat.JSON,
        )
        self.assertEqual(len(parsed), 2)

    def test_json_accepts_header_text_as_well_as_keys(self):
        payload = json.dumps({'rows': [{'Name': 'Kilogram', 'Symbol *': 'KG'}]}).encode()
        parsed = parse_upload(FLAT, io.BytesIO(payload), UploadFormat.JSON)
        self.assertEqual(parsed[0].values['name'], 'Kilogram')

    def test_downloaded_json_template_carries_schema_and_references(self):
        payload, extension = build_template(FLAT, self.ctx, UploadFormat.JSON)
        self.assertEqual(extension, 'json')
        document = json.loads(payload.decode('utf-8'))

        self.assertIn('schema', document)
        self.assertIn('references', document)
        # The reference block *is* the dropdown for JSON, and a dependent column
        # must say what narrows it.
        member = next(
            c for c in document['schema']['columns'] if c['key'] == 'member_code'
        )
        self.assertEqual(member['depends_on'], 'family_code')
        self.assertEqual(
            {r['code'] for r in document['references']['symbols']},
            {'KG', 'PCS', 'BOOM'},
        )
        # Children carry their parent so the scoping survives into JSON.
        self.assertTrue(
            all('family_code' in row for row in document['references']['members']),
        )

    # ── Failure modes ────────────────────────────────────────────────────────

    def test_garbage_is_a_parse_error_not_a_crash(self):
        with self.assertRaises(ParseError):
            parse_upload(FLAT, io.BytesIO(b'not a workbook at all'), UploadFormat.XLSX)

    def test_invalid_json_says_so_readably(self):
        with self.assertRaises(ParseError) as caught:
            parse_upload(FLAT, io.BytesIO(b'{"rows": ['), UploadFormat.JSON)
        self.assertIn('not valid JSON', str(caught.exception))

    def test_json_without_a_rows_array_is_explained(self):
        with self.assertRaises(ParseError) as caught:
            parse_upload(FLAT, io.BytesIO(b'{"meta": {}}'), UploadFormat.JSON)
        self.assertIn('rows', str(caught.exception))

    def test_csv_without_a_recognisable_header_is_explained(self):
        with self.assertRaises(ParseError) as caught:
            parse_upload(FLAT, io.BytesIO(b'a,b,c\n1,2,3\n'), UploadFormat.CSV)
        self.assertIn('header', str(caught.exception).lower())

    def test_unsupported_format_is_rejected(self):
        with self.assertRaises(ParseError):
            parse_upload(FLAT, io.BytesIO(b''), 'pdf')

    # ── Header detection ─────────────────────────────────────────────────────
    #
    # The production bug these cover: five UOM uploads in a row failed with
    # "could not find the header row. Do not delete or rename the header row" —
    # while the file was untouched and simply belonged to another feature.

    def test_uploading_another_features_template_names_that_template(self):
        payload = xlsx_payload(FLAT, self.ctx, ROWS)

        with self.assertRaises(ParseError) as caught:
            parse_upload(NARROW, io.BytesIO(payload), UploadFormat.XLSX)

        message = str(caught.exception)
        self.assertIn(FLAT.label, message)
        self.assertIn(NARROW.label, message)
        self.assertNotIn('delete or rename', message)

    def test_a_single_renamed_header_does_not_fail_the_whole_job(self):
        """
        A two-column spec used to need *both* headers to recognise its own file.

        Renaming one is a per-column problem, and the user must be told which
        column — not sent looking for a header row that is right where they left
        it.
        """
        from openpyxl import load_workbook

        payload = xlsx_payload(NARROW, self.ctx, [{'name': 'Metre', 'symbol': 'M'}])
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook.worksheets[0]
        sheet.protection.sheet = False
        sheet.cell(row=4, column=2, value='Short Form')
        buffer = io.BytesIO()
        workbook.save(buffer)

        with self.assertRaises(ParseError) as caught:
            parse_upload(NARROW, io.BytesIO(buffer.getvalue()), UploadFormat.XLSX)
        self.assertIn('Symbol', str(caught.exception))

    def test_an_optional_column_can_be_renamed_and_the_rest_still_imports(self):
        from openpyxl import load_workbook

        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook.worksheets[0]
        sheet.protection.sheet = False
        sheet.cell(row=4, column=3, value='How Big')     # 'Size', optional
        buffer = io.BytesIO()
        workbook.save(buffer)

        parsed = parse_upload(FLAT, io.BytesIO(buffer.getvalue()), UploadFormat.XLSX)
        self.assertEqual(parsed[0].values['name'], 'Kilogram')
        self.assertNotIn('size', parsed[0].values)

    def test_a_row_inserted_above_the_header_does_not_shift_the_data(self):
        """Data is read from the header we found, not from the template's row 5."""
        from openpyxl import load_workbook

        payload = xlsx_payload(FLAT, self.ctx, ROWS)
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook.worksheets[0]
        sheet.protection.sheet = False
        sheet.insert_rows(1)
        buffer = io.BytesIO()
        workbook.save(buffer)

        parsed = parse_upload(FLAT, io.BytesIO(buffer.getvalue()), UploadFormat.XLSX)
        self.assertEqual([r.values['name'] for r in parsed], ['Kilogram', 'Pieces'])
        # And the row numbers still name the rows as the user now sees them.
        self.assertEqual(parsed[0].row_number, DATA_START_ROW + 1)

    def test_csv_missing_a_required_column_names_it(self):
        payload = b'Name,Grade\r\nKilogram,A\r\n'
        with self.assertRaises(ParseError) as caught:
            parse_upload(FLAT, io.BytesIO(payload), UploadFormat.CSV)
        self.assertIn('Symbol', str(caught.exception))

    # ── Document-shaped templates ────────────────────────────────────────────

    def test_document_template_round_trips_all_three_formats(self):
        rows = [
            {'doc_ref': 'B-1', 'warehouse': 'WH-1', 'name': 'One', 'symbol': 'KG'},
            {'doc_ref': 'B-1', 'warehouse': 'WH-1', 'name': 'Two', 'symbol': 'PCS'},
        ]
        for fmt, payload in (
            (UploadFormat.XLSX, xlsx_payload(DOCUMENT, self.ctx, rows)),
            (UploadFormat.CSV, csv_payload(DOCUMENT, rows)),
            (UploadFormat.JSON, json_payload(DOCUMENT, rows)),
        ):
            with self.subTest(format=fmt):
                parsed = parse_upload(DOCUMENT, io.BytesIO(payload), fmt)
                self.assertEqual([r.values['doc_ref'] for r in parsed], ['B-1', 'B-1'])


class TemplateBuildTests(BulkTestMixin, TestCase):
    """The generated Excel template's structure, which no round-trip would catch."""

    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.ctx = SpecContext(company=make_company())

    def test_xlsx_protects_the_sheet_but_leaves_the_data_grid_editable(self):
        from openpyxl import load_workbook

        payload, extension = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        self.assertEqual(extension, 'xlsx')
        sheet = load_workbook(io.BytesIO(payload)).worksheets[0]

        self.assertTrue(sheet.protection.sheet)
        self.assertEqual(sheet.freeze_panes, f'A{DATA_START_ROW}')
        self.assertFalse(sheet.cell(row=DATA_START_ROW, column=1).protection.locked)
        # The header must not be editable, or the parser loses its anchor.
        self.assertTrue(sheet.cell(row=4, column=1).protection.locked)

    def test_reference_sheets_exist_and_are_locked(self):
        from openpyxl import load_workbook

        payload, _ = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        workbook = load_workbook(io.BytesIO(payload))

        self.assertIn('Ref - Symbols', workbook.sheetnames)
        self.assertTrue(workbook['Ref - Symbols'].protection.sheet)

    def test_dependent_dropdown_gets_a_hidden_map_sheet_and_a_narrowing_formula(self):
        from openpyxl import load_workbook

        payload, _ = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        workbook = load_workbook(io.BytesIO(payload))

        map_sheets = [n for n in workbook.sheetnames if n.lower().startswith('map ')]
        self.assertTrue(map_sheets, workbook.sheetnames)
        self.assertEqual(workbook[map_sheets[0]].sheet_state, 'hidden')

        formulas = [
            dv.formula1 for dv in workbook.worksheets[0].data_validations.dataValidation
        ]
        # The narrowing is done with OFFSET/MATCH/COUNTIF over the map sheet.
        self.assertTrue(
            any('OFFSET' in f and 'MATCH' in f and 'COUNTIF' in f for f in formulas),
            formulas,
        )

    def test_choice_column_becomes_an_inline_dropdown(self):
        from openpyxl import load_workbook

        payload, _ = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        sheet = load_workbook(io.BytesIO(payload)).worksheets[0]
        formulas = [dv.formula1 for dv in sheet.data_validations.dataValidation]
        self.assertIn('"A,B"', formulas)

    # ── Searchable dropdowns ─────────────────────────────────────────────────
    #
    # A dropdown of bare codes cannot be searched by name, in any Excel: the
    # type-ahead only matches what the list is showing.

    def test_dropdown_offers_code_and_name_not_just_the_code(self):
        from openpyxl import load_workbook

        payload, _ = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook['Ref - Symbols']

        self.assertEqual(sheet['A1'].value, REFERENCE_VALUE_HEADER)
        labels = [row[0] for row in sheet.iter_rows(min_row=2, max_col=1,
                                                    values_only=True)]
        self.assertIn(f'KG{LOOKUP_LABEL_SEPARATOR}Kilogram', labels)
        # The code is still there, one column across, for anyone who wants it.
        self.assertEqual(sheet['B2'].value, 'KG')

        name = next(
            n for n in workbook.defined_names if n.endswith('SYMBOLS')
        )
        self.assertIn('$A$2:$A$', workbook.defined_names[name].attr_text)

    def test_reference_sheets_stay_locked_but_can_still_be_filtered(self):
        """Filtering is how a name is found in an Excel without dropdown search."""
        from openpyxl import load_workbook

        payload, _ = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        sheet = load_workbook(io.BytesIO(payload))['Ref - Symbols']

        self.assertTrue(sheet.protection.sheet)
        self.assertFalse(sheet.protection.autoFilter)
        self.assertFalse(sheet.protection.sort)
        self.assertIsNotNone(sheet.auto_filter.ref)
        self.assertEqual(sheet.freeze_panes, 'A2')

    def test_a_picked_label_coerces_back_to_its_bare_code(self):
        column = FLAT.column('symbol')
        self.assertEqual(
            column.coerce(f'KG{LOOKUP_LABEL_SEPARATOR}Kilogram'), 'KG',
        )
        # A name that itself contains the separator must not confuse the split.
        self.assertEqual(
            column.coerce(f'KG{LOOKUP_LABEL_SEPARATOR}Kilo{LOOKUP_LABEL_SEPARATOR}gram'),
            'KG',
        )
        # And a bare code typed by hand still works.
        self.assertEqual(column.coerce('KG'), 'KG')

    def test_dependency_map_keys_on_the_parent_dropdowns_own_label(self):
        """
        The parent cell holds a label, so the map has to match labels.

        Keying the map on bare codes would leave every dependent dropdown empty —
        `MATCH` would look for "MASS — Mass" in a column of "MASS".
        """
        from openpyxl import load_workbook

        payload, _ = build_template(FLAT, self.ctx, UploadFormat.XLSX)
        workbook = load_workbook(io.BytesIO(payload))
        map_sheet = workbook[
            next(n for n in workbook.sheetnames if n.lower().startswith('map '))
        ]

        parents = {row[0] for row in map_sheet.iter_rows(min_row=2, max_col=1,
                                                         values_only=True)}
        self.assertIn(f'MASS{LOOKUP_LABEL_SEPARATOR}Mass', parents)

        # The invariant, not just one example: every parent the map knows about
        # must be a value the parent column's own dropdown can produce.
        offered = {
            row[0] for row in workbook['Ref - Families'].iter_rows(
                min_row=2, max_col=1, values_only=True,
            )
        }
        self.assertEqual(parents - offered, set())

        children = [row[0] for row in map_sheet.iter_rows(min_row=2, min_col=2,
                                                          max_col=2, values_only=True)]
        self.assertIn(f'MASS-1{LOOKUP_LABEL_SEPARATOR}Gram', children)

    def test_csv_reference_file_leads_with_the_pasteable_value(self):
        payload, _ = build_template(FLAT, self.ctx, UploadFormat.CSV)
        archive = zipfile.ZipFile(io.BytesIO(payload))
        member = next(
            n for n in archive.namelist() if n.endswith('reference-symbols.csv')
        )
        text = archive.read(member).decode('utf-8-sig')

        self.assertTrue(text.startswith(REFERENCE_VALUE_HEADER))
        self.assertIn(f'KG{LOOKUP_LABEL_SEPARATOR}Kilogram', text)

    def test_json_references_carry_the_same_label(self):
        payload, _ = build_template(FLAT, self.ctx, UploadFormat.JSON)
        document = json.loads(payload.decode('utf-8'))
        symbols = document['references']['symbols']

        self.assertEqual(symbols[0]['label'],
                         f'KG{LOOKUP_LABEL_SEPARATOR}Kilogram')
        self.assertEqual(symbols[0]['code'], 'KG')
