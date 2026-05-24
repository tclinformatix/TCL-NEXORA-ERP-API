from openpyxl import Workbook
from openpyxl.styles import Font, Alignment
from openpyxl.utils import get_column_letter
from io import BytesIO
from django.http import HttpResponse


class RequisitionExcelExportUtil:

    TITLE_FONT      = Font(name='Calibri', size=14, bold=True)
    SUBTITLE_FONT   = Font(name='Calibri', size=11)
    SECTION_FONT    = Font(name='Calibri', size=9,  bold=True)
    INFO_KEY_FONT   = Font(name='Calibri', size=9,  bold=True)
    INFO_VALUE_FONT = Font(name='Calibri', size=9)
    HEADER_FONT     = Font(name='Calibri', size=8,  bold=True)
    CELL_FONT       = Font(name='Calibri', size=8)
    TOTAL_FONT      = Font(name='Calibri', size=8,  bold=True)

    CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
    LEFT   = Alignment(horizontal='left',   vertical='center', wrap_text=True)
    RIGHT  = Alignment(horizontal='right',  vertical='center', wrap_text=True)

    def __init__(self, title, sub_header):
        self.title = title
        self.sub_header = sub_header
        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = 'Requisition'
        self._current_row = 1

    # ── low-level helpers ────────────────────────────────────────────────────

    def _write_cell(self, row, col, value, font=None, alignment=None):
        cell = self.ws.cell(row=row, column=col, value=value)
        if font:
            cell.font = font
        if alignment:
            cell.alignment = alignment
        return cell

    def _merge_write(self, row, col_start, col_end, value, font=None, alignment=None):
        self.ws.merge_cells(
            start_row=row, start_column=col_start,
            end_row=row,   end_column=col_end
        )
        cell = self.ws.cell(row=row, column=col_start, value=value)
        if font:
            cell.font = font
        if alignment:
            cell.alignment = alignment
        return cell

    # ── document sections ────────────────────────────────────────────────────

    def _write_title(self, total_cols):
        self._merge_write(self._current_row, 1, total_cols, self.title,
                          font=self.TITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[self._current_row].height = 22
        self._current_row += 1

        self._merge_write(self._current_row, 1, total_cols, self.sub_header,
                          font=self.SUBTITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[self._current_row].height = 16
        self._current_row += 2

    def _write_section_header(self, text, total_cols):
        self._merge_write(self._current_row, 1, total_cols, text,
                          font=self.SECTION_FONT,
                          alignment=Alignment(horizontal='left', vertical='center'))
        self.ws.row_dimensions[self._current_row].height = 14
        self._current_row += 1

    def _write_info_table(self, info_data, header_name, total_cols):
        self._write_section_header(header_name, total_cols)

        items = list(info_data.items())
        half = max(total_cols // 2, 1)

        for i in range(0, len(items), 2):
            key1, val1 = items[i]
            self._write_cell(self._current_row, 1, key1.replace('_', ' ').title(),
                             font=self.INFO_KEY_FONT, alignment=self.RIGHT)
            self.ws.merge_cells(start_row=self._current_row, start_column=2,
                                end_row=self._current_row, end_column=half)
            self._write_cell(self._current_row, 2, str(val1) if val1 is not None else '',
                             font=self.INFO_VALUE_FONT, alignment=self.LEFT)

            if i + 1 < len(items):
                key2, val2 = items[i + 1]
                self._write_cell(self._current_row, half + 1, key2.replace('_', ' ').title(),
                                 font=self.INFO_KEY_FONT, alignment=self.RIGHT)
                self.ws.merge_cells(start_row=self._current_row, start_column=half + 2,
                                    end_row=self._current_row, end_column=total_cols)
                self._write_cell(self._current_row, half + 2, str(val2) if val2 is not None else '',
                                 font=self.INFO_VALUE_FONT, alignment=self.LEFT)

            self.ws.row_dimensions[self._current_row].height = 14
            self._current_row += 1

        self._current_row += 1

    def _write_line_items_table(self, column_names, line_items, header_name, totals=None):
        total_cols = len(column_names)
        self._write_section_header(header_name, total_cols)

        for col_idx, col_name in enumerate(column_names, start=1):
            self._write_cell(self._current_row, col_idx, col_name,
                             font=self.HEADER_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[self._current_row].height = 28
        self._current_row += 1

        for item in line_items:
            for _, data in item.items():
                for col_idx, value in enumerate(data.values(), start=1):
                    self._write_cell(self._current_row, col_idx,
                                     value if value != '' else None,
                                     font=self.CELL_FONT, alignment=self.CENTER)
                self.ws.row_dimensions[self._current_row].height = 13
                self._current_row += 1

        if totals:
            total_row = [''] * total_cols
            total_row[0] = 'Total'
            for col_name, value in totals.items():
                if col_name in column_names:
                    total_row[column_names.index(col_name)] = value
            for col_idx, value in enumerate(total_row, start=1):
                self._write_cell(self._current_row, col_idx,
                                 value if value != '' else None,
                                 font=self.TOTAL_FONT, alignment=self.CENTER)
            self.ws.row_dimensions[self._current_row].height = 14
            self._current_row += 1

        self._current_row += 1

    def _set_column_widths(self, column_names):
        for col_idx, col_name in enumerate(column_names, start=1):
            col_letter = get_column_letter(col_idx)
            self.ws.column_dimensions[col_letter].width = min(max(len(col_name) * 1.1, 10), 30)

    # ── public API ───────────────────────────────────────────────────────────

    def build(self, info_data, info_table_header, column_names, line_items,
              line_items_table_header, totals=None):
        total_cols = max(len(column_names), 4)
        self._write_title(total_cols)
        self._write_info_table(info_data, info_table_header, total_cols)
        self._write_line_items_table(column_names, line_items, line_items_table_header, totals=totals)
        self._set_column_widths(column_names)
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
