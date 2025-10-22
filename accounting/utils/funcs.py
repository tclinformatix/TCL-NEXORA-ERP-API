from authentication.user_handler import UserHandler
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError,transaction
import logging
from audit.mixins import AuditLogMixin

from ..models import Currency
from ..serializers import CurrencySerializer

logger = logging.getLogger(__name__)


class CurrencyUtils:
    def __init__(self, request):
        self.request = request

    queryset = Currency.objects.all().select_related('company')
    audit_logger = AuditLogMixin()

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

    def get_all_currencies(self):
        try:
            user_company = self.get_user_company()
            if user_company:
                queryset = self.queryset.filter(company=user_company)
            else:
                queryset = self.queryset

            serializer = CurrencySerializer(queryset, many=True)
            return serializer.data
        except DatabaseError as e:
            logger.error(f"Database error fetching currencies: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching currencies: {str(e)}", exc_info=True)
            raise

    def create_currency(self, request):
        try:
            serializer = CurrencySerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            instance=serializer.save()
            logger.info(f"Currency created with ID: {instance.id}")
            
            self.audit_logger.log_action(
                request=request,
                action='CREATE',
                instance=instance,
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
    
    def update_currency(self, request, pk):
        try:
            instance = self.queryset.get(pk=pk)
            old_data=CurrencySerializer(instance).data
            
            serializer = CurrencySerializer(instance, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()
            new_data=CurrencySerializer(updated_instance).data
            
            logger.info(f"Currency updated with ID: {updated_instance.id}")
            
            changes=self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            
            self.audit_logger.log_action(
                request=request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes,
            )
            return serializer.data
        except Currency.DoesNotExist:
            logger.warning(f"Currency with ID {pk} does not exist.")
            raise ValidationError(f"Currency with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating currency: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating currency: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating currency: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating currency: {str(e)}", exc_info=True)
            raise
    
    def delete_currency(self, request, pk):
        with transaction.atomic():
            try:
                instance = self.queryset.get(pk=pk)
                self.audit_logger.log_action(
                    request=request,
                    action='DELETE',
                    instance=instance,
                    changes=CurrencySerializer(instance).data,
                )
                instance.delete()
                logger.info(f"Currency deleted with ID: {pk}")
            except Currency.DoesNotExist:
                logger.warning(f"Currency with ID {pk} does not exist.")
                raise ValidationError(f"Currency with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting currency: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting currency: {str(e)}", exc_info=True)
                raise