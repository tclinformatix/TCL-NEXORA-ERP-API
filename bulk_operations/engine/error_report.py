"""
Downloadable error report: the failed rows, plus why, in a file you can fix.

This closes the loop that the existing HRM bulk uploads leave open. There, the
failure list lives only in an HTTP response body — refresh the page and it is
gone, and the user is left re-deriving which of 400 rows were rejected. Here the
report is generated from `BulkUploadJobRow`, so it is available for as long as the
job exists.

The report is deliberately shaped like the template (same headers, same order)
with one `Error` column prepended, so the fix-and-re-upload loop is: download,
correct the rows, delete the Error column, upload.
"""
import csv
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..constants import UploadFormat
from ..models import BulkUploadJobRow
from ..templates_engine.xlsx_builder import _safe_sheet_title

ERROR_HEADER = 'Error — fix these, then delete this column'

_HEADER_FILL = PatternFill('solid', start_color='D9D9D9', end_color='D9D9D9')
_ERROR_FILL = PatternFill('solid', start_color='FFC7CE', end_color='FFC7CE')
_BOLD = Font(bold=True)
_RED = Font(bold=True, color='9C0006')


def failed_rows(job):
    """Rows the user needs to act on: invalid, or valid but failed at commit."""
    from django.db.models import Q

    from ..constants import RowCommitState

    return (
        BulkUploadJobRow.objects
        .filter(job=job)
        .filter(Q(is_valid=False) | Q(commit_state=RowCommitState.FAILED))
        .order_by('row_number')
    )


def build_error_report(job, spec, upload_format=None):
    """Return `(bytes, extension)` for the report."""
    fmt = str(upload_format or job.upload_format)
    rows = list(failed_rows(job))

    if spec.is_sectioned:
        if fmt == UploadFormat.CSV.value:
            return _build_csv_sectioned(spec, rows), 'csv'
        return _build_xlsx_sectioned(job, spec, rows), 'xlsx'

    columns = [c for c in spec.columns if c.is_input]
    if fmt == UploadFormat.CSV.value:
        return _build_csv(spec, columns, rows), 'csv'
    # JSON uploads get a spreadsheet too — it is the format people actually fix
    # rows in, and the report is for humans, not for re-parsing.
    return _build_xlsx(job, spec, columns, rows), 'xlsx'


def _row_values(row, columns):
    """Prefer what the user typed, so their own text comes back to them."""
    raw = row.raw or {}
    normalized = row.normalized or {}
    values = []
    for column in columns:
        value = raw.get(column.key)
        if value is None:
            value = normalized.get(column.key)
        values.append('' if value is None else value)
    return values


def _build_csv(spec, columns, rows):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n')
    writer.writerow(['Row', ERROR_HEADER, *[c.header for c in columns]])
    for row in rows:
        writer.writerow([
            row.row_number, row.error_text, *_row_values(row, columns),
        ])
    return buffer.getvalue().encode('utf-8-sig')


def _build_csv_sectioned(spec, rows):
    """
    One flat table for a sectioned spec's failures, disambiguated two ways: a
    Sheet column naming which section each row is from, and every section's
    columns prefixed with its sheet title so the same key on two sheets (e.g.
    both naming a "Type" column) never collides in the header row.
    """
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n')

    section_columns = {
        section.key: [c for c in section.columns if c.is_input]
        for section in spec.sections
    }
    headers = ['Row', 'Sheet', ERROR_HEADER]
    for section in spec.sections:
        headers.extend(f'{section.title}: {c.header}' for c in section_columns[section.key])
    writer.writerow(headers)

    for row in rows:
        section = spec.section(row.section)
        section_title = section.title if section else row.section
        line = [row.row_number, section_title, row.error_text]
        for candidate in spec.sections:
            columns = section_columns[candidate.key]
            if candidate.key == row.section:
                line.extend(_row_values(row, columns))
            else:
                line.extend([''] * len(columns))
        writer.writerow(line)

    return buffer.getvalue().encode('utf-8-sig')


def _write_error_sheet(sheet, title_text, subtitle_text, columns, rows):
    headers = ['Row', ERROR_HEADER, *[c.header for c in columns]]
    widths = [8, 70, *[c.width for c in columns]]

    sheet['A1'] = title_text
    sheet['A1'].font = Font(bold=True, size=13)
    sheet['A2'] = subtitle_text
    sheet['A2'].font = Font(size=9, color='7F7F7F')

    header_row = 4
    for index, (header, width) in enumerate(zip(headers, widths), start=1):
        cell = sheet.cell(row=header_row, column=index)
        cell.value = header
        cell.font = _RED if index == 2 else _BOLD
        cell.fill = _ERROR_FILL if index == 2 else _HEADER_FILL
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        sheet.column_dimensions[get_column_letter(index)].width = width

    for offset, row in enumerate(rows, start=header_row + 1):
        sheet.cell(row=offset, column=1).value = row.row_number
        error_cell = sheet.cell(row=offset, column=2)
        error_cell.value = row.error_text
        error_cell.alignment = Alignment(wrap_text=True, vertical='top')
        for index, value in enumerate(_row_values(row, columns), start=3):
            sheet.cell(row=offset, column=index).value = value

    sheet.freeze_panes = f'A{header_row + 1}'


def _build_xlsx(job, spec, columns, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Errors'
    _write_error_sheet(
        sheet,
        f'{spec.label} — rows that could not be imported',
        f'Job {job.pk} · {job.status_message or job.get_status_display()} · '
        f'correct the rows below, delete the "Error" column, then upload again.',
        columns, rows,
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def _build_xlsx_sectioned(job, spec, rows):
    """One report sheet per section, so each keeps its own column set."""
    workbook = Workbook()
    workbook.remove(workbook.active)

    rows_by_section = {}
    for row in rows:
        rows_by_section.setdefault(row.section, []).append(row)

    used_titles = set()
    for section in spec.sections:
        columns = [c for c in section.columns if c.is_input]
        sheet = workbook.create_sheet(title=_safe_sheet_title(section.title, used_titles))
        _write_error_sheet(
            sheet,
            f'{spec.label} — {section.title} — rows that could not be imported',
            f'Job {job.pk} · {job.status_message or job.get_status_display()} · '
            f'correct the rows below, delete the "Error" column, then upload again.',
            columns, rows_by_section.get(section.key, []),
        )

    if not workbook.worksheets:
        workbook.create_sheet(title='Errors')

    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()
