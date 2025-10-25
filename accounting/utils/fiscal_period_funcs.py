from authentication.user_handler import UserHandler
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError,transaction
import logging
from ..models import FiscalPeriod,FiscalYear
from ..serializers import FiscalPeriodSerializer,FiscalYearSerializer
from audit.models import CRUDLog
from audit.mixins import AuditLogMixin
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotSerializer
from audit.utils import _format_field_name,_format_change_display


logger = logging.getLogger(__name__)

class FiscalPeriodUtils:
    
    def __init__(self, request):
        self.request = request

    queryset = FiscalPeriod.objects.all()
    audit_logger = AuditLogMixin()

    def utility_informations(self):
        informations={}
        try:
            fiscal_years = FiscalYear.objects.all().select_related('company')
            informations['fiscal_years']= FiscalYearSerializer(fiscal_years).data
            return informations
        except FiscalYear.DoesNotExist:
            logger.error(f"Error getting fiscal years",exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error getting fiscal years: {str(e)}",exc_info=True)

    def get_user_company(self):
        try:
            user = self.request.user

            if getattr(user, 'is_superuser', False):
                return None  # Superusers have access to all companies

            if UserHandler.is_HRM_USER(user):
                return UserHandler.get_HRM_user_company(user)

            return None  # For other user types, no specific company
        except Exception as e:
            logger.error(f"Error getting user company: {str(e)}", exc_info=True)
            raise

    def get_all_fiscal_periods(self):
        try:
            user_company = self.get_user_company()
            if user_company:
                queryset = self.queryset.filter(fiscal_year__company=user_company)
            else:
                queryset = self.queryset

            serializer = FiscalPeriodSerializer(queryset, many=True)
            return serializer.data
        except DatabaseError as e:
            logger.error(f"Database error fetching fiscal periods: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching fiscal periods: {str(e)}", exc_info=True)
            raise

    def create_fiscal_period(self):
        try:
            serializer = FiscalPeriodSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"Fiscal Period created with ID: {instance.id}")
            
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance,
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating fiscal period: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating fiscal period: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating fiscal period: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating fiscal period: {str(e)}", exc_info=True)
            raise

    def update_fiscal_period(self, pk):
        try:
            instance = self.queryset.get(pk=pk)
            old_data=FiscalPeriodSerializer(instance).data
            
            serializer = FiscalPeriodSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()
            new_data=FiscalPeriodSerializer(updated_instance).data
            
            logger.info(f"Fiscal Period updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes,
            )
            return serializer.data
        except FiscalPeriod.DoesNotExist:
            logger.warning(f"Fiscal Period with ID {pk} does not exist.")
            raise ValidationError(f"Fiscal Period with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating fiscal period: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating fiscal period: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating fiscal period: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating fiscal period: {str(e)}", exc_info=True)
            raise

    def delete_fiscal_period(self,pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',
                    instance=instance,
                    changes=FiscalPeriodSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"Fiscal Period deleted with ID: {pk}")
            except FiscalPeriod.DoesNotExist:
                logger.warning(f"Fiscal Period with ID {pk} does not exist.")
                raise ValidationError(f"Fiscal Period with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting fiscal period: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting fiscal period: {str(e)}", exc_info=True)
                raise