from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from io import BytesIO
from django.http import HttpResponse


class DailySiteRequisitionExcelExportUtil:

    COLUMNS = ['Project', 'ERP Requisition No.', 'Description', 'Amount', 'Paid', 'Due', 'Approved Amount', 'Remarks']
    NUM_COLS = len(COLUMNS)

    COL_PROJECT     = 1
    COL_REQ_NO      = 2
    COL_DESCRIPTION = 3
    COL_AMOUNT      = 4
    COL_PAID        = 5
    COL_DUE         = 6
    COL_APPROVED    = 7
    COL_REMARKS     = 8

    TITLE_FONT    = Font(name='Calibri', size=14, bold=True)
    SUBTITLE_FONT = Font(name='Calibri', size=11)
    INFO_FONT     = Font(name='Calibri', size=9)
    INFO_BOLD     = Font(name='Calibri', size=9, bold=True)
    SECTION_FONT  = Font(name='Calibri', size=9,  bold=True)
    HEADER_FONT   = Font(name='Calibri', size=8,  bold=True)
    CELL_FONT     = Font(name='Calibri', size=8)
    TOTAL_FONT    = Font(name='Calibri', size=8,  bold=True)

    CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
    LEFT   = Alignment(horizontal='left',   vertical='center', wrap_text=True)
    RIGHT  = Alignment(horizontal='right',  vertical='center', wrap_text=True)

    _THIN       = Side(style='thin', color='BFBFBF')
    THIN_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

    SECTION_FILL = PatternFill(fill_type='solid', fgColor='D3D3D3')
    HEADER_FILL  = PatternFill(fill_type='solid', fgColor='D3D3D3')
    ALT_FILL     = PatternFill(fill_type='solid', fgColor='F2F2F2')
    TOTAL_FILL   = PatternFill(fill_type='solid', fgColor='D9E2F3')
    YELLOW_FILL  = PatternFill(fill_type='solid', fgColor='FFFF00')

    NUMBER_FORMAT = '#,##0'

    def __init__(self, title, sub_title, date, project_names, added_by):
        self.title = title
        self.sub_title = sub_title
        self.date = date
        self.project_names = project_names
        self.added_by = added_by
        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = 'Daily Site Requisition'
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

    def _style_merged_row(self, row, c1, c2, fill=None):
        """Apply border (and optional fill) to every cell in a merged row range."""
        for col in range(c1, c2 + 1):
            cell = self.ws.cell(row=row, column=col)
            cell.border = self.THIN_BORDER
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
        self._merge(self._row, self.COL_AMOUNT, self.NUM_COLS,
                    f"Project : {self.project_names}    QS : {self.added_by}",
                    font=self.INFO_BOLD, alignment=self.RIGHT)
        self.ws.row_dimensions[self._row].height = 14
        self._row += 2  # +1 for the info row, +1 blank spacer

    def _write_col_headers(self):
        for col_idx, name in enumerate(self.COLUMNS, start=1):
            self._cell(self._row, col_idx, name,
                       font=self.HEADER_FONT, alignment=self.CENTER,
                       fill=self.HEADER_FILL, border=self.THIN_BORDER)
        self.ws.row_dimensions[self._row].height = 28
        self._row += 1
        self.ws.freeze_panes = f'A{self._row}'  # keep title + col-headers frozen

    def _write_section_header(self, text):
        self._merge(self._row, 1, self.NUM_COLS, f"Requisition for {text}",
                    font=self.SECTION_FONT, alignment=self.CENTER, fill=self.SECTION_FILL)
        self._style_merged_row(self._row, 1, self.NUM_COLS)
        self.ws.row_dimensions[self._row].height = 14
        self._row += 1

    def _write_data_rows(self, line_items):
        first_row = self._row
        D = get_column_letter(self.COL_AMOUNT)
        E = get_column_letter(self.COL_PAID)
        for idx, item in enumerate(line_items):
            r = self._row
            fill = None if idx % 2 == 0 else self.ALT_FILL
            amount   = float(item.get('amount')          or 0)
            paid     = float(item.get('paid')            or 0)
            approved = float(item.get('approved_amount') or 0)
            row_data = [
                (self.COL_PROJECT,     item.get('project_name', '')   or '', self.LEFT,   None),
                (self.COL_REQ_NO,      item.get('requisition_no', '') or '', self.CENTER, None),
                (self.COL_DESCRIPTION, item.get('description', '')    or '', self.LEFT,   None),
                (self.COL_AMOUNT,      amount,                               self.CENTER, self.NUMBER_FORMAT),
                (self.COL_PAID,        paid     if paid     else None,       self.CENTER, self.NUMBER_FORMAT),
                (self.COL_DUE,         f"={D}{r}-{E}{r}",                    self.CENTER, self.NUMBER_FORMAT),
                (self.COL_APPROVED,    approved if approved else None,       self.CENTER, self.NUMBER_FORMAT),
                (self.COL_REMARKS,     item.get('remarks', '') or '',        self.CENTER, None),
            ]
            for col, val, align, nf in row_data:
                self._cell(r, col, val, font=self.CELL_FONT, alignment=align,
                           fill=fill, border=self.THIN_BORDER, number_format=nf)
            self.ws.row_dimensions[r].height = 13
            self._row += 1
        return first_row, self._row - 1

    def _write_total_row(self, first_data_row, last_data_row):
        r  = self._row
        D  = get_column_letter(self.COL_AMOUNT)
        E  = get_column_letter(self.COL_PAID)
        G  = get_column_letter(self.COL_APPROVED)

        # Label spans cols 1-3, right-aligned
        self._merge(r, 1, 3, 'Total=',
                    font=self.TOTAL_FONT, alignment=self.RIGHT, fill=self.TOTAL_FILL)
        self._style_merged_row(r, 1, 3, fill=self.TOTAL_FILL)

        # Amount = SUM of data rows
        self._cell(r, self.COL_AMOUNT,
                   f"=SUM({D}{first_data_row}:{D}{last_data_row})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        # Paid = SUM of data rows
        self._cell(r, self.COL_PAID,
                   f"=SUM({E}{first_data_row}:{E}{last_data_row})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        # Due = Total Amount − Total Paid  (propagates from the two SUM cells above)
        self._cell(r, self.COL_DUE,
                   f"={D}{r}-{E}{r}",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        # Approved Amount = SUM of data rows (independent)
        self._cell(r, self.COL_APPROVED,
                   f"=SUM({G}{first_data_row}:{G}{last_data_row})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        self._cell(r, self.COL_REMARKS, None,
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER)

        self.ws.row_dimensions[r].height = 14
        self._row += 1
        return r

    def _write_grand_total_row(self, total_row_indices):
        r  = self._row
        D  = get_column_letter(self.COL_AMOUNT)
        E  = get_column_letter(self.COL_PAID)
        G  = get_column_letter(self.COL_APPROVED)

        amount_refs   = ','.join(f"{D}{t}" for t in total_row_indices)
        paid_refs     = ','.join(f"{E}{t}" for t in total_row_indices)
        approved_refs = ','.join(f"{G}{t}" for t in total_row_indices)

        # Label spans cols 1-3, right-aligned
        self._merge(r, 1, 3, 'Grand Total=',
                    font=self.TOTAL_FONT, alignment=self.RIGHT, fill=self.TOTAL_FILL)
        self._style_merged_row(r, 1, 3, fill=self.TOTAL_FILL)

        # Grand Amount = SUM of each group's Total= Amount cell
        self._cell(r, self.COL_AMOUNT,
                   f"=SUM({amount_refs})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        # Grand Paid = SUM of each group's Total= Paid cell
        self._cell(r, self.COL_PAID,
                   f"=SUM({paid_refs})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        # Grand Due = Grand Amount − Grand Paid  (yellow, as per design)
        self._cell(r, self.COL_DUE,
                   f"={D}{r}-{E}{r}",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.YELLOW_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        # Grand Approved = SUM of each group's Total= Approved cell (independent)
        self._cell(r, self.COL_APPROVED,
                   f"=SUM({approved_refs})",
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER, number_format=self.NUMBER_FORMAT)
        self._cell(r, self.COL_REMARKS, None,
                   font=self.TOTAL_FONT, alignment=self.CENTER,
                   fill=self.TOTAL_FILL, border=self.THIN_BORDER)

        self.ws.row_dimensions[r].height = 14
        self._row += 1

    def _set_column_widths(self):
        widths = {1: 22, 2: 18, 3: 45, 4: 14, 5: 12, 6: 12, 7: 16, 8: 20}
        for col, w in widths.items():
            self.ws.column_dimensions[get_column_letter(col)].width = w

    # ── public API ────────────────────────────────────────────────────────────

    def build(self, grouped_data):
        header_groups = {k: v for k, v in grouped_data.items()
                         if not str(k).startswith('grand_total')}

        self._write_document_header()
        self._write_col_headers()

        total_row_indices = []
        for ht, group_data in header_groups.items():
            self._write_section_header(ht)
            line_items = group_data.get('line_items', [])
            if line_items:
                first, last = self._write_data_rows(line_items)
                total_row_idx = self._write_total_row(first, last)
                total_row_indices.append(total_row_idx)
            self._row += 1  # blank spacer between groups

        if total_row_indices:
            self._write_grand_total_row(total_row_indices)

        self._set_column_widths()
        return self

    def generate_excel(self, file_name):
        buffer = BytesIO()
        self.wb.save(buffer)
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{file_name}.xlsx"'
        return response
