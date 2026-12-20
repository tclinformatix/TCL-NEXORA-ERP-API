import os,requests
from io import BytesIO
from reportlab.platypus import Image
from sync_consumer.utils import HRMServiceClient
from django.core.exceptions import ValidationError
from django.conf import settings
from snapshot.models import CompanyModelSnapShot

class AccountingReportUtils:

    def __init__(self,request):
        self.request = request
        self.hrm_service_client = HRMServiceClient()

    def _get_nexora_logo(self,width=50,height=50):
        nexora_logo_path = os.path.join(settings.STATIC_ROOT or settings.STATICFILES_DIRS[0], 'nexora_logo', 'nexora.png')
        if os.path.exists(nexora_logo_path):
            nexora_logo = Image(nexora_logo_path, width=50, height=50)  
            nexora_logo.hAlign = 'RIGHT'
            return nexora_logo
        else:
            return ''
        
    def _get_company_logo(self, width=50, height=50):
        company_reference_id = self.request.query_params.get('company_reference_id')
        if not company_reference_id:
            raise ValidationError("Company Reference Id is required")
        
        # HRM knows a company by its short reference; callers may send its id here instead.
        try:
            company = CompanyModelSnapShot.objects.filter(pk=company_reference_id).first()
        except ValidationError:  # not a UUID, so already the reference
            company = None
        if company is not None:
            company_reference_id = company.reference_id

        api_endpoint = f'sync_provider/companies/image/?company_reference_id={company_reference_id}'
        response = self.hrm_service_client.get(api_endpoint)
        
        if not response:
            return ''
        
        try:
            data = response.json()
            if not data.get('success') or not data.get('data'):
                return ''
            
            company_data = data['data'][0] if data['data'] else None
            if not company_data:
                return ''
            
            logo_url = company_data.get('logo_url') or company_data.get('big_logo_url') or company_data.get('small_logo_url')
            if not logo_url:
                return ''
            
            image_response = requests.get(logo_url, timeout=10)
            image_response.raise_for_status()
            image_buffer = BytesIO(image_response.content)
            
            logo = Image(image_buffer, width=width, height=height)
            logo.hAlign = 'LEFT'
            return logo
        
        except Exception as e:
            return ''
