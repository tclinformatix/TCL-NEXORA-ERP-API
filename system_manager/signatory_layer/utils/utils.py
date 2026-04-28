from authentication.user_handler import UserHandler
from django.contrib.contenttypes.models import ContentType
import logging

logger = logging.getLogger(__name__)


class ERPSignatoryUtils:
    def __init__(self,request):
        self.request=request
    
    def get_content_list(self):

        model_name = self.request.query_params.get('model_name')
        contents  = []
        all_content_types = ContentType.objects.all()
        if model_name:
            all_content_types = all_content_types.filter(model=model_name)
        for content in all_content_types:
            contents.append({'id':content.id,'model_name':content.model})
        return contents