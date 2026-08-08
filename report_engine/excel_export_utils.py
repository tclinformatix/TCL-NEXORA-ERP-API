"""
Excel renderer for the section-spec report engine.

Consumes the same section spec as the PDF renderer, and wires the workbook so it
stays *live*:

* detail columns declared with ``formula=`` are written as real formulas
  (``=E12*F12``), not baked numbers;
* every ``totals`` entry marked ``'sum'`` becomes ``=SUM(range)`` — or
  ``=SUBTOTAL(9,range)`` when the detail table is grouped (see below);
* breakdown cells declared with :func:`~.sections.sumif` / ``countif`` become
  ``=SUMIF(...)`` / ``=COUNTIF(...)`` against the detail table;
* KPI cards declared with ``excel_sum=`` / ``excel_formula=`` aggregate the detail
  range, so editing one detail cell moves the card at the top of the sheet;
* charts are native ``openpyxl`` charts bound by ``Reference`` to the written
  breakdown ranges, so they redraw with the numbers.

Because cards and breakdowns are written *before* the detail table (that is the
reading order a report wants), formulas that need the detail range are deferred
and resolved once the detail table's row span is known.

Grouped detail tables
----------------------
When a detail table's rows contain :func:`~.sections.group_row` /
``subtotal_row`` markers (``sections.is_marker``), this renderer switches to:

* a merged, filled banner row for each group, with an Excel outline level so
  the group's rows collapse in the sheet's row-grouping gutter;
* a subtotal row whose numeric cells are live ``=SUBTOTAL(9, first:last)``
  formulas over the rows written since the matching banner — ``SUBTOTAL``
  ignores any nested ``SUBTOTAL`` results in its own range, so a grand total
  enclosing several group subtotals is never double-counted;
* the same treatment for KPI cards and the table's own trailing ``totals``
  row, both of which switch from ``SUM`` to ``SUBTOTAL(9, ...)``;
* no ``auto_filter`` — filtering would hide banner rows out of step with
  their detail rows and desynchronise the grouping.

Markers are emitted in strict LIFO nesting order by the report (a banner is
always closed by exactly one subtotal before its parent's own subtotal), the
same shape :func:`sections.group_row` / ``subtotal_row`` is designed for.
"""

import os
from datetime import date, datetime
from io import BytesIO

import requests
from django.conf import settings
from django.http import HttpResponse
from django.utils.timezone import localtime, now, is_aware
from openpyxl.chart import BarChart, DoughnutChart, LineChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from sync_consumer.utils import HRMServiceClient
from requisition_management.reports.requisition.excel_export_utils import RequisitionExcelExportUtil

from .charts import PALETTE_HEX
from .sections import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, NUMERIC_FORMATS,
    find_detail_section, is_marker, is_group_row, is_subtotal_row,
)

NUMBER_FORMAT = '#,##0.000'
INT_FORMAT = '#,##0'
PERCENT_FORMAT = '#,##0.0"%"'
DATE_FORMAT = 'dd mmm yyyy'

# Freezing a row freezes *everything* above it, and Excel always gives the frozen
# band the height it asks for. If that band is taller than the window there is no
# scrollable pane left and the whole sheet reads as locked. Heights are in points
# (the unit openpyxl row heights use); the budget is roughly a third of a modest
# window, so the pinned band always leaves the sheet usable.
DEFAULT_ROW_HEIGHT = 15.0
FREEZE_HEIGHT_BUDGET = 160.0
TITLE_BAND_ROWS = 2

# Group-banner fills/fonts by nesting level (0 = outermost); a level beyond the
# declared shades reuses the last (lightest) one rather than erroring.
GROUP_FILLS = [
    PatternFill('solid', fgColor='4E79A7'),
    PatternFill('solid', fgColor='CFE2F3'),
    PatternFill('solid', fgColor='F1F3F5'),
]
GROUP_FONTS = [
    Font(name='Calibri', size=10, bold=True, color='FFFFFF'),
    Font(name='Calibri', size=10, bold=True, color='000000'),
    Font(name='Calibri', size=10, bold=True, color='000000'),
]
GRAND_TOTAL_FILL = PatternFill('solid', fgColor='B7C9E8')

# Excel row-outline levels top out at 7.
MAX_OUTLINE_LEVEL = 7


