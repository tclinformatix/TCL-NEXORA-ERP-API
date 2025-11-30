from django.db import DatabaseError, IntegrityError,transaction
import logging

from django.forms import ValidationError

from accounting.models import FxRate
from audit.mixins import AuditLogMixin
from ...utility_funcs.utils import AccountingUtils
from ...serializers import FxRateSerializer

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
            logger.warning(f"Validation error creating FxRate: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating FxRate: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating FxRate: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating FxRate: {str(e)}", exc_info=True)
            raise
    
    def update_fx_rate(self,pk):
        try:
            instance=self.queryset.get(pk=pk)
            old_data=FxRateSerializer(instance).data
            
            serializer=FxRateSerializer(instance,data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance=serializer.save()
            new_data=FxRateSerializer(updated_instance).data
            
            logger.info(f"FxRate updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data,new_data=new_data)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes
            )
            return serializer.data
        except FxRate.DoesNotExist:
            logger.warning(f"FxRate with ID {pk} does not exist.")
            raise ValidationError(f"FxRate with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating FxRate: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating FxRate: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating FxRate: {str(e)}", exc_info=True)
            raise    
        except Exception as e:
            logger.error(f"Unexpected error updating FxRate: {str(e)}", exc_info=True)
            raise
    
    def delete_fxRate(self, request, pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=request,
                    action='DELETE',
                    instance=instance,
                    changes=FxRateSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"FxRate deleted with ID: {pk}")
            except FxRate.DoesNotExist:
                logger.warning(f"FxRate with ID {pk} does not exist.")
                raise ValidationError(f"FxRate with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting FxRate: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting FxRate: {str(e)}", exc_info=True)
                raise
    
    def get_fxRates(self):
        try:
            accounting_utils=AccountingUtils(self.request)
            user_companies = accounting_utils.get_user_company()[1]
            if user_companies:
                queryset = self.queryset.filter(company__in=user_companies)
            
            company_id = self.request.query_params.get('company_id',None)
            if company_id:
                queryset = self.queryset.filter(company__reference_id=company_id)

            serializer = FxRateSerializer(queryset, many=True)
            return serializer.data
        except DatabaseError as e:
            logger.error(f"Database error fetching FxRates: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching FxRates: {str(e)}", exc_info=True)
            raise
    
    def get_particular_fxRates(self,obj):
        try:
            instance_data=FxRateSerializer(obj).data
            return instance_data
        except Exception as e:
            logger.error(f"Error fetching FxRate {obj}",exc_info=True)
            
    