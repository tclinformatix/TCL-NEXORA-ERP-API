"""
Chart of Accounts export: PDF (landscape tree), Excel and JSON.

All three formats are built from the same filtered tree, so they can never disagree about which
accounts a set of filters selects. Filters are combined, and the parents of a selected account
are always kept — even when they do not match themselves — so the hierarchy stays connected.
Those parents carry ``is_match=False`` and are printed in grey.
"""

import json
from dataclasses import dataclass

from django.http import HttpResponse
from django.utils.timezone import localtime, now
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import CondPageBreak, Flowable, Paragraph, Spacer, Table, TableStyle

from accounting.models import Account
from accounting.reports.base import (
    FMT_INT, BaseAccountingReport, SectionReportExcelExportUtil, SectionReportPDFExportUtil,
    build_report_filename, coa_scope_label, column, escape_markup, info_section, note_section,
    pdf_safe, table_section, truthy,
)
from report_engine.excel_export_utils import MAX_OUTLINE_LEVEL
from report_engine.pdf_export_utils import BAND_COLOR, BOX_COLOR, GRID_COLOR, HEADER_BG

EMPTY_TEXT = 'No accounts match the selected filters.'
PARENTS_NOTE = ('Accounts in grey do not match the filters themselves. They are shown because an '
                'account below them does.')
BALANCE_SHORT = {'DEBIT': 'DR', 'CREDIT': 'CR'}


@dataclass
class TreeRow:
    """One account at its place in the printed tree."""
    account: Account
    level: int
    is_match: bool
    is_last: bool     # last child of its parent: its connector stops here
    rails: tuple      # for each ancestor below the root, whether its line continues past this row


class AccountForest:
    """The accounts a set of filters selects, with their parents, grouped by chart."""

    def __init__(self, accounts, is_match):
        by_id = {account.id: account for account in accounts}
        self.match_ids = {account.id for account in accounts if is_match(account)}

        kept = set()
        for account_id in self.match_ids:
            while account_id in by_id and account_id not in kept:
                kept.add(account_id)
                account_id = by_id[account_id].parent_id

        self.total = len(kept)
        self.has_unmatched_parents = len(kept) > len(self.match_ids)
        self.children = {}
        roots = {}
        for account in accounts:     # already ordered by code
            if account.id not in kept:
                continue
            if account.parent_id in kept:
                self.children.setdefault(account.parent_id, []).append(account)
            else:
                roots.setdefault(account.reference_id or '', []).append(account)
        #: ``[(reference_id, [root accounts])]`` — the mother COA ('') sorts first.
        self.charts = sorted(roots.items())

    def rows(self, roots):
        """Depth-first rows of one chart, each knowing which connector lines pass through it."""
        rows = []

        def walk(account, level, is_last, rails):
            rows.append(TreeRow(account, level, account.id in self.match_ids, is_last, rails))
            children = self.children.get(account.id, [])
            child_rails = rails + (not is_last,) if level else ()
            for position, child in enumerate(children, start=1):
                walk(child, level + 1, position == len(children), child_rails)

        for root in roots:
            walk(root, 0, True, ())
        return rows

    def nested(self, account):
        """One account and everything below it, as plain JSON. No database ids."""
        return {
            'code': account.code,
            'name': account.name,
            'account_type': account.account_type,
            'normal_balance': account.normal_balance,
            'description': account.description,
            'is_header': account.is_header,
            'is_active': account.is_active,
            'is_match': account.id in self.match_ids,
            'children': [self.nested(child) for child in self.children.get(account.id, [])],
        }


def _chart_label(account):
    return coa_scope_label({
        'coa_entity_type': account.coa_entity_type,
        'coa_entity_id': account.coa_entity_id,
        'coa_entity_name': account.coa_entity_name,
        'reference_id': account.reference_id,
    })


def _account_label(account):
    """``code - name``, the way an account is printed in the PDF and Excel."""
    return f'{account.code} - {account.name}' if account.code else account.name


class TreeCell(Flowable):
    """
    An account label with the connector lines joining it to its parent and siblings.

    The lines run the full height of the cell, so the table must give this column no vertical
    padding and no other cell in the row may be taller; otherwise the lines break between rows.
    """

    STEP = 14
    PAD = 3
    LINE_COLOR = colors.HexColor('#8A94A3')

    def __init__(self, row, style):
        super().__init__()
        self.row = row
        self.paragraph = Paragraph(escape_markup(_account_label(row.account)), style)

    def wrap(self, available_width, available_height):
        level = self.row.level
        # A very deep chart narrows its indent rather than squeezing the name out of the column.
        self.step = min(self.STEP, available_width * 0.5 / level) if level else self.STEP
        self.indent = level * self.step
        _, self.text_height = self.paragraph.wrap(
            available_width - self.indent - self.PAD, available_height)
        self.width = available_width
        self.height = self.text_height + 2 * self.PAD
        return self.width, self.height

    def draw(self):
        canvas = self.canv
        level = self.row.level
        if level:
            canvas.saveState()
            canvas.setStrokeColor(self.LINE_COLOR)
            canvas.setLineWidth(0.7)
            for depth, continues in enumerate(self.row.rails):
                if continues:
                    x = (depth + 0.5) * self.step
                    canvas.line(x, 0, x, self.height)
            x = (level - 0.5) * self.step
            # Level with the first line of the name, which may wrap.
            elbow = self.height - self.PAD - self.paragraph.style.leading / 2
            canvas.line(x, elbow if self.row.is_last else 0, x, self.height)
            canvas.line(x, elbow, self.indent - 1.5, elbow)
            canvas.restoreState()
        self.paragraph.drawOn(canvas, self.indent + 1, self.PAD)


