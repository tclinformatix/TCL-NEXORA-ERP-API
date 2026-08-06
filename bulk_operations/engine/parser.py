"""
Uploaded file → list of raw rows, for all three formats.

Two rules the rest of the engine depends on:

* **`row_number` is the number the user sees in their own file.** For Excel that
  is the real sheet row; for CSV/JSON it is the 1-based position within the data.
  Every error message quotes it, so an off-by-one here makes every message a lie.

* **Columns are matched by header, not position.** Users reorder and hide columns.
  Matching on a normalised header also lets us silently drop the display-only
  helper columns the Excel template adds.

* **The header row is found by scoring, not by position.** Every candidate row is
  scored against the spec and the best one wins, because the alternative — "first
  row to clear a threshold" — made a two-column spec (UOM) fail the whole job
  when a single header was renamed, and told the user to stop editing a header
  they had not touched. A file that matches some *other* registered spec better is
  named as such, since uploading last week's template to the wrong screen is by
  far the most common way to get here.
"""
import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, field

from ..constants import MAX_ROWS, UploadFormat
from ..templates_engine.csv_builder import DATA_MEMBER_SUFFIX
from ..templates_engine.xlsx_builder import HEADER_ROW

_NON_ALNUM = re.compile(r'[^a-z0-9]+')

#: How far past the template's own header row to look before giving up. Generous
#: because a user who inserted a logo or a note above the grid should still get
#: their file imported.
HEADER_SCAN_ROWS = HEADER_ROW + 10

#: How much better another spec has to score before we call this the wrong
#: template. One shared column name ("Name") is coincidence; two is a pattern.
WRONG_TEMPLATE_MARGIN = 2


class ParseError(Exception):
    """The file could not be read at all — a job-level failure, not a row error."""


@dataclass
class ParsedRow:
    row_number: int
    values: dict = field(default_factory=dict)   # column key -> raw cell value
    #: Which sheet this row came from, for a sectioned ("master") spec. Blank
    #: for an ordinary spec — see `bulk_operations.spec.BulkUploadSpec.sections`.
    section: str = ''


def _normalise_header(text):
    """'Sub-Category Code *' and 'sub_category_code' collapse to the same token."""
    return _NON_ALNUM.sub('', str(text or '').strip().lower().replace('*', ''))


def _header_lookup(spec):
    """Normalised header/key → column key, for every readable column."""
    lookup = {}
    for column in spec.columns:
        if not column.is_input:
            continue
        lookup[_normalise_header(column.header)] = column.key
        lookup[_normalise_header(column.key)] = column.key
    return lookup


def _computed_headers(spec):
    return {
        _normalise_header(column.header)
        for column in spec.columns
        if column.computed
    }


def _is_blank(values):
    return not any(
        value is not None and str(value).strip() != ''
        for value in values.values()
    )


# ── Header row detection ─────────────────────────────────────────────────────

def _score(row, lookup):
    """How many distinct columns of `lookup` this row's cells name."""
    return len({
        lookup[token]
        for token in (_normalise_header(cell) for cell in row)
        if token in lookup
    })


def _best_header_row(candidates, lookup):
    """
    `(index, row, score)` of the best-scoring candidate, or `(None, None, 0)`.

    `candidates` is a list of `(index, row)`. Ties go to the earliest row, which
    is what keeps the real header winning over a data row that happens to repeat
    it. Scoring every candidate rather than stopping at the first "good enough"
    one is what lets the header sit anywhere in the scan window.
    """
    best_index, best_row, best_score = None, None, 0
    for index, row in candidates:
        score = _score(row, lookup)
        if score > best_score:
            best_index, best_row, best_score = index, row, score
    return best_index, best_row, best_score


