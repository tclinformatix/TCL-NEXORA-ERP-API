from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from ..common import excel_sheet as xl


class TopSheetExcelExportUtil:

    COLUMNS = ['SL', 'Project', 'Particulars', 'Total Requisition Amount', 'Already Paid Amount',
               'Total Requisition Due Amount', 'Settled %', 'Remarks']
    NUM_COLS = len(COLUMNS)

    COL_SL          = 1
    COL_PROJECT     = 2
    COL_PARTICULARS = 3
    COL_AMOUNT      = 4
    COL_PAID        = 5
    COL_DUE         = 6
    COL_SETTLED     = 7
    COL_REMARKS     = 8

    FIXED_WIDTHS = {COL_SL: 5, COL_PROJECT: 20, COL_AMOUNT: 16, COL_PAID: 15, COL_DUE: 16, COL_SETTLED: 9, COL_REMARKS: 18}

    def __init__(self, title, sub_title, date):
        self.title = title
        self.sub_title = sub_title
        self.date = date
        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = 'Top Sheet'
        self._row = 1
        self.particulars_width = xl.particulars_width(self.FIXED_WIDTHS.values())

    def _write_document_header(self):
        xl.merged(self.ws, self._row, 1, self.NUM_COLS, self.title, font=xl.TITLE_FONT, border=False)
        self.ws.row_dimensions[self._row].height = 22
        self._row += 1
        xl.merged(self.ws, self._row, 1, self.NUM_COLS, self.sub_title, font=xl.SUBTITLE_FONT, border=False)
        self.ws.row_dimensions[self._row].height = 16
        self._row += 1
        info = self.ws.cell(row=self._row, column=1, value=f"Date: {self.date}")
        info.font = xl.INFO_FONT
        hint = self.ws.cell(row=self._row, column=self.COL_AMOUNT,
                            value="Tinted cells are inputs; due, totals and settled % recalculate.")
        hint.font = xl.HINT_FONT
        self._row += 2

    def _write_col_headers(self):
        for col, name in enumerate(self.COLUMNS, start=1):
            xl.cell(self.ws, self._row, col, name, font=xl.HEADER_FONT, fill=xl.HEADER_FILL)
        self.ws.row_dimensions[self._row].height = 30
        self._header_row = self._row
        self._row += 1

    def _write_data_rows(self, table_data):
        first = self._row
        D, E = get_column_letter(self.COL_AMOUNT), get_column_letter(self.COL_PAID)
        for index, item in enumerate(table_data):
            r = self._row
            fill = xl.ALT_FILL if index % 2 else None
            particulars = item.get('particulars', '') or ''
            project = item.get('project', '') or ''
            remarks = item.get('remarks', '') or ''
            xl.cell(self.ws, r, self.COL_SL, item.get('sl', index + 1), fill=fill)
            xl.cell(self.ws, r, self.COL_PROJECT, project, alignment=xl.LEFT, fill=fill)
            xl.cell(self.ws, r, self.COL_PARTICULARS, particulars, alignment=xl.LEFT, fill=fill)
            xl.cell(self.ws, r, self.COL_AMOUNT, float(item.get('total_requisition_amount') or 0),
                    alignment=xl.RIGHT, fill=xl.INPUT_FILL, number_format=xl.MONEY_FORMAT, editable=True)
            xl.cell(self.ws, r, self.COL_PAID, float(item.get('alread_paid_amount') or 0),
                    alignment=xl.RIGHT, fill=xl.INPUT_FILL, number_format=xl.MONEY_FORMAT, editable=True)
            xl.cell(self.ws, r, self.COL_DUE, f"={D}{r}-{E}{r}", alignment=xl.RIGHT, fill=fill, number_format=xl.MONEY_FORMAT)
            xl.cell(self.ws, r, self.COL_SETTLED, f"=IFERROR({E}{r}/{D}{r},0)", fill=fill, number_format=xl.PERCENT_FORMAT)
            xl.cell(self.ws, r, self.COL_REMARKS, remarks, alignment=xl.LEFT, fill=xl.INPUT_FILL, editable=True)
            self.ws.row_dimensions[r].height = xl.estimated_row_height([
                (particulars, self.particulars_width),
                (project, self.FIXED_WIDTHS[self.COL_PROJECT]),
                (remarks, self.FIXED_WIDTHS[self.COL_REMARKS]),
            ])
            self._row += 1
        return first, self._row - 1

    def _write_total_row(self, first, last):
        r = self._row
        D, E, F = (get_column_letter(c) for c in (self.COL_AMOUNT, self.COL_PAID, self.COL_DUE))
        xl.merged(self.ws, r, self.COL_SL, self.COL_PARTICULARS, 'Total Amount', font=xl.TOTAL_FONT)
        xl.cell(self.ws, r, self.COL_AMOUNT, f"=SUM({D}{first}:{D}{last})", font=xl.TOTAL_FONT, alignment=xl.RIGHT,
                fill=xl.AMOUNT_FILL, number_format=xl.MONEY_FORMAT)
        xl.cell(self.ws, r, self.COL_PAID, f"=SUM({E}{first}:{E}{last})", font=xl.TOTAL_FONT, alignment=xl.RIGHT,
                fill=xl.PAID_FILL, number_format=xl.MONEY_FORMAT)
        xl.cell(self.ws, r, self.COL_DUE, f"=SUM({F}{first}:{F}{last})", font=xl.TOTAL_WHITE_FONT, alignment=xl.RIGHT,
                fill=xl.DUE_FILL, number_format=xl.MONEY_FORMAT)
        xl.cell(self.ws, r, self.COL_SETTLED, f"=IFERROR({E}{r}/{D}{r},0)", font=xl.TOTAL_FONT, number_format=xl.PERCENT_FORMAT)
        xl.cell(self.ws, r, self.COL_REMARKS, None, font=xl.TOTAL_FONT, fill=xl.SECTION_FILL)
        self.ws.row_dimensions[r].height = 18
        self._row += 1

    def build(self, context):
        table_data = context.get('table_data', [])
        self._write_document_header()
        self._write_col_headers()
        if table_data:
            first, last = self._write_data_rows(table_data)
            self._write_total_row(first, last)
        xl.set_widths(self.ws, {**self.FIXED_WIDTHS, self.COL_PARTICULARS: self.particulars_width})
        xl.finish_sheet(self.ws, self._header_row, self._row - 1, self.NUM_COLS,
                        footer_text=f"{self.sub_title} · {self.date}")
        return self

    def generate_excel(self, file_name):
        return xl.excel_response(self.wb, file_name)
