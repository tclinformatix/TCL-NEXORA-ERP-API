"""
The report base class every project_management report subclasses.

A report supplies its identity (name, orientation) and one method — ``build`` —
that turns request params into ``(company, sub_title, sections)``. Everything
else (company resolution, filename convention, PDF/Excel/preview rendering) is
inherited, so a new report is a single small file.

The rendering itself lives in the domain-neutral ``report_engine`` package,
shared with inventory, requisition, procurement and accounting. This module used
to carry its own forked copy of both renderers; the fork predated the
grouped-table markers (``group_row`` / ``subtotal_row``), which is exactly what
this module's three parent/child hierarchies need, so it was dropped rather than
brought back into sync by hand. Mirrors
``requisition_management.reports.base.renderer``.
"""

from report_engine.renderer import (  # noqa: F401 - re-exported for report modules
    BaseSectionReport, render_excel, render_pdf,
)

from .report_context import ProjectReportContext


class BaseProjectReport(BaseSectionReport):
    """
    Subclass contract::

        class ProjectPnLReport(BaseProjectReport):
            REPORT_NAME = 'Project Profit & Loss'
            IS_LANDSCAPE = True
            SHEET_TITLE = 'Project P&L'

            def build(self, params):
                company = self.ctx.resolve_company(params)
                project = self.ctx.require_project(params, company)
                ...
                return {'company': company, 'sub_title': ..., 'sections': [...]}
    """

    CONTEXT_CLASS = ProjectReportContext
    REPORT_NAME = 'Project Management Report'
    IS_LANDSCAPE = False
    SHEET_TITLE = None
