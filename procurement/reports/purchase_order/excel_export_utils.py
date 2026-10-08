from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from requisition_management.reports.requisition.excel_export_utils import RequisitionExcelExportUtil


class PurchaseOrderExcelExportUtil(RequisitionExcelExportUtil):
    """Formula-driven Purchase Order workbook.

    Every derived cell is a live Excel formula referencing the cells it depends on,
    so changing a quantity or a rate re-flows the line, the totals row and the
    summary block. The formulas mirror ``recalculate_po_totals`` exactly — note
    that AIT is *withheld*, i.e. subtracted, not added:

        gross      = qty * unit_price
        vat_amt    = (gross - discount) * vat_pct / 100
        ait_amt    = (gross - discount) * ait_pct / 100
        line_total = gross - discount + vat_amt - ait_amt

        subtotal    = SUM(gross)          <- the base, not SUM(line_total)
        grand_total = subtotal - SUM(line discount) + SUM(vat) - SUM(ait)
                      ± each PO-level adjustment

    Each adjustment appears exactly once in the summary. The line discounts are already
    inside each Line Total, so the summary starts from the gross subtotal — never from
    SUM(line_total) — or they would be taken off twice.
    """

    # Column positions (1-indexed). Excel is not width-constrained the way portrait
    # A4 is, so the percentages get their own columns here — that is what lets the
    # tax amounts be formulas instead of frozen literals.
    COL_SL, COL_ITEM, COL_DESC, COL_UOM = 1, 2, 3, 4
    COL_QTY, COL_UNIT_PRICE, COL_GROSS = 5, 6, 7
    COL_VAT_PCT, COL_VAT_AMT = 8, 9
    COL_AIT_PCT, COL_AIT_AMT = 10, 11
    COL_DISCOUNT, COL_LINE_TOTAL = 12, 13
    TOTAL_COLS = 13

    COLUMN_NAMES = [
        'S/L', 'Item', 'Description', 'UoM', 'Quantity', 'Unit Price', 'Total',
        'VAT %', 'VAT Amount', 'AIT %', 'AIT Amount', 'Discount', 'Line Total',
    ]

    NUMBER_FORMAT = '#,##0.000'
    PERCENT_FORMAT = '#,##0.000'

    WRAP_TOP = Alignment(horizontal='left', vertical='top', wrap_text=True)

    HEADER_FILL = PatternFill('solid', fgColor='D3D3D3')
    TOTAL_FILL = PatternFill('solid', fgColor='D9E2F3')
    GRAND_TOTAL_FILL = PatternFill('solid', fgColor='FFF2CC')

    # Delivery details sit side by side on one row; remarks span the full width last.
    INFO_ROW_3UP_KEYS = ('contact_person', 'contact_no', 'delivery_address')
    INFO_FULL_WIDTH_KEYS = ('remarks',)

    THIN = Side(style='thin', color='BFBFBF')
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

    def __init__(self, title, sub_header):
        super().__init__(title=title, sub_header=sub_header)
        self.ws.title = 'Purchase Order'

    def _info_cell(self, row, col, value, font, alignment):
        cell = self._write_cell(row, col, value, font=font, alignment=alignment)
        cell.border = self.BORDER
        return cell

    def _border_range(self, row, col_start, col_end):
        for c in range(col_start, col_end + 1):
            self.ws.cell(row=row, column=c).border = self.BORDER

    def _write_info_table(self, info_data, header_name, total_cols):
        """Override: bordered like a table, delivery details three across, remarks last."""
        self._write_section_header(header_name, total_cols)

        pairs = [(k, v) for k, v in info_data.items()
                 if k not in self.INFO_ROW_3UP_KEYS and k not in self.INFO_FULL_WIDTH_KEYS]
        three_up = [(k, info_data[k]) for k in self.INFO_ROW_3UP_KEYS if k in info_data]
        full = [(k, info_data[k]) for k in self.INFO_FULL_WIDTH_KEYS if k in info_data]

        def label(key):
            return key.replace('_', ' ').title()

        def text(val):
            return str(val) if val is not None else ''

        # Two key/value pairs per row, split down the middle of the sheet.
        half = max(total_cols // 2, 2)
        for i in range(0, len(pairs), 2):
            r = self._current_row
            k1, v1 = pairs[i]
            self._info_cell(r, 1, label(k1), self.INFO_KEY_FONT, self.RIGHT)
            self.ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=half)
            self._info_cell(r, 2, text(v1), self.INFO_VALUE_FONT, self.LEFT)
            self._border_range(r, 2, half)

            if i + 1 < len(pairs):
                k2, v2 = pairs[i + 1]
                self._info_cell(r, half + 1, label(k2), self.INFO_KEY_FONT, self.RIGHT)
                self.ws.merge_cells(start_row=r, start_column=half + 2,
                                    end_row=r, end_column=total_cols)
                self._info_cell(r, half + 2, text(v2), self.INFO_VALUE_FONT, self.LEFT)
                self._border_range(r, half + 2, total_cols)
            else:
                self._border_range(r, half + 1, total_cols)

            self.ws.row_dimensions[r].height = 14
            self._current_row += 1

        # Delivery contact person | contact no | delivery address, side by side.
        if three_up:
            r = self._current_row
            width = total_cols // 3          # 4 columns per block on a 13-col sheet
            for n, (key, val) in enumerate(three_up):
                kc = n * width + 1
                vc = kc + 1
                end = kc + width - 1 if n < len(three_up) - 1 else total_cols
                self._info_cell(r, kc, label(key), self.INFO_KEY_FONT, self.RIGHT)
                self.ws.merge_cells(start_row=r, start_column=vc, end_row=r, end_column=end)
                self._info_cell(r, vc, text(val), self.INFO_VALUE_FONT, self.WRAP_TOP)
                self._border_range(r, vc, end)
            self.ws.row_dimensions[r].height = 26
            self._current_row += 1

        # Remarks last, spanning every column after the label.
        for key, val in full:
            r = self._current_row
            self._info_cell(r, 1, label(key), self.INFO_KEY_FONT, self.RIGHT)
            self.ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=total_cols)
            self._info_cell(r, 2, text(val), self.INFO_VALUE_FONT, self.WRAP_TOP)
            self._border_range(r, 2, total_cols)
            length = len(text(val))
            self.ws.row_dimensions[r].height = max(14, min(90, 14 * (length // 110 + 1)))
            self._current_row += 1

        self._current_row += 1

    # ── line items, with live formulas ──────────────────────────────────────

    def _write_line_items_table(self, column_names, line_items, header_name, totals=None,
                                sum_quantity=True):
        """Override: the base class writes frozen literals; a PO needs live formulas."""
        self._write_section_header(header_name, self.TOTAL_COLS)

        for col_idx, col_name in enumerate(self.COLUMN_NAMES, start=1):
            cell = self._write_cell(self._current_row, col_idx, col_name,
                                    font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        self.ws.row_dimensions[self._current_row].height = 28
        self._current_row += 1

        first_data_row = self._current_row

        for idx, line in enumerate(line_items, start=1):
            r = self._current_row
            qty = get_column_letter(self.COL_QTY)
            price = get_column_letter(self.COL_UNIT_PRICE)
            gross = get_column_letter(self.COL_GROSS)
            vat_p = get_column_letter(self.COL_VAT_PCT)
            vat_a = get_column_letter(self.COL_VAT_AMT)
            ait_p = get_column_letter(self.COL_AIT_PCT)
            ait_a = get_column_letter(self.COL_AIT_AMT)
            disc = get_column_letter(self.COL_DISCOUNT)

            cells = [
                (self.COL_SL, idx, self.CENTER, None),
                # item_name carries "Name\nCategory / Sub-category", so it must wrap.
                (self.COL_ITEM, line.get('item_name') or '', self.WRAP_TOP, None),
                (self.COL_DESC, line.get('description') or '', self.LEFT, None),
                (self.COL_UOM, line.get('uom') or '', self.CENTER, None),
                (self.COL_QTY, line.get('ordered_quantity'), self.RIGHT, self.NUMBER_FORMAT),
                (self.COL_UNIT_PRICE, line.get('unit_price'), self.RIGHT, self.NUMBER_FORMAT),
                (self.COL_GROSS, f'=ROUND({qty}{r}*{price}{r},3)', self.RIGHT, self.NUMBER_FORMAT),
                (self.COL_VAT_PCT, line.get('vat_percentage'), self.RIGHT, self.PERCENT_FORMAT),
                (self.COL_VAT_AMT, f'=ROUND(({gross}{r}-{disc}{r})*{vat_p}{r}/100,3)', self.RIGHT, self.NUMBER_FORMAT),
                (self.COL_AIT_PCT, line.get('ait_percentage'), self.RIGHT, self.PERCENT_FORMAT),
                (self.COL_AIT_AMT, f'=ROUND(({gross}{r}-{disc}{r})*{ait_p}{r}/100,3)', self.RIGHT, self.NUMBER_FORMAT),
                (self.COL_DISCOUNT, line.get('discount_amount'), self.RIGHT, self.NUMBER_FORMAT),
                # AIT is withheld -> subtracted, matching recalculate_po_totals.
                (self.COL_LINE_TOTAL,
                 f'=ROUND({gross}{r}+{vat_a}{r}-{ait_a}{r}-{disc}{r},3)',
                 self.RIGHT, self.NUMBER_FORMAT),
            ]
            for col, value, align, fmt in cells:
                cell = self._write_cell(r, col, value, font=self.CELL_FONT, alignment=align)
                if fmt:
                    cell.number_format = fmt
            # Two lines when the item carries a classification, one when it doesn't.
            self.ws.row_dimensions[r].height = (
                24 if '\n' in str(line.get('item_name') or '') else 14
            )
            self._current_row += 1

        last_data_row = self._current_row - 1
        self._write_totals_row(first_data_row, last_data_row, sum_quantity=sum_quantity)
        self._current_row += 1
        return first_data_row, last_data_row

    def _write_totals_row(self, first_data_row, last_data_row, sum_quantity=True):
        r = self._current_row

        # When quantities are summable the label has to stop short of the Quantity
        # column to leave room for the figure; otherwise it can run across it.
        label_end = self.COL_UOM if sum_quantity else self.COL_UNIT_PRICE
        self.ws.merge_cells(start_row=r, start_column=self.COL_SL,
                            end_row=r, end_column=label_end)
        label = self._write_cell(r, self.COL_SL, 'Total', font=self.TOTAL_FONT, alignment=self.RIGHT)
        label.fill = self.TOTAL_FILL
        for col in range(self.COL_SL, label_end + 1):
            self.ws.cell(row=r, column=col).fill = self.TOTAL_FILL

        summed = [self.COL_GROSS, self.COL_VAT_AMT, self.COL_AIT_AMT,
                  self.COL_DISCOUNT, self.COL_LINE_TOTAL]
        if sum_quantity:
            summed.append(self.COL_QTY)

        for col in range(label_end + 1, self.TOTAL_COLS + 1):
            if col in summed:
                letter = get_column_letter(col)
                value = f'=ROUND(SUM({letter}{first_data_row}:{letter}{last_data_row}),3)'
            else:
                # Percentage columns do not sum, and neither does Unit Price — nor
                # Quantity when the order mixes units of measure.
                value = None
            cell = self._write_cell(r, col, value, font=self.TOTAL_FONT, alignment=self.RIGHT)
            cell.number_format = self.NUMBER_FORMAT
            cell.fill = self.TOTAL_FILL

        self.ws.row_dimensions[r].height = 15
        self._current_row += 1
        self._totals_row = r

    # ── summary block, wired to the totals row ──────────────────────────────

    def _write_summary_block(self, adjustments=()):
        t = self._totals_row
        gross = f'{get_column_letter(self.COL_GROSS)}{t}'
        vat = f'{get_column_letter(self.COL_VAT_AMT)}{t}'
        ait = f'{get_column_letter(self.COL_AIT_AMT)}{t}'
        disc = f'{get_column_letter(self.COL_DISCOUNT)}{t}'

        label_col = self.COL_AIT_PCT      # right-aligned summary sits under the money columns
        value_col = self.COL_LINE_TOTAL

        self._write_section_header('Summary', self.TOTAL_COLS)
        summary_start = self._current_row

        # (label, value, is_subtotal). Subtotal rows are running figures for the reader
        # and are left out of the grand-total SUM, which would otherwise count them twice.
        rows = [
            ('Subtotal', f'={gross}', False),
            ('Less: Line discounts', f'=-{disc}', False),
            ('Taxable value', f'={gross}-{disc}', True),
            ('Add: VAT (on discounted value)', f'={vat}', False),
            ('Subtotal after VAT', f'={gross}-{disc}+{vat}', True),
            ('Less: AIT withheld (on discounted value)', f'=-{ait}', False),
        ] + [
            # Signed: an addition is positive, a deduction negative, so the SUM below works.
            (label, signed, False) for label, signed in adjustments
        ]

        subtotal_font = Font(name='Calibri', size=10, bold=True)
        value_cells = []
        for label, value, is_subtotal in rows:
            r = self._current_row
            self.ws.merge_cells(start_row=r, start_column=label_col,
                                end_row=r, end_column=value_col - 1)
            self._write_cell(r, label_col, label,
                             font=subtotal_font if is_subtotal else self.INFO_KEY_FONT,
                             alignment=self.RIGHT)
            cell = self._write_cell(r, value_col, value,
                                    font=subtotal_font if is_subtotal else self.INFO_VALUE_FONT,
                                    alignment=self.RIGHT)
            cell.number_format = self.NUMBER_FORMAT
            if not is_subtotal:
                value_cells.append(f'{get_column_letter(value_col)}{r}')
            self.ws.row_dimensions[r].height = 14
            self._current_row += 1

        # Net payable (grand total) = subtotal + VAT - AIT - line discounts ± adjustments.
        r = self._current_row
        self.ws.merge_cells(start_row=r, start_column=label_col,
                            end_row=r, end_column=value_col - 1)
        gt_label = self._write_cell(r, label_col, 'NET PAYABLE',
                                    font=Font(name='Calibri', size=10, bold=True),
                                    alignment=self.RIGHT)
        gt_label.fill = self.GRAND_TOTAL_FILL
        for col in range(label_col, value_col):
            self.ws.cell(row=r, column=col).fill = self.GRAND_TOTAL_FILL

        gt = self._write_cell(r, value_col, f'=ROUND(SUM({",".join(value_cells)}),3)',
                              font=Font(name='Calibri', size=10, bold=True),
                              alignment=self.RIGHT)
        gt.number_format = self.NUMBER_FORMAT
        gt.fill = self.GRAND_TOTAL_FILL
        self.ws.row_dimensions[r].height = 16
        self._current_row += 2

    def _write_terms(self, terms_text):
        if not terms_text:
            return
        self._write_section_header('Terms & Conditions', self.TOTAL_COLS)
        r = self._current_row
        self.ws.merge_cells(start_row=r, start_column=1,
                            end_row=r + 6, end_column=self.TOTAL_COLS)
        cell = self._write_cell(r, 1, terms_text, font=self.CELL_FONT,
                                alignment=Alignment(horizontal='left', vertical='top', wrap_text=True))
        self._current_row = r + 8
        return cell

    def _set_column_widths(self, column_names=None):
        widths = {
            self.COL_SL: 6, self.COL_ITEM: 28, self.COL_DESC: 34, self.COL_UOM: 10,
            self.COL_QTY: 12, self.COL_UNIT_PRICE: 14, self.COL_GROSS: 15,
            self.COL_VAT_PCT: 9, self.COL_VAT_AMT: 14,
            self.COL_AIT_PCT: 9, self.COL_AIT_AMT: 14,
            self.COL_DISCOUNT: 13, self.COL_LINE_TOTAL: 16,
        }
        for col, width in widths.items():
            self.ws.column_dimensions[get_column_letter(col)].width = width

    # ── public API ──────────────────────────────────────────────────────────

    def build(self, info_data, info_table_header, line_items, line_items_table_header,
              adjustments=(), terms_text='', sum_quantity=True):
        self._write_title(self.TOTAL_COLS)
        self._write_info_table(info_data, info_table_header, self.TOTAL_COLS)
        self._write_line_items_table(self.COLUMN_NAMES, line_items, line_items_table_header,
                                     sum_quantity=sum_quantity)
        self._write_summary_block(adjustments)
        self._write_terms(terms_text)
        self._set_column_widths()
        return self
