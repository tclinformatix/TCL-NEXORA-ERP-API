from ....requisition_summary.models import DailyRequisitionSummaryLineItem,RequisitionSummaryHeader
from .pdf_export_utils import DailySiteRequisitionPDFExportUtil
from .excel_export_utils import DailySiteRequisitionExcelExportUtil
from decimal import Decimal
from datetime import datetime

class ExportDailySiteRequisitionSummaryUtils:


    def __init__(self,request):
        self.request = request

    HEADER_TYPE_ORDER = [
        RequisitionSummaryHeader.DISEL.label,
        RequisitionSummaryHeader.SUB_CONTRACTOR_FOODING.label,
        RequisitionSummaryHeader.BOQ_ITEM.label,
        RequisitionSummaryHeader.STAFF_MESS_FOODING.label,
        RequisitionSummaryHeader.OVERHEAD.label,
    ]

    def _build_context(self,date,project_id=None):
        try:
            line_items = DailyRequisitionSummaryLineItem.objects.select_related('requisition_line__requisition','requisition_line__project_work__project','added_by').filter(
                summary_header__date=date
            )
            if project_id:
                line_items = line_items.filter(summary_header__project__project_code=project_id)
            if not line_items:
                return {}
            company_name = line_items.first().requisition_line.project_work.project.project_type.company.company_name
            company_reference_id = line_items.first().requisition_line.project_work.project.project_type.company.reference_id

            # Group by header_type
            bucket = {}
            for item in line_items:
                if item.header_type not in bucket:
                    bucket[item.get_header_type_display()] = []
                bucket[item.get_header_type_display()].append(item)

            # Order groups: defined order first, then remaining
            ordered_types = [ht for ht in self.HEADER_TYPE_ORDER if ht in bucket]
            remaining = [ht for ht in bucket if ht not in self.HEADER_TYPE_ORDER]

            project_names_set = set()
            added_by_set = set()
            grouped = {}
            grand_total_amount = Decimal('0.00')
            grand_total_paid = Decimal('0.00')
            grand_total_due = Decimal('0.00')
            grand_total_approved_amount = Decimal('0.00')
            for ht in ordered_types + remaining:
                items = bucket[ht]
                total_amount = sum(i.amount for i in items)
                total_paid = sum(i.paid for i in items)
                total_due = sum(i.due for i in items)
                total_approved_amount = sum(i.approved_amount for i in items)
                grouped[ht] = {
                    "line_items": [
                        {
                            "project_name": i.requisition_line.project_work.project.project_name,
                            "requisition_no": i.requisition_line.requisition.requisition_no,
                            "description": i.requisition_line.requisition_remarks,
                            "amount": i.amount,
                            "paid": i.paid,
                            "due": i.due,
                            "approved_amount": i.approved_amount,
                            "remarks": i.remarks,
                        }
                        for i in items
                    ],
                    "total_amount": total_amount,
                    "total_paid": total_paid,
                    "total_due": total_due,
                    "total_approved_amount": total_approved_amount,
                }
                for i in items:
                    project_names_set.add(i.requisition_line.project_work.project.project_name)
                    if i.added_by:
                        added_by_set.add(i.added_by.employee_full_name)
                    
                grand_total_amount += total_amount
                grand_total_paid += total_paid
                grand_total_due += total_due
                grand_total_approved_amount += total_approved_amount

            grouped['grand_total_amount'] = grand_total_amount
            grouped['grand_total_paid'] = grand_total_paid
            grouped['grand_total_due'] = grand_total_due
            grouped['grand_total_approved_amount'] = grand_total_approved_amount

            project_names = ', '.join(project_names_set)
            added_by = ', '.join(added_by_set)

            return {
                'company_reference_id': company_reference_id,
                'title': company_name,
                'sub_title': 'Daily Site Requisition Summary',
                'project_names': project_names,
                'added_by': added_by,
                'date': datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y"),
                'grouped': grouped,
            }
            
        except Exception:
            raise

    def generate_pdf(self, date, project_id=None):
        try:
            context = self._build_context(date, project_id)
            project_names = context.get('project_names')
            if not context:
                raise ValueError("No data found for the given parameters.")

            exporter = DailySiteRequisitionPDFExportUtil(
                request=self.request,
                title=context.get('title', ''),
                company_reference_id=context.get('company_reference_id', ''),
                is_landscape=True,
            )
            file_name = f"Daily_Site_Requisition_Summary_{project_names}_{date}"
            return exporter.generate_summary_pdf(file_name, context)
        except Exception:
            raise

    def generate_excel(self, date, project_id=None):
        try:
            context = self._build_context(date, project_id)
            if not context:
                raise ValueError("No data found for the given parameters.")

            project_names = context.get('project_names', '')
            exporter = DailySiteRequisitionExcelExportUtil(
                title=context.get('title', ''),
                sub_title=context.get('sub_title', ''),
                date=context.get('date', ''),
                project_names=project_names,
                added_by=context.get('added_by', ''),
            )
            exporter.build(context.get('grouped', {}))
            file_name = f"Daily_Site_Requisition_Summary_{project_names}_{date}"
            return exporter.generate_excel(file_name)
        except Exception:
            raise