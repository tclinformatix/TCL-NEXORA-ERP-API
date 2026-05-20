from ...models import (Requisition,RequisitionLineItem)

class ExportRequisitionUtils:


    def __init__(self,request):
        self.request = request
        self.title = 'Materials/Fund Requisition'

    def _build_context(self,requisition_id):
        try:
            
            information = {}
            requisition = Requisition.objects.select_related('project').get(id=requisition_id)
            requisition_line_items = RequisitionLineItem.objects.filter(requisition=requisition).order_by('-created_at')

            header_details = {
                'title':""
            }



        except Exception:
            raise
        