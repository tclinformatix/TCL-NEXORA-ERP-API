from decimal import Decimal, InvalidOperation

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from requisition_management.reports.requisition.excel_export_utils import RequisitionExcelExportUtil


class JournalVoucherExcelExportUtil(RequisitionExcelExportUtil):
    """Journal voucher workbook. It has the same sections as the voucher PDF.

    The Debit and Credit totals are live ``SUM`` formulas over the line rows, so
    editing an amount in the sheet updates the totals.
    """

    COLUMN_NAMES = [
        'S/L', 'Control Head', 'Account Code', 'Account Name', 'Project',
        'Cost Center', 'Description', 'Subsidiary', 'Debit Balance', 'Credit Balance',
    ]
    COLUMN_WIDTHS = [6, 20, 14, 28, 22, 22, 36, 26, 16, 16]
    COL_DEBIT, COL_CREDIT = 9, 10
    TOTAL_COLS = len(COLUMN_NAMES)

    NUMBER_FORMAT = '#,##0.000'

    HEADER_FILL = PatternFill('solid', fgColor='D3D3D3')
    TOTAL_FILL = PatternFill('solid', fgColor='EDF2F7')
    THIN = Side(style='thin', color='BFBFBF')
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    WRAP_LEFT = Alignment(horizontal='left', vertical='top', wrap_text=True)
    HEADER_CELL_FONT = Font(name='Calibri', size=9, bold=True)
    BODY_FONT = Font(name='Calibri', size=9)
    BOLD_FONT = Font(name='Calibri', size=9, bold=True)

    def __init__(self, title, sub_header):
        super().__init__(title=title, sub_header=sub_header)
        self.ws.title = 'Journal Voucher'

    # ── helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _to_number(value):
        if value in (None, ''):
            return 0.0
        try:
            return float(Decimal(str(value).replace(',', '')))
        except (InvalidOperation, ValueError, TypeError):
            return 0.0

    def _boxed(self, row, col, value, font=None, alignment=None, fill=None, number=False):
        cell = self._write_cell(row, col, value, font=font or self.BODY_FONT,
                                alignment=alignment or self.LEFT)
        cell.border = self.BORDER
        if fill:
            cell.fill = fill
        if number:
            cell.number_format = self.NUMBER_FORMAT
        return cell

    def _label_value_row(self, label, value):
        self._write_cell(self._current_row, 1, label, font=self.BOLD_FONT, alignment=self.LEFT)
        self.ws.merge_cells(start_row=self._current_row, start_column=1,
                            end_row=self._current_row, end_column=2)
        self.ws.merge_cells(start_row=self._current_row, start_column=3,
                            end_row=self._current_row, end_column=self.TOTAL_COLS)
        self._write_cell(self._current_row, 3, value or '', font=self.BODY_FONT, alignment=self.WRAP_LEFT)
        self._current_row += 1

    # ── sections ─────────────────────────────────────────────────────────────

    def _write_voucher_info(self, main_info):
        self._label_value_row('Voucher Number', main_info.get('journal_doc_no') or '')
        self._label_value_row('Voucher Date', str(main_info.get('date') or ''))
        self._label_value_row('Narration', main_info.get('narration') or '')
        self._current_row += 1

    def _write_lines(self, journal_lines, totals):
        header_row = self._current_row
        for col, name in enumerate(self.COLUMN_NAMES, start=1):
            self._boxed(header_row, col, name, font=self.HEADER_CELL_FONT,
                        alignment=self.CENTER, fill=self.HEADER_FILL)
        self.ws.row_dimensions[header_row].height = 20
        self.ws.freeze_panes = self.ws.cell(row=header_row + 1, column=1)
        self._current_row += 1

        first_line_row = self._current_row
        for sl, line in enumerate(journal_lines.values(), start=1):
            entity_type = line.get('subsidiary_entity_type') or ''
            subsidiary = (
                f"{entity_type}\n{line.get('subsidiary_name', '')}:{line.get('subsidiary_code', '')}"
                if entity_type else ''
            )
            values = [
                sl,
                line.get('control_head') or '-',
                line.get('account_code') or '',
                line.get('account_name') or '',
                line.get('project') or '-',
                line.get('cost_center') or '-',
                line.get('particulars') or '-',
                subsidiary or '-',
            ]
            r = self._current_row
            for col, value in enumerate(values, start=1):
                self._boxed(r, col, value,
                            alignment=self.CENTER if col == 1 else self.WRAP_LEFT)
            self._boxed(r, self.COL_DEBIT, self._to_number(line.get('debit_balance')),
                        alignment=self.RIGHT, number=True)
            self._boxed(r, self.COL_CREDIT, self._to_number(line.get('credit_balance')),
                        alignment=self.RIGHT, number=True)
            self._current_row += 1
        last_line_row = self._current_row - 1

        # TOTAL row — formulas when there are lines, the reported totals otherwise.
        r = self._current_row
        self.ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=self.COL_DEBIT - 1)
        self._boxed(r, 1, 'TOTAL:', font=self.BOLD_FONT, fill=self.TOTAL_FILL)
        for col in range(2, self.COL_DEBIT):
            self.ws.cell(row=r, column=col).border = self.BORDER
        for col, key in ((self.COL_DEBIT, 'total_debit'), (self.COL_CREDIT, 'total_credit')):
            if last_line_row >= first_line_row:
                letter = get_column_letter(col)
                value = f'=SUM({letter}{first_line_row}:{letter}{last_line_row})'
            else:
                value = self._to_number(totals.get(key))
            self._boxed(r, col, value, font=self.BOLD_FONT, alignment=self.RIGHT,
                        fill=self.TOTAL_FILL, number=True)
        self._current_row += 2

    def _write_amount_in_words(self, balances):
        debit_words = balances.get('debit_amount_in_words', 'Zero')
        credit_words = balances.get('credit_amount_in_words', 'Zero')
        if debit_words == credit_words:
            self._label_value_row('Amount In Words', debit_words)
        else:
            self._label_value_row('Debit Amount In Words', debit_words)
            self._label_value_row('Credit Amount In Words', credit_words)
        self._current_row += 1

    def _write_signatories(self, approval_data):
        self._merge_write(self._current_row, 1, self.TOTAL_COLS, 'Signatories',
                          font=self.BOLD_FONT, alignment=self.LEFT)
        self._current_row += 1

        headers = [(1, 2, 'Stage'), (3, 5, 'Name'), (6, 7, 'Status'), (8, 10, 'Date')]
        self._write_signatory_row(headers, font=self.HEADER_CELL_FONT, fill=self.HEADER_FILL)

        created = approval_data.get('-1', {})
        submitted = approval_data.get('0', {})
        rows = [
            ('Created By', created.get('approved_by', ''), 'Created', ''),
            ('Submitted By', submitted.get('approved_by', ''), 'Submitted', ''),
        ]
        approvers = {k: v for k, v in approval_data.items() if k not in ('-1', '0')}
        for _, info in sorted(approvers.items(), key=lambda x: int(x[0].split('_')[0])):
            name = info.get('action_by') or ', '.join(info.get('role_approvers') or [])
            if info.get('override') and info.get('role_approver'):
                name = f"{name} (on behalf of {info['role_approver']})"
            status = info.get('status') or 'Pending'
            if info.get('override'):
                status = f"{status} (Override)"
            rows.append((f"Approver {info.get('sequence_number', '')}", name, status,
                         info.get('approved_at', '')))

        for stage, name, status, when in rows:
            self._write_signatory_row([(1, 2, stage), (3, 5, name), (6, 7, status), (8, 10, when)])

    def _write_signatory_row(self, spans, font=None, fill=None):
        r = self._current_row
        for start, end, value in spans:
            self.ws.merge_cells(start_row=r, start_column=start, end_row=r, end_column=end)
            self._boxed(r, start, value or '', font=font, fill=fill, alignment=self.WRAP_LEFT)
            for col in range(start + 1, end + 1):
                self.ws.cell(row=r, column=col).border = self.BORDER
        self._current_row += 1

    # ── public API ───────────────────────────────────────────────────────────

    def build(self, data, approval_data):
        main_info = data.get('main_account_information', {}) or {}
        self._write_title(self.TOTAL_COLS)
        self._write_voucher_info(main_info)
        self._write_lines(data.get('journal_lines', {}) or {}, data.get('main_account_balances', {}) or {})
        self._write_amount_in_words(data.get('main_account_balances', {}) or {})
        self._write_signatories(approval_data or {})
        for col, width in enumerate(self.COLUMN_WIDTHS, start=1):
            self.ws.column_dimensions[get_column_letter(col)].width = width
        return self
