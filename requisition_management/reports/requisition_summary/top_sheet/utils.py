from ....requisition_summary.models import DailyRequisitionSummaryHeader
from ..common.one_page_pdf import export_file_name
from .pdf_export_utils import TopSheetPDFExportUtil
from .excel_export_utils import TopSheetExcelExportUtil
from decimal import Decimal
from datetime import datetime


class ExportDailySiteRequisitionSummaryTopSheetUtils:

    def __init__(self, request):
        self.request = request

    def _build_context(self, date, project_id=None):
        try:
            headers = DailyRequisitionSummaryHeader.objects.select_related(
                'project', 'project__project_type__company'
            ).with_line_items().filter(date=date, is_summarized=True).order_by('project__project_name')
            if project_id:
                headers = headers.filter(project__project_code=project_id)
            headers = list(headers)
            if not headers:
                return {}

            company = headers[0].project.project_type.company
            table_data = [
                {
                    'sl': idx,
                    'project': item.project.project_name,
                    'particulars': item.particulars or '',
                    'total_requisition_amount': item.total_requisition_amount,
                    'alread_paid_amount': item.alread_paid_amount,
                    'total_requisition_due_amount': item.total_requisition_due_amount,
                    'remarks': item.remarks or '',
                }
                for idx, item in enumerate(headers, start=1)
            ]

            return {
                'company': company,
                'scope': headers[0].project.project_name if project_id else 'All Projects',
                'company_reference_id': company.reference_id,
                'title': company.company_name,
                'sub_title': 'Daily Site Requisition Summary',
                'date': datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y"),
                'table_data': table_data,
                'grand_total_requisition_amount': sum((h.total_requisition_amount for h in headers), Decimal('0.00')),
                'grand_total_paid_amount': sum((h.alread_paid_amount for h in headers), Decimal('0.00')),
                'grand_total_due_amount': sum((h.total_requisition_due_amount for h in headers), Decimal('0.00')),
            }

        except Exception:
            raise

    def _file_name(self, date, context):
        return export_file_name(context['company'], 'Top Sheet', date, context['scope'])

    def _pdf_exporter(self, date, project_id):
        context = self._build_context(date, project_id)
        if not context:
            raise ValueError("No summarized top sheet found for the given parameters.")
        return TopSheetPDFExportUtil(
            request=self.request,
            context=context,
            title=context.get('title', ''),
            company_reference_id=context.get('company_reference_id', ''),
        )

    def generate_pdf(self, date, project_id=None, download=False):
        try:
            exporter = self._pdf_exporter(date, project_id)
            return exporter.pdf_response(self._file_name(date, exporter.context), download=download)
        except Exception:
            raise

    def generate_image(self, date, project_id=None):
        try:
            exporter = self._pdf_exporter(date, project_id)
            return exporter.png_response(self._file_name(date, exporter.context))
        except Exception:
            raise

    def generate_excel(self, date, project_id=None):
        try:
            context = self._build_context(date, project_id)
            if not context:
                raise ValueError("No summarized top sheet found for the given parameters.")

            exporter = TopSheetExcelExportUtil(
                title=context.get('title', ''),
                sub_title=context.get('sub_title', ''),
                date=context.get('date', ''),
            )
            exporter.build(context)
            return exporter.generate_excel(self._file_name(date, context))
        except Exception:
            raise