class SectionReportExcelExportUtil(RequisitionExcelExportUtil):
    """Renders a section spec to a formula-wired .xlsx served as a download."""

    TITLE_FONT = Font(name='Calibri', size=14, bold=True)
    SUBTITLE_FONT = Font(name='Calibri', size=12)
    SECTION_FONT = Font(name='Calibri', size=12, bold=True)
    INFO_KEY_FONT = Font(name='Calibri', size=11, bold=True)
    INFO_VALUE_FONT = Font(name='Calibri', size=11)
    HEADER_FONT = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
    CELL_FONT = Font(name='Calibri', size=11)
    TOTAL_FONT = Font(name='Calibri', size=11, bold=True)
    CARD_LABEL_FONT = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
    CARD_VALUE_FONT = Font(name='Calibri', size=13, bold=True, color='FFFFFF')
    NOTE_FONT = Font(name='Calibri', size=10, italic=True, color='495057')
    FOOTER_FONT = Font(name='Calibri', size=10, italic=True, color='808080')

    THIN = Side(style='thin', color='9AA0A6')
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

    HEADER_FILL = PatternFill('solid', fgColor='4E79A7')
    SECTION_FILL = PatternFill('solid', fgColor='D9E2F3')
    TOTAL_FILL = PatternFill('solid', fgColor='D9E2F3')
    ALT_FILL = PatternFill('solid', fgColor='F5F7FA')

    WRAP_LEFT = Alignment(horizontal='left', vertical='center', wrap_text=True)

    def __init__(self, request, company_name, report_title, sub_title=None,
                 company_reference_id='', sheet_title=None):
        super().__init__(title=company_name,
                         sub_header=' — '.join(p for p in (report_title, sub_title) if p))
        self.request = request
        self.report_title = report_title
        self.company_reference_id = company_reference_id
        self.ws.title = (sheet_title or report_title or 'Report')[:31]
        self.hrm_service_client = HRMServiceClient()

        self._deferred = []        # (row, col, spec) resolved against the detail range
        self._detail = None        # {'letters': {key: letter}, 'first_row', 'last_row', 'grouped'}
        self._total_cols = 6
        # Charts live in a gallery strip clear of every table, stacked so two
        # charts can never land on top of each other.
        self._chart_slot = 3

    # ── low-level helpers ───────────────────────────────────────────────────
    def _border_box(self, r1, c1, r2, c2):
        for row in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                self.ws.cell(row=row, column=col).border = self.BORDER

    @staticmethod
    def _number_format(fmt):
        if fmt == FMT_INT:
            return INT_FORMAT
        if fmt in (FMT_NUMBER, FMT_MONEY):
            return NUMBER_FORMAT
        if fmt == FMT_PERCENT:
            return PERCENT_FORMAT
        if fmt == FMT_DATE:
            return DATE_FORMAT
        return None

    @staticmethod
    def _excel_value(value, fmt):
        """Numbers and dates go in native so formulas and charts can use them."""
        if value is None or value == '':
            return None
        if fmt == FMT_DATE:
            if isinstance(value, datetime):
                return (localtime(value) if is_aware(value) else value).replace(tzinfo=None)
            if isinstance(value, date):
                return value
            return str(value)
        if fmt in NUMERIC_FORMATS:
            try:
                return float(value)
            except (TypeError, ValueError):
                return value
        return str(value)

    def _alignment(self, align):
        return {'left': self.LEFT, 'center': self.CENTER, 'right': self.RIGHT}.get(align, self.LEFT)

    # ── logos (mirror the PDF header) ───────────────────────────────────────
    def _company_logo_stream(self):
        if not self.company_reference_id:
            return None
        try:
            response = self.hrm_service_client.get(
                f'sync_provider/companies/image/?company_reference_id={self.company_reference_id}')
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

    @staticmethod
    def _nexora_logo_path():
        try:
            base = settings.STATIC_ROOT or settings.STATICFILES_DIRS[0]
            path = os.path.join(base, 'nexora_logo', 'nexora.png')
            return path if os.path.exists(path) else None
        except Exception:
            return None

    # ── document chrome ─────────────────────────────────────────────────────
    def _write_report_header(self):
        cols = self._total_cols
        try:
            stream = self._company_logo_stream()
            if stream is not None:
                img = XLImage(stream)
                img.width, img.height = 70, 70
                self.ws.add_image(img, 'A1')
        except Exception:
            pass
        try:
            path = self._nexora_logo_path()
            if path:
                img = XLImage(path)
                img.width, img.height = 60, 60
                self.ws.add_image(img, f'{get_column_letter(max(cols - 1, 1))}1')
        except Exception:
            pass

        self._merge_write(1, 1, cols, self.title, font=self.TITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[1].height = 42
        self._merge_write(2, 1, cols, self.sub_header, font=self.SUBTITLE_FONT, alignment=self.CENTER)
        self.ws.row_dimensions[2].height = 20
        self._current_row = 4

        self.ws.oddHeader.center.text = (
            f'&"Calibri,Bold"&14{self.title}\n&"Calibri"&11{self.sub_header}')
        self.ws.evenHeader.center.text = self.ws.oddHeader.center.text

    def _write_report_footer(self):
        cols = self._total_cols
        username = getattr(getattr(self.request, 'user', None), 'username', '') or ''
        stamp = localtime(now()).strftime('%B %d, %Y at %I:%M %p')
        line1 = f'© This report was auto generated by NEXORA at {stamp} by {username}.'
        line2 = 'Developed by TCL Informatix.'

        row = self._current_row + 1
        self._merge_write(row, 1, cols, line1, font=self.FOOTER_FONT, alignment=self.CENTER)
        self._merge_write(row + 1, 1, cols, line2, font=self.FOOTER_FONT, alignment=self.CENTER)
        self._current_row = row + 2

        for footer in (self.ws.oddFooter, self.ws.evenFooter):
            footer.center.text = line1
            footer.left.text = line2
            footer.right.text = 'Page &P of &N'

    def _write_band(self, text):
        cols = self._total_cols
        self._merge_write(self._current_row, 1, cols, text, font=self.SECTION_FONT,
                          alignment=Alignment(horizontal='left', vertical='center'))
        for col in range(1, cols + 1):
            self.ws.cell(row=self._current_row, column=col).fill = self.SECTION_FILL
        self.ws.row_dimensions[self._current_row].height = 20
        self._current_row += 1

    # ── cards ───────────────────────────────────────────────────────────────
    def _write_cards(self, section):
        items = section.get('items') or []
        if not items:
            return
        self._write_band(section.get('header') or 'Summary')
        cols = self._total_cols
        per_row = min(4, max(len(items), 1))
        span = max(cols // per_row, 1)

        index = 0
        while index < len(items):
            chunk = items[index:index + per_row]
            label_row, value_row = self._current_row, self._current_row + 1
            for position, item in enumerate(chunk):
                c1 = position * span + 1
                c2 = (c1 + span - 1) if position < len(chunk) - 1 else cols
                fill = PatternFill('solid', fgColor=self._card_hex(item, position))
                self._merge_write(label_row, c1, c2, item.get('label'),
                                  font=self.CARD_LABEL_FONT, alignment=self.CENTER)
                cell = self._merge_write(value_row, c1, c2, None,
                                         font=self.CARD_VALUE_FONT, alignment=self.CENTER)
                cell.number_format = self._number_format(item.get('fmt')) or NUMBER_FORMAT
                for col in range(c1, c2 + 1):
                    self.ws.cell(row=label_row, column=col).fill = fill
                    self.ws.cell(row=value_row, column=col).fill = fill

                if item.get('excel_sum'):
                    self._deferred.append((value_row, c1, {'agg': 'sum', 'column': item['excel_sum']}))
                elif item.get('excel_formula'):
                    self._deferred.append((value_row, c1, {'agg': 'formula', 'template': item['excel_formula']}))
                else:
                    cell.value = item.get('value')

            self.ws.row_dimensions[label_row].height = 18
            self.ws.row_dimensions[value_row].height = 22
            self._border_box(label_row, 1, value_row, cols)
            self._current_row = value_row + 1
            index += per_row
        self._current_row += 1

    @staticmethod
    def _card_hex(item, position):
        colour = item.get('color')
        named = {'primary': '4E79A7', 'success': '59A14F', 'danger': 'E15759',
                 'warning': 'F28E2B', 'info': '76B7B2', 'muted': '6C757D'}
        if isinstance(colour, str):
            if colour in named:
                return named[colour]
            cleaned = colour.lstrip('#')
            if len(cleaned) == 6:
                return cleaned.upper()
        return PALETTE_HEX[position % len(PALETTE_HEX)]

    # ── info block ──────────────────────────────────────────────────────────
    def _write_info(self, section):
        data = section.get('data') or {}
        if not data:
            return
        self._write_band(section.get('header') or 'Report Parameters')
        cols = self._total_cols
        half = max(cols // 2, 2)
        start = self._current_row
        items = list(data.items())

        for i in range(0, len(items), 2):
            row = self._current_row
            key1, val1 = items[i]
            self._write_cell(row, 1, str(key1).replace('_', ' ').title(),
                             font=self.INFO_KEY_FONT, alignment=self.LEFT)
            self.ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=half)
            self._write_cell(row, 2, '' if val1 is None else str(val1),
                             font=self.INFO_VALUE_FONT, alignment=self.LEFT)
            if i + 1 < len(items):
                key2, val2 = items[i + 1]
                self._write_cell(row, half + 1, str(key2).replace('_', ' ').title(),
                                 font=self.INFO_KEY_FONT, alignment=self.LEFT)
                self.ws.merge_cells(start_row=row, start_column=half + 2, end_row=row, end_column=cols)
                self._write_cell(row, half + 2, '' if val2 is None else str(val2),
                                 font=self.INFO_VALUE_FONT, alignment=self.LEFT)
            self.ws.row_dimensions[row].height = 18
            self._current_row += 1

        self._border_box(start, 1, self._current_row - 1, cols)
        self._current_row += 1

    # ── breakdown (+ native chart) ──────────────────────────────────────────
    def _write_breakdown(self, section):
        rows = section.get('rows') or []
        if not rows:
            return
        self._write_band(section.get('header') or 'Breakdown')

        columns = list(section.get('columns') or [])
        share_column = section.get('share_column')

        header_row = self._current_row
        for index, col in enumerate(columns, start=1):
            cell = self._write_cell(header_row, index, col['label'],
                                    font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        share_col_index = None
        if share_column:
            share_col_index = len(columns) + 1
            cell = self._write_cell(header_row, share_col_index, 'Share',
                                    font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        self.ws.row_dimensions[header_row].height = 18
        self._current_row += 1

        # A breakdown column can carry a ``formula`` of its own (a rate derived
        # from two other columns in the same row). It is expanded after the loop,
        # once the table's row span is known, so ``{@key}`` ranges resolve too.
        letters = {col['key']: get_column_letter(i) for i, col in enumerate(columns, start=1)}
        formula_cells = []

        first_row = self._current_row
        for position, row_data in enumerate(rows):
            row = self._current_row
            for index, col in enumerate(columns, start=1):
                cell = self._write_cell(
                    row, index, self._excel_value(row_data.get(col['key']), col.get('fmt')),
                    font=self.CELL_FONT, alignment=self._alignment(col.get('align')))
                number_format = self._number_format(col.get('fmt'))
                if number_format:
                    cell.number_format = number_format
                if col.get('formula'):
                    formula_cells.append((row, index, col['formula']))
                if col.get('excel_agg'):
                    spec = dict(col['excel_agg'])
                    spec['criteria'] = row_data.get(spec.get('criteria_key'))
                    self._deferred.append((row, index, spec))
                if position % 2 == 1:
                    cell.fill = self.ALT_FILL
            if share_col_index:
                value_letter = get_column_letter(
                    next(i for i, c in enumerate(columns, start=1) if c['key'] == share_column))
                cell = self._write_cell(row, share_col_index, None,
                                        font=self.CELL_FONT, alignment=self.RIGHT)
                cell.number_format = PERCENT_FORMAT
                self._deferred.append((row, share_col_index, {
                    'agg': 'share', 'letter': value_letter,
                    'first': first_row, 'count': len(rows)}))
                if position % 2 == 1:
                    cell.fill = self.ALT_FILL
            self.ws.row_dimensions[row].height = 16
            self._current_row += 1
        last_row = self._current_row - 1

        for row, index, template in formula_cells:
            self.ws.cell(row=row, column=index).value = self._expand_row_formula(
                template, letters, row, first_row, last_row)

        totals = section.get('totals') or {}
        if totals:
            row = self._current_row
            self._write_cell(row, 1, 'Total', font=self.TOTAL_FONT, alignment=self.LEFT)
            for index, col in enumerate(columns, start=1):
                if col['key'] not in totals:
                    continue
                letter = get_column_letter(index)
                spec = totals[col['key']]
                value = (f'=SUM({letter}{first_row}:{letter}{last_row})'
                         if spec == 'sum' else self._excel_value(spec, col.get('fmt')))
                cell = self._write_cell(row, index, value, font=self.TOTAL_FONT,
                                        alignment=self._alignment(col.get('align')))
                cell.number_format = self._number_format(col.get('fmt')) or NUMBER_FORMAT
            for col in range(1, (share_col_index or len(columns)) + 1):
                self.ws.cell(row=row, column=col).fill = self.TOTAL_FILL
            self._current_row += 1

        width = share_col_index or len(columns)
        self._border_box(header_row, 1, self._current_row - 1, width)

        chart_spec = section.get('chart')
        if chart_spec and rows:
            self._add_native_chart(chart_spec, columns, header_row, first_row, last_row, width)
        self._current_row += 1

    def _add_native_chart(self, spec, columns, header_row, first_row, last_row, table_width):
        """Bind an openpyxl chart to the breakdown range just written."""
        try:
            index_of = {col['key']: i for i, col in enumerate(columns, start=1)}
            label_index = index_of.get(spec.get('label_column'))
            if not label_index:
                return
            categories = Reference(self.ws, min_col=label_index,
                                   min_row=first_row, max_row=last_row)
            kind = spec.get('kind')

            if kind in ('donut', 'pie'):
                value_index = index_of.get(spec.get('value_column'))
                if not value_index:
                    return
                chart = DoughnutChart(holeSize=45) if kind == 'donut' else PieChart()
                chart.add_data(Reference(self.ws, min_col=value_index,
                                         min_row=header_row, max_row=last_row),
                               titles_from_data=True)
                chart.dataLabels = DataLabelList()
                chart.dataLabels.showPercent = True
            elif kind in ('stacked_bar', 'grouped_bar'):
                series = spec.get('series') or []
                chart = BarChart()
                chart.type = 'col'
                chart.grouping = 'stacked' if kind == 'stacked_bar' else 'clustered'
                if kind == 'stacked_bar':
                    chart.overlap = 100
                for series_key, _ in series:
                    series_index = index_of.get(series_key)
                    if series_index:
                        chart.add_data(Reference(self.ws, min_col=series_index,
                                                 min_row=header_row, max_row=last_row),
                                       titles_from_data=True)
            elif kind == 'line':
                value_index = index_of.get(spec.get('value_column'))
                if not value_index:
                    return
                chart = LineChart()
                chart.add_data(Reference(self.ws, min_col=value_index,
                                         min_row=header_row, max_row=last_row),
                               titles_from_data=True)
            elif kind == 'pareto':
                value_index = index_of.get(spec.get('value_column'))
                cumulative_index = index_of.get(spec.get('cumulative_column') or 'cumulative_pct')
                if not value_index:
                    return
                chart = BarChart()
                chart.type = 'col'
                chart.add_data(Reference(self.ws, min_col=value_index,
                                         min_row=header_row, max_row=last_row),
                               titles_from_data=True)
                if cumulative_index:
                    curve = LineChart()
                    curve.add_data(Reference(self.ws, min_col=cumulative_index,
                                             min_row=header_row, max_row=last_row),
                                   titles_from_data=True)
                    curve.y_axis.axId = 200
                    curve.y_axis.title = 'Cumulative %'
                    curve.y_axis.crosses = 'max'
                    chart += curve
            else:  # ranked bar
                value_index = index_of.get(spec.get('value_column'))
                if not value_index:
                    return
                chart = BarChart()
                chart.type = 'bar'
                chart.add_data(Reference(self.ws, min_col=value_index,
                                         min_row=header_row, max_row=last_row),
                               titles_from_data=True)

            chart.set_categories(categories)
            chart.title = spec.get('title') or None
            chart.height, chart.width = 7.5, 13
            chart.style = 10
            anchor_col = get_column_letter(self._total_cols + 2)
            self.ws.add_chart(chart, f'{anchor_col}{self._chart_slot}')
            self._chart_slot += 16
        except Exception:
            # A chart must never break the workbook; the table below it still stands.
            pass

    # ── grouped detail table: banner + subtotal rows ────────────────────────
    @staticmethod
    def _group_label_text(row_data):
        text = str(row_data.get('__label__') or '')
        meta = row_data.get('__meta__') or {}
        parts = [f"{str(key).replace('_', ' ').title()}: {value}"
                 for key, value in meta.items() if value not in (None, '')]
        if parts:
            text = f"{text}   —   " + '    '.join(parts)
        return text

    def _write_group_banner(self, row, row_data, level, total_cols):
        level = min(max(level, 0), len(GROUP_FILLS) - 1)
        text = self._group_label_text(row_data)
        self._merge_write(row, 1, total_cols, text, font=GROUP_FONTS[level], alignment=self.LEFT)
        for col in range(1, total_cols + 1):
            self.ws.cell(row=row, column=col).fill = GROUP_FILLS[level]
        self.ws.row_dimensions[row].height = 18

    def _write_subtotal_row(self, row, row_data, columns, letters, offset, first, last, total_cols):
        grand = bool(row_data.get('__grand__'))
        fill = GRAND_TOTAL_FILL if grand else self.TOTAL_FILL
        label = row_data.get('__label__') or 'Total'
        label_end_col = max(1, offset + 1)
        if label_end_col > 1:
            self.ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=label_end_col)
        self._write_cell(row, 1, label, font=self.TOTAL_FONT, alignment=self.LEFT)
        for i, col in enumerate(columns, start=offset + 1):
            letter = letters.get(col['key'])
            if col['key'] not in row_data or not letter:
                continue
            formula = f'=SUBTOTAL(9,{letter}{first}:{letter}{last})' if last >= first else None
            cell = self._write_cell(row, i, formula, font=self.TOTAL_FONT,
                                    alignment=self._alignment(col.get('align')))
            cell.number_format = self._number_format(col.get('fmt')) or NUMBER_FORMAT
        for col in range(1, total_cols + 1):
            self.ws.cell(row=row, column=col).fill = fill
        self.ws.row_dimensions[row].height = 16

    # ── detail table ────────────────────────────────────────────────────────
    def _write_table(self, section):
        columns = list(section.get('columns') or [])
        rows = section.get('rows') or []
        serial = section.get('serial', True)
        self._write_band(section.get('header') or 'Details')

        if not rows:
            self._merge_write(self._current_row, 1, self._total_cols,
                              section.get('empty_text') or 'No records match the selected filters.',
                              font=self.NOTE_FONT, alignment=self.CENTER)
            self._current_row += 2
            return

        grouped = any(is_marker(r) for r in rows)

        offset = 1 if serial else 0
        letters = {col['key']: get_column_letter(i + offset + 1) for i, col in enumerate(columns)}
        total_cols = len(columns) + offset

        header_row = self._current_row
        if serial:
            cell = self._write_cell(header_row, 1, 'S/L', font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        for i, col in enumerate(columns, start=offset + 1):
            cell = self._write_cell(header_row, i, col['label'],
                                    font=self.HEADER_FONT, alignment=self.CENTER)
            cell.fill = self.HEADER_FILL
        self.ws.row_dimensions[header_row].height = 24
        self._current_row += 1

        first_row = self._current_row
        final_row = first_row + len(rows) - 1  # last physical row of the body, markers included
        group_stack = []       # LIFO: {'first_data_row', 'outline'}
        running_serial = 0

        for row_data in rows:
            if is_group_row(row_data):
                level = row_data.get('__level__', 0)
                banner_outline = len(group_stack)
                banner_row = self._current_row
                self._write_group_banner(banner_row, row_data, level, total_cols)
                if banner_outline > 0:
                    self.ws.row_dimensions[banner_row].outlineLevel = min(banner_outline, MAX_OUTLINE_LEVEL)
                group_stack.append({'first_data_row': banner_row + 1,
                                   'outline': min(banner_outline + 1, MAX_OUTLINE_LEVEL)})
                running_serial = 0
                self._current_row += 1
                continue

            if is_subtotal_row(row_data):
                frame = group_stack.pop() if group_stack else None
                first = frame['first_data_row'] if frame else first_row
                last = self._current_row - 1
                subtotal_row_num = self._current_row
                self._write_subtotal_row(subtotal_row_num, row_data, columns, letters, offset,
                                         first, last, total_cols)
                outline = (frame['outline'] - 1) if frame else 0
                if outline > 0:
                    self.ws.row_dimensions[subtotal_row_num].outlineLevel = outline
                self._current_row += 1
                continue

            # ordinary detail row
            row = self._current_row
            depth = group_stack[-1]['outline'] if group_stack else 0
            running_serial += 1
            if serial:
                cell = self._write_cell(row, 1, running_serial, font=self.CELL_FONT, alignment=self.CENTER)
                if running_serial % 2 == 0:
                    cell.fill = self.ALT_FILL
            for i, col in enumerate(columns, start=offset + 1):
                template = col.get('formula')
                if template:
                    value = self._expand_row_formula(template, letters, row, first_row, final_row)
                else:
                    value = self._excel_value(row_data.get(col['key']), col.get('fmt'))
                cell = self._write_cell(row, i, value, font=self.CELL_FONT,
                                        alignment=self._alignment(col.get('align')))
                number_format = self._number_format(col.get('fmt'))
                if number_format:
                    cell.number_format = number_format
                if running_serial % 2 == 0:
                    cell.fill = self.ALT_FILL
            if depth > 0:
                self.ws.row_dimensions[row].outlineLevel = depth
            self.ws.row_dimensions[row].height = 16
            self._current_row += 1
        last_row = self._current_row - 1

        totals = section.get('totals') or {}
        if totals:
            row = self._current_row
            self._write_cell(row, 1, 'Total', font=self.TOTAL_FONT, alignment=self.CENTER)
            for i, col in enumerate(columns, start=offset + 1):
                if col['key'] not in totals:
                    continue
                letter = get_column_letter(i)
                spec = totals[col['key']]
                if spec == 'sum':
                    func = 'SUBTOTAL(9,' if grouped else 'SUM('
                    value = f'={func}{letter}{first_row}:{letter}{last_row})'
                else:
                    value = self._excel_value(spec, col.get('fmt'))
                cell = self._write_cell(row, i, value, font=self.TOTAL_FONT,
                                        alignment=self._alignment(col.get('align')))
                cell.number_format = self._number_format(col.get('fmt')) or NUMBER_FORMAT
            for col in range(1, total_cols + 1):
                self.ws.cell(row=row, column=col).fill = self.TOTAL_FILL
            self.ws.row_dimensions[row].height = 18
            self._current_row += 1

        self._border_box(header_row, 1, self._current_row - 1, total_cols)
        self._current_row += 1

        self._detail = {'letters': letters, 'first_row': first_row, 'last_row': last_row,
                        'grouped': grouped}
        if not grouped:
            # Filterable, scrollable detail — the table people actually work in.
            # Skipped when grouped: a filter would hide banner rows out of step
            # with their detail rows and desynchronise the grouping.
            self.ws.auto_filter.ref = (
                f'A{header_row}:{get_column_letter(total_cols)}{last_row}')
        self._freeze_header(header_row, first_row)
        self._apply_column_widths(columns, serial)

    def _rows_height(self, last_row):
        """Height in points of rows 1..``last_row``, honouring the heights we set."""
        dimensions = self.ws.row_dimensions
        total = 0.0
        for row in range(1, last_row + 1):
            dimension = dimensions.get(row)
            height = getattr(dimension, 'height', None) if dimension is not None else None
            total += float(height) if height else DEFAULT_ROW_HEIGHT
        return total

    def _freeze_header(self, header_row, first_row):
        """
        Pin the detail header when it can be pinned cheaply, the title otherwise.

        The detail table sits below the cards, the parameters and every breakdown,
        and freezing its first data row freezes that entire band with it. On any
        report with a few breakdown rows the band is taller than the Excel window,
        so the frozen pane swallows the viewport and the sheet cannot be scrolled
        at all. Pin the detail header only while the band above it stays inside
        :data:`FREEZE_HEIGHT_BUDGET`; past that, pin the title band alone — two
        rows, always safe — and let the sheet move.
        """
        fits = self._rows_height(header_row) <= FREEZE_HEIGHT_BUDGET
        self.ws.freeze_panes = f'A{first_row if fits else TITLE_BAND_ROWS + 1}'

    @staticmethod
    def _expand_row_formula(template, letters, row, first_row, last_row):
        """
        Expand a column formula template for one row.

        ``{key}``   -> that column's cell on this row      (``E12``)
        ``{@key}``  -> that column's whole absolute range  (``$E$12:$E$40``),
                       for share-of-total style formulas.
        """
        formula = template
        for key, letter in letters.items():
            formula = formula.replace('{@' + key + '}',
                                      f'${letter}${first_row}:${letter}${last_row}')
        for key, letter in letters.items():
            formula = formula.replace('{' + key + '}', f'{letter}{row}')
        return formula

    def _apply_column_widths(self, columns, serial):
        if serial:
            self.ws.column_dimensions['A'].width = 6
        offset = 1 if serial else 0
        for i, col in enumerate(columns, start=offset + 1):
            width = col.get('excel_width')
            if not width:
                base = len(str(col['label'])) * 1.25 + 4
                width = 15 if col.get('fmt') in NUMERIC_FORMATS else max(base, 14)
            self.ws.column_dimensions[get_column_letter(i)].width = min(max(width, 8), 46)

    # ── note ────────────────────────────────────────────────────────────────
    def _write_note(self, section):
        if section.get('header'):
            self._write_band(section['header'])
        cell = self._merge_write(self._current_row, 1, self._total_cols,
                                 section.get('text') or '', font=self.NOTE_FONT,
                                 alignment=self.WRAP_LEFT)
        cell.alignment = self.WRAP_LEFT
        self.ws.row_dimensions[self._current_row].height = 34
        self._current_row += 2

    # ── deferred formula resolution ─────────────────────────────────────────
    def _resolve_deferred(self):
        detail = self._detail
        for row, col, spec in self._deferred:
            formula = self._deferred_formula(spec, detail)
            cell = self.ws.cell(row=row, column=col)
            if formula is None:
                if cell.value is None:
                    cell.value = 0
                continue
            cell.value = formula

    @staticmethod
    def _excel_criteria(value):
        """
        Quote-safe, wildcard-safe SUMIF/COUNTIF criteria.

        Excel treats ``*`` and ``?`` in a criteria string as wildcards, so an
        item named "Rod 12mm * 6m" would silently match several other rows and
        over-state its breakdown line. ``~`` escapes them — and must itself be
        escaped first.
        """
        text = str(value if value is not None else '')
        return (text.replace('~', '~~')
                .replace('*', '~*')
                .replace('?', '~?')
                .replace('"', '""'))

    def _deferred_formula(self, spec, detail):
        agg = spec.get('agg')
        # 'share' specs are resolved earlier by _resolve_shares (they reference their
        # own breakdown table, not the detail range) and never reach here.
        if not detail:
            return None
        letters, first, last = detail['letters'], detail['first_row'], detail['last_row']
        grouped = bool(detail.get('grouped'))
        if agg == 'sum':
            letter = letters.get(spec.get('column'))
            if not letter:
                return None
            func = 'SUBTOTAL(9,' if grouped else 'SUM('
            return f'={func}{letter}{first}:{letter}{last})'
        if agg == 'formula':
            template = spec.get('template') or ''
            for key, letter in letters.items():
                template = template.replace('{' + key + '}', f'{letter}{first}:{letter}{last}')
            return template
        if agg in ('sumif', 'countif'):
            criteria_letter = letters.get(spec.get('criteria_column'))
            if not criteria_letter:
                return None
            criteria = self._excel_criteria(spec.get('criteria'))
            criteria_range = f'{criteria_letter}${first}:{criteria_letter}${last}'
            if agg == 'countif':
                return f'=COUNTIF({criteria_range},"{criteria}")'
            value_letter = letters.get(spec.get('value_column'))
            if not value_letter:
                return None
            return (f'=SUMIF({criteria_range},"{criteria}",'
                    f'{value_letter}${first}:{value_letter}${last})')
        return None

    # ── assembly ────────────────────────────────────────────────────────────
    def _resolve_shares(self):
        """Share cells are relative to their own breakdown table, not the detail."""
        remaining = []
        for row, col, spec in self._deferred:
            if spec.get('agg') != 'share':
                remaining.append((row, col, spec))
                continue
            letter, first, count = spec['letter'], spec['first'], spec['count']
            last = first + count - 1
            total = f'SUM(${letter}${first}:${letter}${last})'
            self.ws.cell(row=row, column=col).value = (
                f'=IF({total}=0,0,{letter}{row}/{total}*100)')
        self._deferred = remaining

    @staticmethod
    def _measure_columns(sections):
        detail = find_detail_section(sections)
        if detail:
            return max(len(detail.get('columns') or []) + (1 if detail.get('serial', True) else 0), 6)
        widest = 6
        for section in sections:
            if section.get('kind') == 'breakdown':
                widest = max(widest, len(section.get('columns') or []) + 1)
        return widest

    def render(self, sections, file_name):
        self._total_cols = self._measure_columns(sections)
        self._write_report_header()

        for section in sections:
            kind = section.get('kind')
            if kind == 'cards':
                self._write_cards(section)
            elif kind == 'info':
                self._write_info(section)
            elif kind == 'breakdown':
                self._write_breakdown(section)
            elif kind == 'table':
                self._write_table(section)
            elif kind == 'note':
                self._write_note(section)

        self._resolve_shares()
        self._resolve_deferred()
        self._write_report_footer()
        self.ws.sheet_view.showGridLines = False

        buffer = BytesIO()
        self.wb.save(buffer)
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="{file_name}.xlsx"'
        return response