def _found_headers(row):
    """The non-empty header texts of a row, for an error message."""
    seen = []
    for cell in row or ():
        text = str(cell if cell is not None else '').strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def _better_matching_spec(candidates, spec):
    """
    The registered spec these rows look like instead, and by how much.

    Returns `(other_spec, score)` or `(None, 0)`. Used only to write a better
    error message — never to change which spec is imported.
    """
    from ..registry import all_specs

    best_spec, best_score = None, 0
    for other in all_specs().values():
        if other.key == spec.key:
            continue
        _index, _row, score = _best_header_row(candidates, _header_lookup(other))
        if score > best_score:
            best_spec, best_score = other, score
    return best_spec, best_score


def _detect_header(candidates, spec, lookup):
    """
    `(index, row)` of the header, or raise a `ParseError` that says why not.

    `candidates` is `[(1-based index, row), ...]` covering the leading rows of the
    file. One match is enough — a spec with two columns must not lose the whole
    job because one header was renamed; that missing column is reported by
    `_build_mapping` (required) or simply left unset (optional).
    """
    index, row, score = _best_header_row(candidates, lookup)

    if row is not None:
        # A complete template of ours can never lose this comparison: its headers
        # are, by construction, exactly our columns, so our own score is maximal
        # and any other spec can only match the subset it shares. The margin only
        # bites when the file really is somebody else's template — or when so much
        # of ours was deleted that guessing would do more harm than asking.
        other, other_score = _better_matching_spec(candidates, spec)
        if other is None or other_score - score < WRONG_TEMPLATE_MARGIN:
            return index, row

    raise _no_header_error(candidates, spec, score)


def _no_header_error(candidates, spec, our_score):
    """
    The message for a file whose header row we could not use.

    Naming the template the file *is* matters more than anything else here: the
    overwhelmingly common cause is a template downloaded from another screen, and
    the old wording ("do not rename the header row") sent people looking for a
    problem that was not in their file.
    """
    expected = ', '.join(
        column.header for column in spec.columns if column.is_input
    )

    # Nothing scored, so quote the widest row we saw — that is the row the user
    # thinks is their header, and seeing it echoed back is how they recognise
    # which file they actually picked.
    found = []
    for _index, candidate in candidates:
        texts = _found_headers(candidate)
        if len(texts) > len(found):
            found = texts

    other, other_score = _better_matching_spec(candidates, spec)
    if other is not None and other_score > our_score:
        lead = (
            f'This file does not match the {spec.label} template — it looks like '
            f'the {other.label} template. Download the {spec.label} template and '
            f'fill that one in.'
        )
    else:
        lead = (
            f'Could not find the header row of the {spec.label} template. Do not '
            f'delete or rename the header row of the downloaded template.'
        )

    detail = f' Expected columns: {expected}.'
    if found:
        detail += f' This file has: {", ".join(found[:12])}.'
    return ParseError(lead + detail)


def _build_mapping(header_row, spec, lookup, computed, candidates=()):
    """
    Position → column key, and a check that every required column is present.

    A required column missing from the file is a *file*-level problem: without it
    every single row would fail with the same message, which buries the one thing
    the user needs to know. When some other registered spec matches the file
    better, say so — "add back Category Code, Base UoM, …" is unhelpful advice
    for someone who simply picked last week's download from the wrong screen.
    """
    mapping = {}
    for index, cell in enumerate(header_row):
        token = _normalise_header(cell)
        if not token or token in computed:
            continue
        key = lookup.get(token)
        if key is not None and key not in mapping.values():
            mapping[index] = key

    if not mapping:
        raise ParseError(
            'None of the columns in this file match the template. Please '
            'download a fresh template and fill that in.'
        )

    missing = [
        column.header
        for column in spec.columns
        if column.is_input and column.required and column.key not in mapping.values()
    ]
    if missing:
        message = (
            f'This file is missing the required column(s): {", ".join(missing)}. '
            f'Add them back with exactly the header text from the downloaded '
            f'{spec.label} template, or download a fresh template.'
        )
        other, other_score = _better_matching_spec(candidates, spec)
        if other is not None and other_score > len(set(mapping.values())):
            message += f' This file looks like the {other.label} template.'
        raise ParseError(message)
    return mapping


