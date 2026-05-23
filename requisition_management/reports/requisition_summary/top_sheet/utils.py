from ....requisition_summary.models import DailyRequisitionSummaryHeader
from .pdf_export_utils import TopSheetPDFExportUtil
from .excel_export_utils import TopSheetExcelExportUtil
from decimal import Decimal
from datetime import datetime
from django.db.models import Sum


class ExportDailySiteRequisitionSummaryTopSheetUtils:

    def __init__(self, request):
        self.request = request

    def _build_context(self, date, project_id=None):
        try:
            headers = DailyRequisitionSummaryHeader.objects.select_related(
                'project', 'project__project_type__company'
            ).filter(date=date)
            if project_id:
                headers = headers.filter(project__project_code=project_id)
            if not headers.exists():
                return {}

            company = headers.first().project.project_type.company
            company_reference_id = company.reference_id
            company_name = company.company_name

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

            grand_totals = headers.aggregate(
                grand_total_requisition_amount=Sum('total_requisition_amount'),
                grand_total_paid_amount=Sum('alread_paid_amount'),
                grand_total_due_amount=Sum('total_requisition_due_amount'),
            )

            return {
                'company_reference_id': company_reference_id,
                'title': company_name,
                'sub_title': 'Daily Site Requisition Summary',
                'date': datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y"),
                'table_data': table_data,
                'grand_total_requisition_amount': grand_totals.get('grand_total_requisition_amount') or Decimal('0.00'),
                'grand_total_paid_amount': grand_totals.get('grand_total_paid_amount') or Decimal('0.00'),
                'grand_total_due_amount': grand_totals.get('grand_total_due_amount') or Decimal('0.00'),
            }

        except Exception:
            raise

    def generate_pdf(self, date, project_id=None):
        try:
            context = self._build_context(date, project_id)
            if not context:
                raise ValueError("No data found for the given parameters.")

            exporter = TopSheetPDFExportUtil(
                request=self.request,
                title=context.get('title', ''),
                company_reference_id=context.get('company_reference_id', ''),
                is_landscape=True,
            )
            file_name = f"Daily_Site_Requisition_Top_Sheet_{date}"
            return exporter.generate_pdf(file_name, context)
        except Exception:
            raise

    def generate_excel(self, date, project_id=None):
        try:
            context = self._build_context(date, project_id)
            if not context:
                raise ValueError("No data found for the given parameters.")

            exporter = TopSheetExcelExportUtil(
                title=context.get('title', ''),
                sub_title=context.get('sub_title', ''),
                date=context.get('date', ''),
            )
            exporter.build(context)
            file_name = f"Daily_Site_Requisition_Top_Sheet_{date}"
            return exporter.generate_excel(file_name)
        except Exception:
            raise
