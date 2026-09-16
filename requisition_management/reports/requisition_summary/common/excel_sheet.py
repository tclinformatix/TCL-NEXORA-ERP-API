"""
Workbook conventions shared by the requisition summary exports:

- every derived figure is a live formula (due, subtotals, totals, settled %), so the
  numbers stay consistent when someone edits an input cell;
- formula cells are locked (sheet protection without a password: it prevents
  accidental overwrites, not deliberate edits);
- the sheet prints on exactly one landscape page, with the particulars column
  taking whatever width the fixed columns leave.
"""
import math
from io import BytesIO

from django.http import HttpResponse
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from .one_page_pdf import content_disposition

FONT = 'Calibri'
TITLE_FONT = Font(name=FONT, size=14, bold=True)
SUBTITLE_FONT = Font(name=FONT, size=11)
INFO_FONT = Font(name=FONT, size=9)
HEADER_FONT = Font(name=FONT, size=9, bold=True)
CELL_FONT = Font(name=FONT, size=9)
TOTAL_FONT = Font(name=FONT, size=9, bold=True)
TOTAL_WHITE_FONT = Font(name=FONT, size=9, bold=True, color='FFFFFF')
HINT_FONT = Font(name=FONT, size=8, italic=True, color='7F7F7F')

CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
LEFT = Alignment(horizontal='left', vertical='center', wrap_text=True)
RIGHT = Alignment(horizontal='right', vertical='center', wrap_text=True)

_THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

HEADER_FILL = PatternFill(fill_type='solid', fgColor='E7E6E6')
ALT_FILL = PatternFill(fill_type='solid', fgColor='F7F7F7')
INPUT_FILL = PatternFill(fill_type='solid', fgColor='FFF9E6')
SECTION_FILL = PatternFill(fill_type='solid', fgColor='D3D3D3')
SUBTOTAL_FILL = PatternFill(fill_type='solid', fgColor='EDEDED')
AMOUNT_FILL = PatternFill(fill_type='solid', fgColor='FFEE8C')
PAID_FILL = PatternFill(fill_type='solid', fgColor='BFE3B4')
DUE_FILL = PatternFill(fill_type='solid', fgColor='F47174')

MONEY_FORMAT = '#,##0.00;[Red]-#,##0.00;"-"'
QTY_FORMAT = '#,##0.###;[Red]-#,##0.###;"-"'
PERCENT_FORMAT = '0.0%'

UNLOCKED = Protection(locked=False)

# Landscape A4 at fit-to-page holds roughly this many width units comfortably.
PRINT_WIDTH_UNITS = 200


def particulars_width(fixed_widths, minimum=48):
    return max(minimum, PRINT_WIDTH_UNITS - sum(fixed_widths))


def estimated_row_height(texts_and_widths, font_size=9, minimum=15):
    """openpyxl can't autofit wrapped rows; estimate lines from text length per column."""
    chars_per_unit = 1.15 * (11 / font_size)
    lines = 1
    for text, width in texts_and_widths:
        if not text:
            continue
        per_line = max(1, int(width * chars_per_unit) - 1)
        wrapped = sum(max(1, math.ceil(len(part) / per_line)) for part in str(text).split('\n'))
        lines = max(lines, wrapped)
    return max(minimum, round(lines * font_size * 1.35 + 4))


def cell(ws, row, col, value=None, font=CELL_FONT, alignment=CENTER, fill=None, number_format=None, editable=False):
    c = ws.cell(row=row, column=col, value=value)
    c.font = font
    c.alignment = alignment
    c.border = BORDER
    if fill:
        c.fill = fill
    if number_format:
        c.number_format = number_format
    if editable:
        c.protection = UNLOCKED
    return c


def merged(ws, row, first_col, last_col, value=None, font=CELL_FONT, alignment=CENTER, fill=None, border=True):
    ws.merge_cells(start_row=row, start_column=first_col, end_row=row, end_column=last_col)
    c = ws.cell(row=row, column=first_col, value=value)
    c.font = font
    c.alignment = alignment
    for col in range(first_col, last_col + 1):
        target = ws.cell(row=row, column=col)
        if border:
            target.border = BORDER
        if fill:
            target.fill = fill
    return c


def set_widths(ws, widths):
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width


def finish_sheet(ws, header_row, last_row, last_col, footer_text=''):
    """One-page landscape print, repeat header row, freeze panes, protect formulas."""
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.page_margins.left = ws.page_margins.right = 0.3
    ws.page_margins.top = 0.4
    ws.page_margins.bottom = 0.5
    ws.page_margins.header = ws.page_margins.footer = 0.2
    ws.print_options.horizontalCentered = True
    ws.print_area = f"A1:{get_column_letter(last_col)}{last_row}"
    if footer_text:
        ws.oddFooter.left.text = footer_text
        ws.oddFooter.left.size = 8
    ws.oddFooter.right.text = "Page &P of &N"
    ws.oddFooter.right.size = 8

    ws.protection.sheet = True
    ws.protection.formatCells = False
    ws.protection.formatColumns = False
    ws.protection.formatRows = False
    ws.protection.autoFilter = False
    ws.protection.sort = False


def excel_response(workbook, file_name):
    workbook.calculation.fullCalcOnLoad = True
    buffer = BytesIO()
    workbook.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = content_disposition(f'{file_name}.xlsx')
    return response
