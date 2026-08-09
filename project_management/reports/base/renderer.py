"""
The report base class every project_management list report subclasses.

A report supplies its identity (name, orientation) and one method — ``build`` —
that turns request params into ``(company, sub_title, sections)``. Everything
else (permission-checked company resolution, filename convention, PDF/Excel
rendering) is handled here, so a new report is a single small file. Mirrors
``inventory_management/reports/base/renderer.py``.
"""

from .excel_export_utils import ProjectReportExcelExportUtil
from .pdf_export_utils import ProjectReportPDFExportUtil
from .report_context import ProjectReportContext, build_report_filename


class BaseProjectReport:
    """
    Subclass contract::

        class WorkTypeReport(BaseProjectReport):
            REPORT_NAME = 'Work Types'
            IS_LANDSCAPE = False

            def build(self, params):
                company = self.ctx.resolve_company(params)
                ...
                return {'company': company, 'sub_title': ..., 'sections': [...]}
    """

    REPORT_NAME = 'Project Management Report'
    IS_LANDSCAPE = False
    SHEET_TITLE = None

    def __init__(self, request):
        self.request = request
        self.ctx = ProjectReportContext(request)

    # ── subclass hook ───────────────────────────────────────────────────────
    def build(self, params):  # pragma: no cover - abstract
        raise NotImplementedError('Report must implement build(params).')

    # ── shared rendering ────────────────────────────────────────────────────
    def _prepared(self, params):
        result = self.build(params)
        company = result.get('company')
        return {
            'company': company,
            'company_name': getattr(company, 'company_name', '') or 'NEXORA',
            'company_reference_id': getattr(company, 'reference_id', '') or '',
            'sub_title': result.get('sub_title') or '',
            'sections': result.get('sections') or [],
            'file_name': build_report_filename(company, self.REPORT_NAME),
            'is_landscape': result.get('is_landscape', self.IS_LANDSCAPE),
        }

    def generate_pdf(self, params):
        prepared = self._prepared(params)
        exporter = ProjectReportPDFExportUtil(
            request=self.request,
            company_name=prepared['company_name'],
            report_title=self.REPORT_NAME,
            sub_title=prepared['sub_title'],
            is_landscape=prepared['is_landscape'],
            company_reference_id=prepared['company_reference_id'],
        )
        return exporter.render(prepared['sections'], prepared['file_name'])

    def generate_excel(self, params):
        prepared = self._prepared(params)
        exporter = ProjectReportExcelExportUtil(
            request=self.request,
            company_name=prepared['company_name'],
            report_title=self.REPORT_NAME,
            sub_title=prepared['sub_title'],
            company_reference_id=prepared['company_reference_id'],
            sheet_title=self.SHEET_TITLE or self.REPORT_NAME,
        )
        return exporter.render(prepared['sections'], prepared['file_name'])

    def preview(self, params):
        """The same sections the exports use, as plain JSON — kept available for
        a future on-screen preview, though nothing calls it yet."""
        prepared = self._prepared(params)
        return {
            'report': self.REPORT_NAME,
            'company_name': prepared['company_name'],
            'sub_title': prepared['sub_title'],
            'file_name': prepared['file_name'],
            'sections': _jsonable(prepared['sections']),
        }


def _jsonable(sections):
    """Strip renderer-only keys so a JSON consumer receives a clean, small payload."""
    cleaned = []
    for section in sections:
        item = {k: v for k, v in section.items() if k not in ('empty_text',)}
        if 'columns' in item:
            item['columns'] = [
                {'key': c['key'], 'label': c['label'], 'fmt': c.get('fmt'),
                 'align': c.get('align')}
                for c in item['columns']
            ]
        cleaned.append(item)
    return cleaned
