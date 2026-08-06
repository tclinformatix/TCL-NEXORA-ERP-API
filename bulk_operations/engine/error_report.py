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


def _build_xlsx(job, spec, columns, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Errors'

    headers = ['Row', ERROR_HEADER, *[c.header for c in columns]]
    widths = [8, 70, *[c.width for c in columns]]

    sheet['A1'] = f'{spec.label} — rows that could not be imported'
    sheet['A1'].font = Font(bold=True, size=13)
    sheet['A2'] = (
        f'Job {job.pk} · {job.status_message or job.get_status_display()} · '
        f'correct the rows below, delete the "Error" column, then upload again.'
    )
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

    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()
