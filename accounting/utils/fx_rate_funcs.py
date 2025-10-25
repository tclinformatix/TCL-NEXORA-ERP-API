from accounting.models import FxRate
from audit.mixins import AuditLogMixin

from ..serializers import FxRateSerializer
 
class FxRateUtils:
    def __init__(self,request):
        self.request=request
        
    queryset=FxRate.objects.all().select_related('company')
    audit_logger=AuditLogMixin()
    
    def create_fxrate(self):
        data=self.request.data
        serializer=FxRateSerializer(data)
        if(serializer.is_valid()):
            instance=serializer.save()
            return serializer.data
        
    
    