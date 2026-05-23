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

    def _build_context(self,date):
        try:
            line_items = DailyRequisitionSummaryLineItem.objects.select_related('requisition','requisition_line__requisition','requisition_line__project_work__project','added_by').filter(
                summary_header__date=date
            )

            # Group by header_type
            bucket = {}
            for item in line_items:
                if item.header_type not in bucket:
                    bucket[item.header_type] = []
                bucket[item.header_type].append(item)

            # Order groups: defined order first, then remaining
            ordered_types = [ht for ht in self.HEADER_TYPE_ORDER if ht in bucket]
            remaining = [ht for ht in bucket if ht not in self.HEADER_TYPE_ORDER]

            grouped = {}
            for ht in ordered_types + remaining:
                items = bucket[ht]
                grouped[ht] = {
                    "line_items": {
                        "project_name":item.requisition_line.project_work.project.project_name.capitalize(),
                        "requisition_no":item.requisition_line.requisition.requisition_no,
                        "description":item.requisition_line.requisition_remarks,
                        "amount":item.amount,
                    },
                    "total_amount": sum(i.amount for i in items),
                    "total_paid": sum(i.paid for i in items),
                    "total_due": sum(i.due for i in items),
                    "total_approved_amount": sum(i.approved_amount for i in items),
                }
            
        except Exception:
            raise

    def generate_pdf(self, requisition_id):
        try:
            pass
        except Exception:
            raise