def parse_upload(spec, file_obj, upload_format):
    """
    Read an uploaded file into `[ParsedRow, ...]`.

    Raises ParseError for anything that makes the file unusable; individual bad
    *values* are not this function's problem — they surface as row errors during
    validation, so the user sees all of them at once.
    """
    fmt = str(upload_format)
    if spec.is_sectioned:
        if fmt == UploadFormat.XLSX.value:
            return _parse_xlsx_sectioned(spec, file_obj)
        if fmt == UploadFormat.CSV.value:
            return _parse_csv_sectioned(spec, file_obj)
        if fmt == UploadFormat.JSON.value:
            return _parse_json_sectioned(spec, file_obj)
        raise ParseError(f'Unsupported upload format: {upload_format!r}')

    if fmt == UploadFormat.XLSX.value:
        return _parse_xlsx(spec, file_obj)
    if fmt == UploadFormat.CSV.value:
        return _parse_csv(spec, file_obj)
    if fmt == UploadFormat.JSON.value:
        return _parse_json(spec, file_obj)
    raise ParseError(f'Unsupported upload format: {upload_format!r}')


# ── Excel ────────────────────────────────────────────────────────────────────

def _parse_xlsx(spec, file_obj):
    try:
        from openpyxl import load_workbook

        # data_only: read what formulas evaluated to, not the formula text.
        workbook = load_workbook(file_obj, data_only=True, read_only=True)
    except Exception as exc:
        raise ParseError(
            'This file could not be opened as an Excel workbook. Make sure you '
            f'are uploading the .xlsx template you downloaded. ({exc})'
        )

    try:
        sheet = workbook.worksheets[0]
        lookup = _header_lookup(spec)
        computed = _computed_headers(spec)

        candidates = [
            (index, row)
            for index, row in enumerate(
                sheet.iter_rows(min_row=1, max_row=HEADER_SCAN_ROWS, values_only=True),
                start=1,
            )
            if row is not None
        ]

        header_index, header_row = _detect_header(candidates, spec, lookup)
        mapping = _build_mapping(header_row, spec, lookup, computed, candidates)

        # Data starts on the row after the header we actually found, not on the
        # template's nominal row 5 — a file with an inserted row above the grid
        # would otherwise read every value one row out.
        data_start = header_index + 1

        rows = []
        for offset, raw in enumerate(
            sheet.iter_rows(min_row=data_start, values_only=True)
        ):
            if raw is None:
                continue
            values = {
                key: raw[index] if index < len(raw) else None
                for index, key in mapping.items()
            }
            if _is_blank(values):
                continue
            rows.append(ParsedRow(row_number=data_start + offset, values=values))
            if len(rows) > MAX_ROWS:
                raise ParseError(
                    f'This file has more than {MAX_ROWS:,} rows. Please split it '
                    f'into smaller uploads.'
                )
        return rows
    finally:
        try:
            workbook.close()
        except Exception:
            pass


# ── Sectioned (multi-sheet) parsing ─────────────────────────────────────────
#
# A sectioned spec's workbook has one worksheet per `SectionSpec`. Each sheet is
# parsed with its own header detection and column mapping — the same mechanics
# as the flat path, just scoped to that section's columns instead of the whole
# spec's — and every row is stamped with which section it came from.

def _detect_header_for_section(candidates, spec, section, lookup):
    """Like `_detect_header`, but for one sheet of a sectioned spec."""
    _index, row, score = _best_header_row(candidates, lookup)
    if row is not None and score > 0:
        return _index, row
    expected = ', '.join(
        column.header for column in section.columns if column.is_input
    )
    found = []
    for _i, candidate in candidates:
        texts = _found_headers(candidate)
        if len(texts) > len(found):
            found = texts
    detail = f' Expected columns: {expected}.'
    if found:
        detail += f' This sheet has: {", ".join(found[:12])}.'
    raise ParseError(
        f'Could not find the header row of the "{section.title}" sheet in the '
        f'{spec.label} template. Do not delete or rename its header row.' + detail
    )


