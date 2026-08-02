"""
Uploaded file → list of raw rows, for all three formats.

Two rules the rest of the engine depends on:

* **`row_number` is the number the user sees in their own file.** For Excel that
  is the real sheet row; for CSV/JSON it is the 1-based position within the data.
  Every error message quotes it, so an off-by-one here makes every message a lie.

* **Columns are matched by header, not position.** Users reorder and hide columns.
  Matching on a normalised header also lets us silently drop the display-only
  helper columns the Excel template adds.
"""
import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, field

from ..constants import MAX_ROWS, UploadFormat
from ..templates_engine.csv_builder import DATA_MEMBER_SUFFIX
from ..templates_engine.xlsx_builder import DATA_START_ROW, HEADER_ROW

_NON_ALNUM = re.compile(r'[^a-z0-9]+')


class ParseError(Exception):
    """The file could not be read at all — a job-level failure, not a row error."""


@dataclass
class ParsedRow:
    row_number: int
    values: dict = field(default_factory=dict)   # column key -> raw cell value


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


def parse_upload(spec, file_obj, upload_format):
    """
    Read an uploaded file into `[ParsedRow, ...]`.

    Raises ParseError for anything that makes the file unusable; individual bad
    *values* are not this function's problem — they surface as row errors during
    validation, so the user sees all of them at once.
    """
    fmt = str(upload_format)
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

        header_row = None
        for row in sheet.iter_rows(
            min_row=1, max_row=HEADER_ROW + 5, values_only=True,
        ):
            if row is None:
                continue
            matches = sum(
                1 for cell in row if _normalise_header(cell) in lookup
            )
            if matches >= max(1, min(2, len(lookup))):
                header_row = row
                break

        if header_row is None:
            raise ParseError(
                'Could not find the header row. Do not delete or rename the '
                'header row of the downloaded template.'
            )

        # position -> column key, skipping unknown and display-only columns
        mapping = {}
        for index, cell in enumerate(header_row):
            token = _normalise_header(cell)
            if not token or token in computed:
                continue
            key = lookup.get(token)
            if key is not None:
                mapping[index] = key

        if not mapping:
            raise ParseError(
                'None of the columns in this file match the template. Please '
                'download a fresh template and fill that in.'
            )

        rows = []
        for offset, raw in enumerate(
            sheet.iter_rows(min_row=DATA_START_ROW, values_only=True)
        ):
            if raw is None:
                continue
            values = {
                key: raw[index] if index < len(raw) else None
                for index, key in mapping.items()
            }
            if _is_blank(values):
                continue
            rows.append(ParsedRow(row_number=DATA_START_ROW + offset, values=values))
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

    reader = csv.reader(io.StringIO(text, newline=''), dialect)
    lookup = _header_lookup(spec)
    computed = _computed_headers(spec)

    mapping = None
    rows = []
    data_index = 0
    for raw in reader:
        if mapping is None:
            matches = sum(1 for cell in raw if _normalise_header(cell) in lookup)
            if matches >= max(1, min(2, len(lookup))):
                mapping = {}
                for index, cell in enumerate(raw):
                    token = _normalise_header(cell)
                    if not token or token in computed:
                        continue
                    key = lookup.get(token)
                    if key is not None:
                        mapping[index] = key
            continue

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

    if mapping is None:
        raise ParseError(
            'Could not find a header row matching the template. Keep the header '
            'row from the downloaded CSV.'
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
