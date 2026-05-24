from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from io import BytesIO
from django.http import HttpResponse


class TopSheetExcelExportUtil:

    COLUMNS = ['SL', 'Project', 'Particulars', 'Total Requisition Amount', 'Already Paid Amount', 'Total Requisition Due Amount', 'Remarks']
    NUM_COLS = len(COLUMNS)

    COL_SL          = 1
    COL_PROJECT     = 2
    COL_PARTICULARS = 3
    COL_AMOUNT      = 4
    COL_PAID        = 5
    COL_DUE         = 6
    COL_REMARKS     = 7

    TITLE_FONT    = Font(name='Calibri', size=14, bold=True)
    SUBTITLE_FONT = Font(name='Calibri', size=11)
    INFO_FONT     = Font(name='Calibri', size=9)
    HEADER_FONT   = Font(name='Calibri', size=8, bold=True)
    CELL_FONT     = Font(name='Calibri', size=8)
    TOTAL_FONT    = Font(name='Calibri', size=8, bold=True)

    CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
    LEFT   = Alignment(horizontal='left',   vertical='center', wrap_text=True)
    RIGHT  = Alignment(horizontal='right',  vertical='center', wrap_text=True)

    _THIN       = Side(style='thin', color='BFBFBF')
    THIN_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

    HEADER_FILL  = PatternFill(fill_type='solid', fgColor='FFFFFF')
    ALT_FILL     = PatternFill(fill_type='solid', fgColor='F2F2F2')
    TOTAL_FILL   = PatternFill(fill_type='solid', fgColor='FFFFFF')
    YELLOW_FILL  = PatternFill(fill_type='solid', fgColor='FFFF00')
    GREEN_FILL   = PatternFill(fill_type='solid', fgColor='8abf52')
    RED_FILL     = PatternFill(fill_type='solid', fgColor='FF0000')

    NUMBER_FORMAT = '#,##0'

    def __init__(self, title, sub_title, date):
        self.title = title
        self.sub_title = sub_title
        self.date = date
        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = 'Top Sheet'
        self._row = 1

    # ── low-level helpers ─────────────────────────────────────────────────────

    def _cell(self, row, col, value=None, font=None, alignment=None,
              fill=None, border=None, number_format=None):
        c = self.ws.cell(row=row, column=col, value=value)
        if font:          c.font = font
        if alignment:     c.alignment = alignment
        if fill:          c.fill = fill
        if border:        c.border = border
        if number_format: c.number_format = number_format
        return c

    def _merge(self, row, c1, c2, value=None, font=None, alignment=None, fill=None):
        self.ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)
        c = self.ws.cell(row=row, column=c1, value=value)
        if font:      c.font = font
        if alignment: c.alignment = alignment
        if fill:      c.fill = fill
        return c

    def _style_merged_row(self, row, c1, c2, fill=None, border=None):
        for col in range(c1, c2 + 1):
            cell = self.ws.cell(row=row, column=col)
            cell.border = border or self.THIN_BORDER
            if fill:
                cell.fill = fill

    # ── document sections ─────────────────────────────────────────────────────

    def _write_document_header(self):
        self._merge(self._row, 1, self.NUM_COLS, self.title,
                    font=self.TITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[self._row].height = 22
        self._row += 1

        self._merge(self._row, 1, self.NUM_COLS, self.sub_title,
                    font=self.SUBTITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[self._row].height = 16
        self._row += 1

        self._cell(self._row, 1, self.date, font=self.INFO_FONT, alignment=self.LEFT)
        self.ws.row_dimensions[self._row].height = 14
        self._row += 2  # +1 info row, +1 blank spacer

    def _write_col_headers(self):
        for col_idx, name in enumerate(self.COLUMNS, start=1):
            self._cell(self._row, col_idx, name,
                       font=self.HEADER_FONT, alignment=self.CENTER,
                       fill=self.HEADER_FILL, border=self.THIN_BORDER)
        self.ws.row_dimensions[self._row].height = 28
        self._row += 1
        self.ws.freeze_panes = f'A{self._row}'

    def _write_data_rows(self, table_data):
        first_row = self._row
        D = get_column_letter(self.COL_AMOUNT)
        E = get_column_letter(self.COL_PAID)

        for idx, item in enumerate(table_data):
            r = self._row
            fill = None if idx % 2 == 0 else self.ALT_FILL
            amount = float(item.get('total_requisition_amount') or 0)
            paid   = float(item.get('alread_paid_amount') or 0)

            row_data = [
                (self.COL_SL,          item.get('sl', ''),             self.CENTER, None),
                (self.COL_PROJECT,     item.get('project', '') or '',   self.LEFT,   None),
                (self.COL_PARTICULARS, item.get('particulars', '') or '', self.LEFT, None),
                (self.COL_AMOUNT,      amount if amount else None,      self.CENTER, self.NUMBER_FORMAT),
                (self.COL_PAID,        paid   if paid   else None,      self.CENTER, self.NUMBER_FORMAT),
                (self.COL_DUE,         f"={D}{r}-{E}{r}",              self.CENTER, self.NUMBER_FORMAT),
                (self.COL_REMARKS,     item.get('remarks', '') or '',   self.CENTER, None),
            ]
            for col, val, align, nf in row_data:
                self._cell(r, col, val, font=self.CELL_FONT, alignment=align,
                           fill=fill, border=self.THIN_BORDER, number_format=nf)
            self.ws.row_dimensions[r].height = 13
            self._row += 1

        return first_row, self._row - 1

    def _write_total_row(self, first_data_row, last_data_row):
        r = self._row
        D = get_column_letter(self.COL_AMOUNT)
        E = get_column_letter(self.COL_PAID)

        # Label spans SL + Project + Particulars, center-aligned
        self._merge(r, self.COL_SL, self.COL_PARTICULARS, 'Total Amount',
                    font=self.TOTAL_FONT, alignment=self.CENTER, fill=self.TOTAL_FILL)
        self._style_merged_row(r, self.COL_SL, self.COL_PARTICULARS, fill=self.TOTAL_FILL)

        # Total Requisition Amount — Yellow
        self._cell(r, self.COL_AMOUNT,
                   f"=SUM({D}{first_data_row}:{D}{last_data_row})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.YELLOW_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)

        # Already Paid Amount — Green
        self._cell(r, self.COL_PAID,
                   f"=SUM({E}{first_data_row}:{E}{last_data_row})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.GREEN_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)

        # Total Requisition Due Amount = Amount - Paid — Red (white text via font color)
        red_font = Font(name='Calibri', size=8, bold=True, color='FFFFFF')
        self._cell(r, self.COL_DUE,
                   f"={D}{r}-{E}{r}",
                   font=red_font, alignment=self.CENTER,
                   fill=self.RED_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)

        # Remarks
        self._cell(r, self.COL_REMARKS, None,
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER)

        self.ws.row_dimensions[r].height = 14
        self._row += 1

    def _set_column_widths(self):
        widths = {1: 6, 2: 22, 3: 50, 4: 22, 5: 20, 6: 24, 7: 22}
        for col, w in widths.items():
            self.ws.column_dimensions[get_column_letter(col)].width = w

    # ── public API ────────────────────────────────────────────────────────────

    def build(self, context):
        table_data = context.get('table_data', [])

        self._write_document_header()
        self._write_col_headers()

        if table_data:
            first, last = self._write_data_rows(table_data)
            self._write_total_row(first, last)

        self._set_column_widths()
        return self

    def generate_excel(self, file_name):
        buffer = BytesIO()
        self.wb.save(buffer)
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{file_name}.xlsx"'
        return response
