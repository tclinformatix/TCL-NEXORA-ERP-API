from django.db import DatabaseError, IntegrityError,transaction
import logging

from django.forms import ValidationError

from accounting.models import FxRate
from audit.mixins import AuditLogMixin
from .utils import AccountingUtils
from ..serializers import FxRateSerializer

logger=logging.getLogger(__name__)
class FxRateUtils:
    def __init__(self,request):
        self.request=request
        
    queryset=FxRate.objects.all().select_related('company')
    audit_logger=AuditLogMixin()
    
    def create_fxrate(self):
        try:
            data=self.request.data
            serializer=FxRateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"FxRate created with ID {instance.id}")
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating currency: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating currency: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating currency: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating currency: {str(e)}", exc_info=True)
            raise
    
    