class ChartOfAccountsPDF(SectionReportPDFExportUtil):
    """Adds a ``tree`` section to the shared renderer."""

    COLUMNS = (('Account', 0.48), ('Type', 0.11), ('Balance', 0.06), ('Status', 0.07),
               ('Description', 0.28))
    GREY = colors.HexColor('#8A8F98')

    def _setup_report_styles(self):
        super()._setup_report_styles()
        self.tree_styles = {
            (bold, grey): ParagraphStyle(
                f'Tree{bold}{grey}', parent=self.styles['Normal'], fontSize=8, leading=10,
                fontName='Helvetica-Bold' if bold else 'Helvetica',
                textColor=self.GREY if grey else colors.black)
            for bold in (True, False) for grey in (True, False)
        }

    @staticmethod
    def _one_line(value, style, width):
        """Cut text to a single line, so no cell can be taller than its tree cell."""
        text = ' '.join(pdf_safe(value).split())

        def fits(candidate):
            return stringWidth(candidate, style.fontName, style.fontSize) <= width

        if not fits(text):
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                if fits(text[:middle].rstrip() + '…'):
                    low = middle
                else:
                    high = middle - 1
            text = text[:low].rstrip() + '…'
        return Paragraph(escape_markup(text), style)

    def _tree_element(self, section):
        available = self._get_available_width()
        widths = [available * share for _, share in self.COLUMNS]
        data = [[self._cell(label, self.head_cell) for label, _ in self.COLUMNS]]
        for row in section['rows']:
            account = row.account
            style = self.tree_styles[False, not row.is_match]
            values = (account.get_account_type_display(),
                      BALANCE_SHORT.get(account.normal_balance, '-'),
                      'Active' if account.is_active else 'Inactive', account.description)
            data.append(
                [TreeCell(row, self.tree_styles[account.is_header, not row.is_match])]
                + [self._one_line(value, style, width - 8)
                   for value, width in zip(values, widths[1:])])

        table = Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), HEADER_BG),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, BAND_COLOR]),
            ('BOX', (0, 0), (-1, -1), 0.8, BOX_COLOR),
            ('LINEAFTER', (0, 0), (-2, -1), 0.3, GRID_COLOR),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('TOPPADDING', (0, 0), (-1, 0), 3),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 3),
            ('TOPPADDING', (0, 1), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 0),
        ]))
        return [CondPageBreak(1.2 * inch), self._build_section_header_table(section['header']),
                Spacer(1, 0.05 * inch), table, Spacer(1, 0.15 * inch)]

    def _section_element(self, section):
        if section.get('kind') == 'tree':
            return self._tree_element(section)
        return super()._section_element(section)


class ChartOfAccountsExcel(SectionReportExcelExportUtil):
    """The shared workbook, with names indented and rows grouped by tree level."""

    @staticmethod
    def _clean(value):
        return ILLEGAL_CHARACTERS_RE.sub('', value) if isinstance(value, str) else value

    @staticmethod
    def _as_text(cell):
        # This workbook has no formulas, so a value starting with "=" is somebody's text.
        if cell.data_type == 'f':
            cell.data_type = 's'
        return cell

    def _write_cell(self, row, col, value, font=None, alignment=None):
        return self._as_text(super()._write_cell(row, col, self._clean(value), font, alignment))

    def _merge_write(self, row, col_start, col_end, value, font=None, alignment=None):
        return self._as_text(super()._merge_write(
            row, col_start, col_end, self._clean(value), font, alignment))

    def _write_table(self, section):
        super()._write_table(section)
        if not section['rows']:
            return
        name_col = next(i for i, col in enumerate(section['columns'], start=1)
                        if col['key'] == 'name')
        self.ws.sheet_properties.outlinePr.summaryBelow = False
        for number, row in enumerate(section['rows'], start=self._detail['first_row']):
            level = row['level'] - 1
            self.ws.row_dimensions[number].outlineLevel = min(level, MAX_OUTLINE_LEVEL)
            cell = self.ws.cell(row=number, column=name_col)
            cell.alignment = Alignment(horizontal='left', vertical='center', indent=level * 2)
            cell.font = Font(name='Calibri', size=11, bold=row['is_header'],
                             color=None if row['is_match'] else '8A8F98')


