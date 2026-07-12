import os
from io import BytesIO

import requests
from django.conf import settings
from django.utils.timezone import localtime, now
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.drawing.image import Image as XLImage

from sync_consumer.utils import HRMServiceClient
from requisition_management.reports.requisition.excel_export_utils import RequisitionExcelExportUtil


class ItemHistoryExcelExportUtil(RequisitionExcelExportUtil):
    """Item Requisition History Excel export.

    The detail Line Total, the totals row, and the summary / breakdown totals are
    written as **live formulas** (``=A*B`` / ``=SUM(...)`` / ``=SUMIF(...)``) so the
    workbook recomputes when a user edits a cell. Every table cell is bordered and
    columns are sized for readability. Titles are 14pt, normal text is 12pt.
    """

    # Fonts — titles 14, normal 12 (per requested convention).
    TITLE_FONT      = Font(name='Calibri', size=14, bold=True)
    SUBTITLE_FONT   = Font(name='Calibri', size=12)
    SECTION_FONT    = Font(name='Calibri', size=12, bold=True)
    INFO_KEY_FONT   = Font(name='Calibri', size=12, bold=True)
    INFO_VALUE_FONT = Font(name='Calibri', size=12)
    HEADER_FONT     = Font(name='Calibri', size=12, bold=True, color='FFFFFF')
    CELL_FONT       = Font(name='Calibri', size=12)
    TOTAL_FONT      = Font(name='Calibri', size=12, bold=True)

    NUMBER_FORMAT = '#,##0.000'

    THIN = Side(style='thin', color='9AA0A6')
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

    HEADER_FILL = PatternFill('solid', fgColor='4E79A7')
    SECTION_FILL = PatternFill('solid', fgColor='D9E2F3')
    CARD_LABEL_FILL = PatternFill('solid', fgColor='E7ECF5')
    CARD_VALUE_FILL = PatternFill('solid', fgColor='F5F7FA')
    TOTAL_FILL = PatternFill('solid', fgColor='D9E2F3')
    ALT_FILL = PatternFill('solid', fgColor='F5F7FA')

    # Column widths keyed to the detail table order.
    COLUMN_WIDTHS = {
        'S/L': 6, 'Requisition No': 24, 'Date': 14, 'Project Work': 18,
        'BOQ Item': 30, 'Budgeting Item': 30, 'Status': 14,
        'Quantity': 14, 'Unit Price': 14, 'Line Total': 16,
    }

    FOOTER_FONT = Font(name='Calibri', size=10, italic=True, color='808080')

    def __init__(self, title, sub_header, request=None, company_reference_id=''):
        super().__init__(title, sub_header)
        self.ws.title = 'Item Requisition History'
        self.request = request
        self.company_reference_id = company_reference_id
        self.hrm_service_client = HRMServiceClient()
        self._deferred = []

    # ── helpers ──────────────────────────────────────────────────────────────
    def _apply_border(self, r1, c1, r2, c2):
        for row in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                self.ws.cell(row=row, column=col).border = self.BORDER

    # ── logos (mirrors the PDF header) ───────────────────────────────────────
    def _company_logo_stream(self):
        if not self.company_reference_id:
            return None
        try:
            response = self.hrm_service_client.get(
                f'sync_provider/companies/image/?company_reference_id={self.company_reference_id}'
            )
            if not response:
                return None
            data = response.json()
            if not data.get('success') or not data.get('data'):
                return None
            company_data = data['data'][0] if data['data'] else None
            if not company_data:
                return None
            logo_url = (company_data.get('logo_url') or company_data.get('big_logo_url')
                        or company_data.get('small_logo_url'))
            if not logo_url:
                return None
            image_response = requests.get(logo_url, timeout=10)
            image_response.raise_for_status()
            return BytesIO(image_response.content)
        except Exception:
            return None

    def _nexora_logo_path(self):
        try:
            base = settings.STATIC_ROOT or settings.STATICFILES_DIRS[0]
            path = os.path.join(base, 'nexora_logo', 'nexora.png')
            return path if os.path.exists(path) else None
        except Exception:
            return None

    # ── public API ───────────────────────────────────────────────────────────
    def build(self, info_data, info_table_header, summary, column_names,
              line_items, line_items_table_header):
        total_cols = len(column_names)
        self._write_header(total_cols)
        self._write_summary_cards(summary, total_cols)
        self._write_info_table(info_data, info_table_header, total_cols)
        self._write_context_lists(summary, total_cols)
        self._write_breakdown('Breakdown by Status', summary.get('by_status', []),
                              'Status', 'label', 'status', 'label', total_cols)
        self._write_breakdown('Breakdown by Project Work', summary.get('by_project_work', []),
                              'Project Work', 'name', 'project_work_id', 'project_work_id', total_cols)
        ranges = self._write_detail_with_formulas(column_names, line_items, line_items_table_header)
        self._resolve_deferred(ranges)
        self._write_footer(total_cols)
        self._apply_column_widths(column_names)
        self.ws.sheet_view.showGridLines = False
        return self

    # ── header (logos + title), mirrors the PDF ──────────────────────────────
    def _write_header(self, total_cols):
        # Company logo (left) + NEXORA logo (right) float over the title row.
        try:
            comp = self._company_logo_stream()
            if comp is not None:
                img = XLImage(comp)
                img.width, img.height = 70, 70
                self.ws.add_image(img, 'A1')
        except Exception:
            pass
        try:
            nexora_path = self._nexora_logo_path()
            if nexora_path:
                img = XLImage(nexora_path)
                img.width, img.height = 60, 60
                self.ws.add_image(img, f'{get_column_letter(max(total_cols - 1, 1))}1')
        except Exception:
            pass

        self._merge_write(1, 1, total_cols, self.title, font=self.TITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[1].height = 40
        self._merge_write(2, 1, total_cols, self.sub_header, font=self.SUBTITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[2].height = 20
        self._current_row = 4

        # Native print header — shows on printed / PDF-exported pages.
        self.ws.oddHeader.center.text = f'&"Calibri,Bold"&14{self.title}\n&"Calibri"&11{self.sub_header}'
        self.ws.evenHeader.center.text = self.ws.oddHeader.center.text

    # ── footer (auto-generated credit + page numbers), mirrors the PDF ───────
    def _write_footer(self, total_cols):
        username = ''
        if self.request is not None:
            username = getattr(getattr(self.request, 'user', None), 'username', '') or ''
        ts = localtime(now()).strftime('%B %d, %Y at %I:%M %p')
        line1 = f'© This report was auto generated by NEXORA at {ts} by {username}.'
        line2 = 'Developed by TCL Informatix.'

        r = self._current_row + 1
        self._merge_write(r, 1, total_cols, line1, font=self.FOOTER_FONT, alignment=self.CENTER)
        self._merge_write(r + 1, 1, total_cols, line2, font=self.FOOTER_FONT, alignment=self.CENTER)
        self._current_row = r + 2

        # Native print footer — repeats on every printed / PDF-exported page.
        self.ws.oddFooter.center.text = line1
        self.ws.oddFooter.left.text = line2
        self.ws.oddFooter.right.text = 'Page &P of &N'
        self.ws.evenFooter.center.text = line1
        self.ws.evenFooter.left.text = line2
        self.ws.evenFooter.right.text = 'Page &P of &N'

    # ── section header ───────────────────────────────────────────────────────
    def _write_section_header(self, text, total_cols):
        cell = self._merge_write(self._current_row, 1, total_cols, text,
                                 font=self.SECTION_FONT,
                                 alignment=Alignment(horizontal='left', vertical='center'))
        for col in range(1, total_cols + 1):
            self.ws.cell(row=self._current_row, column=col).fill = self.SECTION_FILL
        self.ws.row_dimensions[self._current_row].height = 20
        self._current_row += 1

    # ── summary cards (top) ──────────────────────────────────────────────────
    def _write_summary_cards(self, summary, total_cols):
        self._write_section_header('Summary', total_cols)
        unit = summary.get('unit_symbol') or ''
        cards = [
            (f'Total Quantity ({unit})' if unit else 'Total Quantity', 'GRAND_QTY'),
            ('Total Amount', 'GRAND_AMOUNT'),
            ('Requisitions', summary.get('requisition_count', 0)),
        ]
        # 3 cards, each 2 columns wide.
        label_row = self._current_row
        value_row = self._current_row + 1
        for i, (label, value) in enumerate(cards):
            c1 = i * 2 + 1
            c2 = c1 + 1
            self._merge_write(label_row, c1, c2, label, font=self.INFO_KEY_FONT, alignment=self.CENTER)
            vcell = self._merge_write(value_row, c1, c2,
                                      None if isinstance(value, str) else value,
                                      font=Font(name='Calibri', size=13, bold=True), alignment=self.CENTER)
            vcell.number_format = self.NUMBER_FORMAT
            for col in (c1, c2):
                self.ws.cell(row=label_row, column=col).fill = self.CARD_LABEL_FILL
                self.ws.cell(row=value_row, column=col).fill = self.CARD_VALUE_FILL
            if value == 'GRAND_QTY':
                self._deferred.append((value_row, c1, 'grand_qty'))
            elif value == 'GRAND_AMOUNT':
                self._deferred.append((value_row, c1, 'grand_amount'))
        self.ws.row_dimensions[label_row].height = 18
        self.ws.row_dimensions[value_row].height = 20
        self._apply_border(label_row, 1, value_row, 6)
        self._current_row = value_row + 2

    # ── info table ───────────────────────────────────────────────────────────
    def _write_info_table(self, info_data, header_name, total_cols):
        self._write_section_header(header_name, total_cols)
        start_row = self._current_row
        items = list(info_data.items())
        half = max(total_cols // 2, 2)

        for i in range(0, len(items), 2):
            row = self._current_row
            key1, val1 = items[i]
            self._write_cell(row, 1, key1.replace('_', ' ').title(),
                             font=self.INFO_KEY_FONT, alignment=self.LEFT)
            self.ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=half)
            self._write_cell(row, 2, str(val1) if val1 is not None else '',
                             font=self.INFO_VALUE_FONT, alignment=self.LEFT)
            if i + 1 < len(items):
                key2, val2 = items[i + 1]
                self._write_cell(row, half + 1, key2.replace('_', ' ').title(),
                                 font=self.INFO_KEY_FONT, alignment=self.LEFT)
                self.ws.merge_cells(start_row=row, start_column=half + 2, end_row=row, end_column=total_cols)
                self._write_cell(row, half + 2, str(val2) if val2 is not None else '',
                                 font=self.INFO_VALUE_FONT, alignment=self.LEFT)
            self.ws.row_dimensions[row].height = 18
            self._current_row += 1

        self._apply_border(start_row, 1, self._current_row - 1, total_cols)
        self._current_row += 1

    # ── requisition contexts (project works / BOQ / budget item lists) ───────
    def _write_context_lists(self, summary, total_cols):
        specs = [
            ('Project Works', summary.get('project_works_list') or []),
            ('BOQ Items', summary.get('boq_items_list') or []),
            ('Budgeting Items', summary.get('budget_items_list') or []),
        ]
        specs = [(label, vals) for label, vals in specs if vals]
        if not specs:
            return
        self._write_section_header('Requisition Contexts', total_cols)
        start_row = self._current_row
        wrap_left = Alignment(horizontal='left', vertical='center', wrap_text=True)
        for label, vals in specs:
            row = self._current_row
            self.ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
            self._write_cell(row, 1, f'{label} ({len(vals)})',
                             font=self.INFO_KEY_FONT, alignment=self.LEFT)
            self.ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=total_cols)
            self._write_cell(row, 3, '  •  '.join(str(v) for v in vals),
                             font=self.INFO_VALUE_FONT, alignment=wrap_left)
            self.ws.row_dimensions[row].height = 30
            self._current_row += 1
        self._apply_border(start_row, 1, self._current_row - 1, total_cols)
        self._current_row += 1

    # ── breakdown tables ─────────────────────────────────────────────────────
    def _write_breakdown(self, header_name, rows, first_label, label_key, key_field, criteria_key, total_cols):
        if not rows:
            return
        self._write_section_header(header_name, total_cols)
        headers = [first_label, 'Reqs', 'Quantity', 'Amount']
        header_row = self._current_row
        for col_idx, col_name in enumerate(headers, start=1):
            cell = self._write_cell(header_row, col_idx, col_name,
                                    font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        self.ws.row_dimensions[header_row].height = 18
        self._current_row += 1

        for idx, r in enumerate(rows):
            row = self._current_row
            self._write_cell(row, 1, r.get(label_key) or r.get(key_field) or '—',
                             font=self.CELL_FONT, alignment=self.LEFT)
            self._write_cell(row, 2, r.get('count', 0), font=self.CELL_FONT, alignment=self.CENTER)
            qcell = self._write_cell(row, 3, None, font=self.CELL_FONT, alignment=self.RIGHT)
            qcell.number_format = self.NUMBER_FORMAT
            acell = self._write_cell(row, 4, None, font=self.CELL_FONT, alignment=self.RIGHT)
            acell.number_format = self.NUMBER_FORMAT
            if idx % 2 == 1:
                for col in range(1, 5):
                    self.ws.cell(row=row, column=col).fill = self.ALT_FILL
            criteria = r.get(criteria_key)
            self._deferred.append((row, 3, ('sumif', key_field, criteria, 'quantity')))
            self._deferred.append((row, 4, ('sumif', key_field, criteria, 'amount')))
            self.ws.row_dimensions[row].height = 16
            self._current_row += 1

        self._apply_border(header_row, 1, self._current_row - 1, 4)
        self._current_row += 1

    # ── detail table with formulas ───────────────────────────────────────────
    def _write_detail_with_formulas(self, column_names, line_items, header_name):
        total_cols = len(column_names)
        self._write_section_header(header_name, total_cols)

        header_row = self._current_row
        for col_idx, col_name in enumerate(column_names, start=1):
            cell = self._write_cell(header_row, col_idx, col_name,
                                    font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        self.ws.row_dimensions[header_row].height = 22
        self._current_row += 1

        qty_col = column_names.index('Quantity') + 1
        price_col = column_names.index('Unit Price') + 1
        total_col = column_names.index('Line Total') + 1
        status_col = column_names.index('Status') + 1
        # Project Work column is absent for general-only items (budget columns dropped).
        pw_col = (column_names.index('Project Work') + 1) if 'Project Work' in column_names else None
        num_cols = {qty_col, price_col, total_col}
        qty_l, price_l, total_l = (get_column_letter(c) for c in (qty_col, price_col, total_col))

        first_row = self._current_row
        for ridx, item in enumerate(line_items):
            for _, data in item.items():
                r = self._current_row
                for col_idx, (key, value) in enumerate(data.items(), start=1):
                    align = self.RIGHT if col_idx in num_cols else (
                        self.CENTER if col_idx == 1 else self.LEFT)
                    if col_idx == total_col:
                        cell = self._write_cell(r, col_idx, f'={qty_l}{r}*{price_l}{r}',
                                                font=self.CELL_FONT, alignment=align)
                    else:
                        cell = self._write_cell(r, col_idx, value if value != '' else None,
                                                font=self.CELL_FONT, alignment=align)
                    if col_idx in num_cols:
                        cell.number_format = self.NUMBER_FORMAT
                    if ridx % 2 == 1:
                        cell.fill = self.ALT_FILL
                self.ws.row_dimensions[r].height = 16
                self._current_row += 1
        last_row = self._current_row - 1

        if line_items:
            r = self._current_row
            tcell = self._write_cell(r, 1, 'Total', font=self.TOTAL_FONT, alignment=self.CENTER)
            # merge the label across the columns before Quantity
            self.ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=qty_col - 1)
            qsum = self._write_cell(r, qty_col, f'=SUM({qty_l}{first_row}:{qty_l}{last_row})',
                                    font=self.TOTAL_FONT, alignment=self.RIGHT)
            qsum.number_format = self.NUMBER_FORMAT
            tsum = self._write_cell(r, total_col, f'=SUM({total_l}{first_row}:{total_l}{last_row})',
                                    font=self.TOTAL_FONT, alignment=self.RIGHT)
            tsum.number_format = self.NUMBER_FORMAT
            for col in range(1, total_cols + 1):
                self.ws.cell(row=r, column=col).fill = self.TOTAL_FILL
            self.ws.row_dimensions[r].height = 18
            self._current_row += 1

        self._apply_border(header_row, 1, self._current_row - 1, total_cols)
        self._current_row += 1

        return {
            'first_row': first_row,
            'last_row': last_row,
            'has_rows': bool(line_items),
            'qty_letter': qty_l,
            'total_letter': total_l,
            'status_letter': get_column_letter(status_col),
            'pw_letter': get_column_letter(pw_col) if pw_col else None,
        }

    # ── resolve deferred formulas against the detail range ───────────────────
    def _resolve_deferred(self, ranges):
        first, last = ranges['first_row'], ranges['last_row']
        if not ranges['has_rows']:
            for row, col, _ in self._deferred:
                self.ws.cell(row=row, column=col, value=0)
            return

        qty_rng = f"{ranges['qty_letter']}{first}:{ranges['qty_letter']}{last}"
        amt_rng = f"{ranges['total_letter']}{first}:{ranges['total_letter']}{last}"
        status_rng = f"{ranges['status_letter']}{first}:{ranges['status_letter']}{last}"
        pw_rng = (
            f"{ranges['pw_letter']}{first}:{ranges['pw_letter']}{last}"
            if ranges.get('pw_letter') else None
        )

        for row, col, spec in self._deferred:
            if spec == 'grand_qty':
                formula = f'=SUM({qty_rng})'
            elif spec == 'grand_amount':
                formula = f'=SUM({amt_rng})'
            elif isinstance(spec, tuple) and spec[0] == 'sumif':
                _, key_field, criteria, measure = spec
                crit_rng = status_rng if key_field == 'status' else pw_rng
                # No project-work column (general-only item) → nothing to sum against.
                if crit_rng is None:
                    self.ws.cell(row=row, column=col, value=0)
                    continue
                val_rng = qty_rng if measure == 'quantity' else amt_rng
                safe = str(criteria).replace('"', '""') if criteria is not None else ''
                formula = f'=SUMIF({crit_rng},"{safe}",{val_rng})'
            else:
                continue
            cell = self.ws.cell(row=row, column=col, value=formula)
            cell.number_format = self.NUMBER_FORMAT

    # ── column widths ────────────────────────────────────────────────────────
    def _apply_column_widths(self, column_names):
        for idx, name in enumerate(column_names, start=1):
            width = self.COLUMN_WIDTHS.get(name, max(len(name) * 1.2, 12))
            self.ws.column_dimensions[get_column_letter(idx)].width = width
