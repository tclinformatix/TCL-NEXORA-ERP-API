"""
The report base class every sales report subclasses — binds the domain-neutral
:class:`~report_engine.renderer.BaseSectionReport` to :class:`~.report_context.SalesReportContext`.
"""

from report_engine.renderer import BaseSectionReport, render_pdf, render_excel  # noqa: F401

from .report_context import SalesReportContext


class BaseSalesReport(BaseSectionReport):
    """
    Subclass contract::

        class SalesRegisterReport(BaseSalesReport):
            REPORT_NAME = 'Sales Register'

            def build(self, params):
                company = self.ctx.resolve_company(params)
                ...
                return {'company': company, 'sub_title': ..., 'sections': [...]}
    """

    CONTEXT_CLASS = SalesReportContext
