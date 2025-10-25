from rest_framework import viewsets,status
from rest_framework.decorators import action

from ..utils.fx_rate_funcs import FxRateUtils
from ..utils.utils import AccountingUtils

class FxRateViewset(viewsets.ViewSet):
    
    @property
    def fx_rate_funcs(self):
        return FxRateUtils(self.request)
    @property
    def accounting_utils(self):
        return AccountingUtils(self.request)
    
    @action(detail=False,methods=['POST'],url_path='create-fxrate')
    def create_fxrate(self,request):
        pass