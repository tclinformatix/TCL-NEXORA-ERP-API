"""
The report base class every production report subclasses — binds the domain-neutral
:class:`~report_engine.renderer.BaseSectionReport` to :class:`~.report_context.ProductionReportContext`.
"""

from report_engine.renderer import BaseSectionReport, render_pdf, render_excel  # noqa: F401

from .report_context import ProductionReportContext


class BaseProductionReport(BaseSectionReport):
    CONTEXT_CLASS = ProductionReportContext
