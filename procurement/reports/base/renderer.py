"""
The report base class every procurement report subclasses.

A report supplies its identity (name, orientation) and one method — ``build``
— that turns request params into ``(company, sub_title, sections)``.
Everything else (permission-checked company resolution, filename convention,
PDF/Excel rendering) is handled by the domain-neutral
:class:`~report_engine.renderer.BaseSectionReport`; this module just binds it
to :class:`~.report_context.ProcurementReportContext`.
"""

from report_engine.renderer import BaseSectionReport, render_pdf, render_excel  # noqa: F401

from .report_context import ProcurementReportContext


class BaseProcurementReport(BaseSectionReport):
    """
    Subclass contract::

        class POStatusReport(BaseProcurementReport):
            REPORT_NAME = 'PO Status & Fulfilment'
            IS_LANDSCAPE = True

            def build(self, params):
                company = self.ctx.resolve_company(params)
                ...
                return {'company': company, 'sub_title': ..., 'sections': [...]}
    """

    CONTEXT_CLASS = ProcurementReportContext