class ChartOfAccountsReport(BaseAccountingReport):
    """Query params: ``company_id`` (required), ``account_type``, ``show_inactive``, ``search``."""

    REPORT_NAME = 'Chart of Accounts'
    IS_LANDSCAPE = True

    def _load(self, params):
        company = self.ctx.resolve_company(params)
        account_type = (params.get('account_type') or '').strip().upper()
        show_inactive = truthy(params.get('show_inactive'))
        search = (params.get('search') or '').strip()
        needle = search.lower()

        def is_match(account):
            return ((show_inactive or account.is_active)
                    and (not account_type or account.account_type == account_type)
                    and (not needle or needle in account.name.lower()
                         or needle in account.code.lower()))

        accounts = list(Account.objects.filter(company=company).order_by('code'))
        filters = {'account_type': account_type, 'show_inactive': show_inactive, 'search': search}
        return company, filters, AccountForest(accounts, is_match)

    def _info(self, company, filters, forest):
        types = dict(Account.ACCOUNT_TYPES)
        return info_section({
            'company': company.company_name,
            'account_type': types.get(filters['account_type'], filters['account_type']) or 'All',
            'inactive_accounts': 'Included' if filters['show_inactive'] else 'Excluded',
            'search': filters['search'] or '-',
            'total_accounts': forest.total,
        }, header='Filters')

    def _sections(self, company, filters, forest, detail_sections):
        sections = [self._info(company, filters, forest)]
        if not forest.total:
            return sections + [note_section(EMPTY_TEXT)]
        if forest.has_unmatched_parents:
            sections.append(note_section(PARENTS_NOTE))
        return sections + detail_sections(forest)

    def _render(self, params, exporter_class, detail_sections, **options):
        company, filters, forest = self._load(params)
        exporter = exporter_class(
            request=self.request, company_name=company.company_name or 'NEXORA',
            report_title=self.REPORT_NAME, company_reference_id=company.reference_id or '',
            **options)
        return exporter.render(self._sections(company, filters, forest, detail_sections),
                               build_report_filename(company, self.REPORT_NAME))

    # ── PDF ─────────────────────────────────────────────────────────────────
    @staticmethod
    def _tree_sections(forest):
        return [{'kind': 'tree', 'header': _chart_label(roots[0]), 'rows': forest.rows(roots)}
                for _, roots in forest.charts]

    def generate_pdf(self, params):
        return self._render(params, ChartOfAccountsPDF, self._tree_sections,
                            is_landscape=self.IS_LANDSCAPE)

    # ── Excel ───────────────────────────────────────────────────────────────
    @staticmethod
    def _sheet_sections(forest):
        columns = [
            column('name', 'Account', excel_width=46),
            column('level', 'Level', FMT_INT, align='center', excel_width=9),
            column('type', 'Type', excel_width=20),
            column('balance', 'Normal Balance', align='center', excel_width=16),
            column('status', 'Status', align='center', excel_width=12),
            column('description', 'Description', excel_width=46),
        ]
        if any(reference_id for reference_id, _ in forest.charts):
            columns.insert(1, column('chart', 'Chart', excel_width=32))

        rows = []
        for _, roots in forest.charts:
            label = _chart_label(roots[0])
            for row in forest.rows(roots):
                account = row.account
                rows.append({
                    'name': _account_label(account), 'chart': label,
                    'level': row.level + 1, 'type': account.get_account_type_display(),
                    'balance': account.get_normal_balance_display(),
                    'status': 'Active' if account.is_active else 'Inactive',
                    'description': account.description,
                    'is_header': account.is_header, 'is_match': row.is_match,
                })
        return [table_section('Accounts', columns, rows, serial=False)]

    def generate_excel(self, params):
        return self._render(params, ChartOfAccountsExcel, self._sheet_sections,
                            sheet_title=self.REPORT_NAME)

    # ── JSON ────────────────────────────────────────────────────────────────
    def generate_json(self, params):
        company, filters, forest = self._load(params)
        payload = {
            'report': self.REPORT_NAME,
            'company': company.company_name,
            'generated_at': localtime(now()).isoformat(timespec='seconds'),
            'filters': filters,
            'total_accounts': forest.total,
            'charts': [{
                'label': _chart_label(roots[0]),
                'reference_id': reference_id,
                'entity_type': roots[0].coa_entity_type,
                'entity_name': roots[0].coa_entity_name,
                'accounts': [forest.nested(root) for root in roots],
            } for reference_id, roots in forest.charts],
        }
        response = HttpResponse(json.dumps(payload, ensure_ascii=False, indent=2),
                                content_type='application/json')
        response['Content-Disposition'] = (
            f'attachment; filename="{build_report_filename(company, self.REPORT_NAME)}.json"')
        return response
