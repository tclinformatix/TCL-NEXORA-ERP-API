from decimal import Decimal

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from ..common import excel_sheet as xl


class DailySiteRequisitionExcelExportUtil:

    COLUMNS = ['Project', 'ERP Requisition No.', 'Item', 'Description', 'Staged Qty', 'Requested Qty', 'Unit',
               'Rate', 'Amount', 'Paid', 'Due', 'Approved Amount', 'Remarks']
    NUM_COLS = len(COLUMNS)

    COL_PROJECT     = 1
    COL_REQ_NO      = 2
    COL_ITEM        = 3
    COL_DESCRIPTION = 4
    COL_QTY         = 5
    COL_REQUESTED   = 6
    COL_UNIT        = 7
    COL_RATE        = 8
    COL_AMOUNT      = 9
    COL_PAID        = 10
    COL_DUE         = 11
    COL_APPROVED    = 12
    COL_REMARKS     = 13

    FIXED_WIDTHS = {
        COL_PROJECT: 16, COL_REQ_NO: 14, COL_ITEM: 18, COL_QTY: 9, COL_REQUESTED: 9, COL_UNIT: 6, COL_RATE: 10,
        COL_AMOUNT: 13, COL_PAID: 12, COL_DUE: 12, COL_APPROVED: 12, COL_REMARKS: 14,
    }
    SUM_COLUMNS = (COL_AMOUNT, COL_PAID, COL_DUE, COL_APPROVED)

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
        self.description_width = xl.particulars_width(self.FIXED_WIDTHS.values(), minimum=40)

    def _write_document_header(self):
        xl.merged(self.ws, self._row, 1, self.NUM_COLS, self.title, font=xl.TITLE_FONT, border=False)
        self.ws.row_dimensions[self._row].height = 22
        self._row += 1
        xl.merged(self.ws, self._row, 1, self.NUM_COLS, self.sub_title, font=xl.SUBTITLE_FONT, border=False)
        self._row += 1
        self.ws.cell(row=self._row, column=1, value=f"Date: {self.date}").font = xl.INFO_FONT
        xl.merged(self.ws, self._row, self.COL_QTY, self.NUM_COLS, f"Project: {self.project_names}",
                  font=xl.INFO_FONT, alignment=xl.RIGHT, border=False)
        self._row += 1
        self.ws.cell(row=self._row, column=1,
                     value="Tinted cells are inputs; amount (qty × rate), due and every total recalculate.").font = xl.HINT_FONT
        xl.merged(self.ws, self._row, self.COL_QTY, self.NUM_COLS, f"QS: {self.added_by}",
                  font=xl.INFO_FONT, alignment=xl.RIGHT, border=False)
        self._row += 2

    def _write_col_headers(self):
        for col, name in enumerate(self.COLUMNS, start=1):
            xl.cell(self.ws, self._row, col, name, font=xl.HEADER_FONT, fill=xl.HEADER_FILL)
        self.ws.row_dimensions[self._row].height = 30
        self._header_row = self._row
        self._row += 1

    def _write_section_header(self, text):
        xl.merged(self.ws, self._row, 1, self.NUM_COLS, text, font=xl.TOTAL_FONT, alignment=xl.LEFT, fill=xl.SECTION_FILL)
        self.ws.row_dimensions[self._row].height = 16
        self._row += 1

    def _write_data_rows(self, line_items):
        first = self._row
        letter = get_column_letter
        for index, item in enumerate(line_items):
            r = self._row
            fill = xl.ALT_FILL if index % 2 else None
            qty = Decimal(item['staged_quantity'] or 0)
            rate = Decimal(item['unit_price'] or 0)
            amount = Decimal(item['amount'] or 0)

            xl.cell(self.ws, r, self.COL_PROJECT, item['project_name'], alignment=xl.LEFT, fill=fill)
            xl.cell(self.ws, r, self.COL_REQ_NO, item['requisition_no'], fill=fill)
            xl.cell(self.ws, r, self.COL_ITEM, item['item_name'], alignment=xl.LEFT, fill=fill)
            xl.cell(self.ws, r, self.COL_DESCRIPTION, item['description'], alignment=xl.LEFT, fill=fill)
            xl.cell(self.ws, r, self.COL_QTY, float(qty), alignment=xl.RIGHT, fill=xl.INPUT_FILL,
                    number_format=xl.QTY_FORMAT, editable=True)
            xl.cell(self.ws, r, self.COL_REQUESTED, float(item['requisition_quantity'] or 0), alignment=xl.RIGHT,
                    fill=fill, number_format=xl.QTY_FORMAT)
            xl.cell(self.ws, r, self.COL_UNIT, item['unit'], fill=fill)
            xl.cell(self.ws, r, self.COL_RATE, float(rate), alignment=xl.RIGHT, fill=fill, number_format=xl.MONEY_FORMAT)

            # Amount is qty × rate only where that is what the system stored; lines priced
            # by their total keep the stored figure so the sheet never disagrees with the ERP.
            if rate > 0 and abs(qty * rate - amount) < Decimal('0.01'):
                amount_value = f"=ROUND({letter(self.COL_QTY)}{r}*{letter(self.COL_RATE)}{r},2)"
            else:
                amount_value = float(amount)
            xl.cell(self.ws, r, self.COL_AMOUNT, amount_value, alignment=xl.RIGHT, fill=fill, number_format=xl.MONEY_FORMAT)
            xl.cell(self.ws, r, self.COL_PAID, float(item['paid'] or 0), alignment=xl.RIGHT, fill=xl.INPUT_FILL,
                    number_format=xl.MONEY_FORMAT, editable=True)
            xl.cell(self.ws, r, self.COL_DUE, f"={letter(self.COL_AMOUNT)}{r}-{letter(self.COL_PAID)}{r}",
                    alignment=xl.RIGHT, fill=fill, number_format=xl.MONEY_FORMAT)
            xl.cell(self.ws, r, self.COL_APPROVED, float(item['approved_amount'] or 0), alignment=xl.RIGHT,
                    fill=xl.INPUT_FILL, number_format=xl.MONEY_FORMAT, editable=True)
            xl.cell(self.ws, r, self.COL_REMARKS, item['remarks'], alignment=xl.LEFT, fill=xl.INPUT_FILL, editable=True)
            self.ws.row_dimensions[r].height = xl.estimated_row_height([
                (item['description'], self.description_width),
                (item['item_name'], self.FIXED_WIDTHS[self.COL_ITEM]),
                (item['project_name'], self.FIXED_WIDTHS[self.COL_PROJECT]),
                (item['remarks'], self.FIXED_WIDTHS[self.COL_REMARKS]),
            ])
            self._row += 1
        return first, self._row - 1

    def _write_total_row(self, label, first, last, fill, grand=False):
        r = self._row
        xl.merged(self.ws, r, 1, self.COL_AMOUNT - 1, label, font=xl.TOTAL_FONT, alignment=xl.RIGHT, fill=fill)
        for col in self.SUM_COLUMNS:
            L = get_column_letter(col)
            # SUBTOTAL(9) skips other SUBTOTALs, so the grand total can span the section totals.
            formula = f"=SUBTOTAL(9,{L}{first}:{L}{last})"
            is_due = col == self.COL_DUE and grand
            xl.cell(self.ws, r, col, formula, font=xl.TOTAL_FONT, alignment=xl.RIGHT,
                    fill=xl.AMOUNT_FILL if is_due else fill, number_format=xl.MONEY_FORMAT)
        xl.cell(self.ws, r, self.COL_REMARKS, None, font=xl.TOTAL_FONT, fill=fill)
        self.ws.row_dimensions[r].height = 18
        self._row += 1

    def build(self, context):
        self._write_document_header()
        self._write_col_headers()
        body_first = self._row
        for section in context.get('sections', []):
            self._write_section_header(f"Requisition for {section['label']}")
            if section['line_items']:
                first, last = self._write_data_rows(section['line_items'])
                self._write_total_row('Total =', first, last, xl.SUBTOTAL_FILL)
        if self._row > body_first:
            self._write_total_row('Grand Total =', body_first, self._row - 1, None, grand=True)

        xl.set_widths(self.ws, {**self.FIXED_WIDTHS, self.COL_DESCRIPTION: self.description_width})
        xl.finish_sheet(self.ws, self._header_row, self._row - 1, self.NUM_COLS,
                        footer_text=f"{self.sub_title} · {self.date}")
        return self

    def generate_excel(self, file_name):
        return xl.excel_response(self.wb, file_name)
