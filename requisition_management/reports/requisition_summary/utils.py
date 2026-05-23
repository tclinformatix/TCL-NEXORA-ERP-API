from ...requisition_summary.models import DailyRequisitionSummaryLineItem,RequisitionSummaryHeader
from decimal import Decimal

class ExportRequisitionSumamryUtils:


    def __init__(self,request):
        self.request = request

    HEADER_TYPE_ORDER = [
        RequisitionSummaryHeader.DISEL,
        RequisitionSummaryHeader.SUB_CONTRACTOR_FOODING,
        RequisitionSummaryHeader.BOQ_ITEM,
        RequisitionSummaryHeader.STAFF_MESS_FOODING,
        RequisitionSummaryHeader.OVERHEAD,
    ]

    def _build_context(self,date,project_id=None):
        try:
            line_items = DailyRequisitionSummaryLineItem.objects.select_related('requisition','requisition_line__requisition','requisition_line__project_work__project','added_by').filter(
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
                    bucket[item.header_type] = []
                bucket[item.header_type].append(item)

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
                    "line_items": {
                        "project_name":item.requisition_line.project_work.project.project_name,
                        "requisition_no":item.requisition_line.requisition.requisition_no,
                        "description":item.requisition_line.requisition_remarks,
                        "amount":item.amount,
                        "paid":item.paid,
                        "due":item.due,
                        "approved_amount":item.approved_amount,
                        "remarks":item.remarks
                    },
                    "total_amount": total_amount,
                    "total_paid": total_paid,
                    "total_due": total_due,
                    "total_approved_amount": total_approved_amount,
                }
                project_names_set.add(item.requisition_line.project_work.project.project_name)
                added_by_set.add(item.added_by.employee_full_name)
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
                'company_reference_id':company_reference_id,
                'title':company_name,
                'sub_title':'Daily Site Requisition Summary',
                'project_names':project_names,
                'added_by':added_by,
                'date':date
            }
            
        except Exception:
            raise

    def generate_pdf(self,date,project_id=None):
        try:
            pass
        except Exception:
            raise