def _build_mapping_for_section(header_row, spec, section, lookup, computed):
    """Like `_build_mapping`, but for one sheet of a sectioned spec."""
    mapping = {}
    for index, cell in enumerate(header_row):
        token = _normalise_header(cell)
        if not token or token in computed:
            continue
        key = lookup.get(token)
        if key is not None and key not in mapping.values():
            mapping[index] = key

    if not mapping:
        raise ParseError(
            f'None of the columns on the "{section.title}" sheet match the '
            f'{spec.label} template. Please download a fresh template and fill '
            f'that one in.'
        )

    missing = [
        column.header
        for column in section.columns
        if column.is_input and column.required and column.key not in mapping.values()
    ]
    if missing:
        raise ParseError(
            f'The "{section.title}" sheet is missing the required column(s): '
            f'{", ".join(missing)}. Add them back with exactly the header text '
            f'from the downloaded {spec.label} template, or download a fresh one.'
        )
    return mapping


def _find_section_sheet(workbook, section, used_titles):
    """The worksheet backing one section — by title, or by best header match."""
    for sheet in workbook.worksheets:
        if sheet.title in used_titles:
            continue
        if sheet.title.strip().lower() == section.title.strip().lower():
            used_titles.add(sheet.title)
            return sheet

    # The sheet was renamed — fall back to whichever unclaimed sheet's header
    # row scores best against this section's own columns.
    lookup = _header_lookup(section)
    best_sheet, best_score = None, 0
    for sheet in workbook.worksheets:
        if sheet.title in used_titles:
            continue
        candidates = [
            (index, row)
            for index, row in enumerate(
                sheet.iter_rows(min_row=1, max_row=HEADER_SCAN_ROWS, values_only=True),
                start=1,
            )
            if row is not None
        ]
        _index, _row, score = _best_header_row(candidates, lookup)
        if score > best_score:
            best_sheet, best_score = sheet, score

    if best_sheet is None:
        raise ParseError(
            f'Could not find the "{section.title}" sheet in this workbook. '
            'Download a fresh template and fill that one in — do not rename or '
            'delete its worksheets.'
        )
    used_titles.add(best_sheet.title)
    return best_sheet


def _parse_xlsx_sectioned(spec, file_obj):
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(file_obj, data_only=True, read_only=True)
    except Exception as exc:
        raise ParseError(
            'This file could not be opened as an Excel workbook. Make sure you '
            f'are uploading the .xlsx template you downloaded. ({exc})'
        )

    try:
        rows = []
        used_titles = set()
        for section in spec.sections:
            sheet = _find_section_sheet(workbook, section, used_titles)
            lookup = _header_lookup(section)
            computed = _computed_headers(section)

            candidates = [
                (index, row)
                for index, row in enumerate(
                    sheet.iter_rows(min_row=1, max_row=HEADER_SCAN_ROWS, values_only=True),
                    start=1,
                )
                if row is not None
            ]
            header_index, header_row = _detect_header_for_section(
                candidates, spec, section, lookup,
            )
            mapping = _build_mapping_for_section(
                header_row, spec, section, lookup, computed,
            )
            data_start = header_index + 1

            for offset, raw in enumerate(
                sheet.iter_rows(min_row=data_start, values_only=True)
            ):
                if raw is None:
                    continue
                values = {
                    key: raw[index] if index < len(raw) else None
                    for index, key in mapping.items()
                }
                if _is_blank(values):
                    continue
                rows.append(ParsedRow(
                    row_number=data_start + offset, values=values, section=section.key,
                ))
                if len(rows) > MAX_ROWS:
                    raise ParseError(
                        f'This file has more than {MAX_ROWS:,} rows across all '
                        f'sheets. Please split it into smaller uploads.'
                    )
        return rows
    finally:
        try:
            workbook.close()
        except Exception:
            pass


