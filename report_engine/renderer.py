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
from .sections import find_detail_section, paginate_grouped_rows, resolve_totals

_DEFAULT_PREVIEW_PAGE_SIZE = 25
_MAX_PREVIEW_PAGE_SIZE = 200


def _to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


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

        When ``page`` is present in ``params``, the detail table (the first
        ``kind == 'table'`` section) is sliced server-side and pagination
        metadata (``page``/``page_size``/``total_count``/``total_pages``/
        ``has_next``) is attached at the top level. Omitting ``page`` returns
        the full, unpaginated payload exactly as before — this keeps the
        change additive for any caller that doesn't ask for a page.

        A paged detail table also carries ``resolved_totals``: its ``totals``
        worked out over every row of the report. A client must not add up the
        rows it was sent and call that the total, because it only has one page.
        """
        prepared = self._prepared(params)
        sections = _jsonable(prepared['sections'])
        meta = {}
        if params.get('page') is not None:
            page_no = max(1, _to_int(params.get('page'), 1))
            page_size = min(max(1, _to_int(params.get('page_size'), _DEFAULT_PREVIEW_PAGE_SIZE)),
                            _MAX_PREVIEW_PAGE_SIZE)
            detail = find_detail_section(sections)
            if detail is not None:
                rows = detail['rows']
                detail['resolved_totals'] = resolve_totals(detail.get('totals'), rows)
                if detail.get('grouped'):
                    pages = paginate_grouped_rows(rows, page_size)
                    total_pages = max(1, len(pages))
                    page_no = min(page_no, total_pages)
                    detail['rows'] = pages[page_no - 1] if pages else []
                else:
                    total_pages = max(1, -(-len(rows) // page_size))
                    page_no = min(page_no, total_pages)
                    start = (page_no - 1) * page_size
                    detail['rows'] = rows[start:start + page_size]
                meta = {
                    'page': page_no, 'page_size': page_size, 'total_count': len(rows),
                    'total_pages': total_pages, 'has_next': page_no < total_pages,
                }
        return {
            'report': self.REPORT_NAME,
            'company_name': prepared['company_name'],
            'sub_title': prepared['sub_title'],
            'file_name': prepared['file_name'],
            'sections': sections,
            **meta,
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
