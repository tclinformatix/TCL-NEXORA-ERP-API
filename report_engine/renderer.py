"""
The report base class every section-spec report subclasses.

A report supplies its identity (name, orientation), the request-scoped context
class it needs (company resolution, filter parsing — domain-specific, e.g.
``InventoryReportContext`` or ``RequisitionReportContext``), and one method —
``build`` — that turns request params into ``(company, sub_title, sections)``.
Everything else (filename convention, PDF/Excel rendering) is handled here, so
a new report is a single small file.
"""

from .excel_export_utils import SectionReportExcelExportUtil
from .pdf_export_utils import SectionReportPDFExportUtil
from .formatting import build_report_filename


class BaseSectionReport:
    """
    Subclass contract::

        class StockOnHandReport(BaseSectionReport):
            CONTEXT_CLASS = InventoryReportContext
            REPORT_NAME = 'Stock on Hand'
            IS_LANDSCAPE = True

            def build(self, params):
                company = self.ctx.resolve_company(params)
                ...
                return {'company': company, 'sub_title': ..., 'sections': [...]}

    A domain base class (``BaseInventoryReport``, ``BaseRequisitionReport``) sets
    ``CONTEXT_CLASS`` once so individual reports don't repeat it.
    """

    REPORT_NAME = 'Report'
    IS_LANDSCAPE = True
    SHEET_TITLE = None
    CONTEXT_CLASS = None

    def __init__(self, request):
        self.request = request
        self.ctx = self._make_context(request)

    def _make_context(self, request):
        if self.CONTEXT_CLASS is None:
            raise NotImplementedError(
                f'{type(self).__name__} must set CONTEXT_CLASS or override _make_context().')
        return self.CONTEXT_CLASS(request)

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
        exporter = SectionReportPDFExportUtil(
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
        exporter = SectionReportExcelExportUtil(
            request=self.request,
            company_name=prepared['company_name'],
            report_title=self.REPORT_NAME,
            sub_title=prepared['sub_title'],
            company_reference_id=prepared['company_reference_id'],
            sheet_title=self.SHEET_TITLE or self.REPORT_NAME,
        )
        return exporter.render(prepared['sections'], prepared['file_name'])

    def preview(self, params):
        """
        The same sections the exports use, as plain JSON for the on-screen hub —
        one data path means the preview can never disagree with the PDF.
        """
        prepared = self._prepared(params)
        return {
            'report': self.REPORT_NAME,
            'company_name': prepared['company_name'],
            'sub_title': prepared['sub_title'],
            'file_name': prepared['file_name'],
            'sections': _jsonable(prepared['sections']),
        }


def _jsonable(sections):
    """Strip renderer-only keys so the hub receives a clean, small payload."""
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


def render_pdf(request, report_class, params):
    return report_class(request).generate_pdf(params)


def render_excel(request, report_class, params):
    return report_class(request).generate_excel(params)