def _parse_csv_sectioned(spec, file_obj):
    """A sectioned spec's CSV upload is always the downloaded .zip — one member
    per sheet, matched by its `<section-key>-data.csv` suffix."""
    payload = file_obj.read()
    if isinstance(payload, str):
        payload = payload.encode('utf-8')

    if payload[:2] != b'PK':
        raise ParseError(
            f'The {spec.label} template has multiple sheets, so it must be '
            'uploaded as the .zip file you downloaded — not a single .csv.'
        )

    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except Exception as exc:
        raise ParseError(f'This .zip could not be opened. ({exc})')
    names = [n for n in archive.namelist() if not n.endswith('/')]

    rows = []
    for section in spec.sections:
        suffix = f'{section.key}-data.csv'.lower()
        matches = sorted(n for n in names if n.lower().endswith(suffix))
        if not matches:
            raise ParseError(
                f'No data CSV was found for the "{section.title}" sheet inside '
                f'the .zip. Upload the whole template zip unchanged.'
            )
        text = _decode(archive.read(matches[0]))
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|')
        except Exception:
            dialect = csv.excel
        all_rows = list(csv.reader(io.StringIO(text, newline=''), dialect))

        lookup = _header_lookup(section)
        computed = _computed_headers(section)
        candidates = list(enumerate(all_rows[:HEADER_SCAN_ROWS], start=1))
        header_index, header_row = _detect_header_for_section(
            candidates, spec, section, lookup,
        )
        mapping = _build_mapping_for_section(
            header_row, spec, section, lookup, computed,
        )

        data_index = 0
        for raw in all_rows[header_index:]:
            values = {
                key: raw[index] if index < len(raw) else None
                for index, key in mapping.items()
            }
            if _is_blank(values):
                continue
            data_index += 1
            rows.append(ParsedRow(row_number=data_index, values=values, section=section.key))
            if len(rows) > MAX_ROWS:
                raise ParseError(
                    f'This file has more than {MAX_ROWS:,} rows across all '
                    f'sheets. Please split it into smaller uploads.'
                )
    return rows


def _parse_json_sectioned(spec, file_obj):
    payload = file_obj.read()
    if isinstance(payload, bytes):
        payload = _decode(payload)

    try:
        document = json.loads(payload)
    except Exception as exc:
        raise ParseError(f'This file is not valid JSON. ({exc})')

    if not isinstance(document, dict) or 'sections' not in document:
        raise ParseError(
            f'The {spec.label} template has multiple sheets, so the JSON must '
            'be an object with a "sections" key — one entry per sheet. '
            'Download a fresh template and fill that one in.'
        )
    sections_payload = document.get('sections')
    if not isinstance(sections_payload, dict):
        raise ParseError(
            '"sections" must be an object of {sheet key: {"rows": [...]}}.'
        )

    rows = []
    for section in spec.sections:
        entry = sections_payload.get(section.key)
        if entry is None:
            raise ParseError(
                f'The JSON has no "{section.key}" entry under "sections" for '
                f'the "{section.title}" sheet.'
            )
        raw_rows = entry.get('rows') if isinstance(entry, dict) else entry
        if not isinstance(raw_rows, list):
            raise ParseError(f'"sections.{section.key}.rows" must be an array.')
        if len(raw_rows) > MAX_ROWS:
            raise ParseError(
                f'The "{section.title}" sheet has more than {MAX_ROWS:,} rows. '
                f'Please split it into smaller uploads.'
            )

        lookup = _header_lookup(section)
        for index, item in enumerate(raw_rows, start=1):
            if not isinstance(item, dict):
                raise ParseError(
                    f'Row {index} of "{section.title}" is not an object. Every '
                    f'row must be a JSON object of column keys and values.'
                )
            values = {}
            for raw_key, value in item.items():
                key = lookup.get(_normalise_header(raw_key))
                if key is not None:
                    values[key] = value
            if _is_blank(values):
                continue
            rows.append(ParsedRow(row_number=index, values=values, section=section.key))

    return rows


# ── CSV / zip ────────────────────────────────────────────────────────────────

