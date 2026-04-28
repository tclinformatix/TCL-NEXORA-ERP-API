from authentication.user_handler import UserHandler
from django.contrib.contenttypes.models import ContentType
import logging

logger = logging.getLogger(__name__)


class ERPSignatoryUtils:
    def __init__(self,request):
        self.request=request
    
    def get_content_list(self):
        contents  = []
        all_content_types = ContentType.objects.all()
        for content in all_content_types:
            contents.append({'id':content.id,'model_name':content.model})
        return contents