def _decode(payload):
    for encoding in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ParseError('This file is not readable text. Save it as UTF-8 CSV.')


def _csv_bytes_from_zip(payload):
    """Pull the data member out of a downloaded template zip."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except Exception as exc:
        raise ParseError(f'This .zip could not be opened. ({exc})')

    names = [n for n in archive.namelist() if not n.endswith('/')]
    data_members = [n for n in names if n.lower().endswith(DATA_MEMBER_SUFFIX)]
    if not data_members:
        # Be forgiving: any csv that is not a reference file will do.
        data_members = [
            n for n in names
            if n.lower().endswith('.csv') and 'reference' not in n.lower()
        ]
    if not data_members:
        raise ParseError(
            'No data CSV was found inside the .zip. Upload the '
            f'"*{DATA_MEMBER_SUFFIX}" file, or the whole template zip unchanged.'
        )
    return archive.read(sorted(data_members)[0])


def _parse_csv(spec, file_obj):
    payload = file_obj.read()
    if isinstance(payload, str):
        payload = payload.encode('utf-8')

    if payload[:2] == b'PK':
        payload = _csv_bytes_from_zip(payload)

    text = _decode(payload)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|')
    except Exception:
        dialect = csv.excel

    all_rows = list(csv.reader(io.StringIO(text, newline=''), dialect))
    lookup = _header_lookup(spec)
    computed = _computed_headers(spec)

    # A CSV has no fixed header position, so the whole file is fair game — but
    # only the leading rows can plausibly be a header, and scoring every row of a
    # 20,000-row file to find that out would be wasteful.
    candidates = list(enumerate(all_rows[:HEADER_SCAN_ROWS], start=1))
    header_index, header_row = _detect_header(candidates, spec, lookup)
    mapping = _build_mapping(header_row, spec, lookup, computed, candidates)

    rows = []
    data_index = 0
    for raw in all_rows[header_index:]:
        values = {
            key: raw[index] if index < len(raw) else None
            for index, key in mapping.items()
        }
        if _is_blank(values):
            continue
        data_index += 1
        rows.append(ParsedRow(row_number=data_index, values=values))
        if len(rows) > MAX_ROWS:
            raise ParseError(
                f'This file has more than {MAX_ROWS:,} rows. Please split it into '
                f'smaller uploads.'
            )
    return rows


# ── JSON ─────────────────────────────────────────────────────────────────────

def _parse_json(spec, file_obj):
    payload = file_obj.read()
    if isinstance(payload, bytes):
        payload = _decode(payload)

    try:
        document = json.loads(payload)
    except Exception as exc:
        raise ParseError(f'This file is not valid JSON. ({exc})')

    # Accept the full envelope or a bare array of row objects.
    if isinstance(document, dict):
        raw_rows = document.get('rows')
        if raw_rows is None:
            raise ParseError(
                'The JSON has no "rows" array. Fill the "rows" array of the '
                'downloaded template, or upload a plain array of row objects.'
            )
    elif isinstance(document, list):
        raw_rows = document
    else:
        raise ParseError(
            'Expected a JSON object with a "rows" array, or a JSON array of rows.'
        )

    if not isinstance(raw_rows, list):
        raise ParseError('"rows" must be an array.')
    if len(raw_rows) > MAX_ROWS:
        raise ParseError(
            f'This file has more than {MAX_ROWS:,} rows. Please split it into '
            f'smaller uploads.'
        )

    lookup = _header_lookup(spec)
    rows = []
    for index, entry in enumerate(raw_rows, start=1):
        if not isinstance(entry, dict):
            raise ParseError(
                f'Row {index} of "rows" is not an object. Every row must be a '
                f'JSON object of column keys and values.'
            )
        values = {}
        for raw_key, value in entry.items():
            key = lookup.get(_normalise_header(raw_key))
            if key is not None:
                values[key] = value
        if _is_blank(values):
            continue
        rows.append(ParsedRow(row_number=index, values=values))

    return rows
