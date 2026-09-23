from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history,get_object_audit_history,build_identifier_fields

from .utils import CalendarUtils
from ..models import Calendar,CalendarHoliday,CalendarShift,CalendarWorkday

import logging
logger = logging.getLogger(__name__)

FEATURE = 'planning-calendar'


def _flatten_django_validation_error(e):
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            parts.append(f"{field}: {'; '.join(str(m) for m in msgs)}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class CalendarViewSet(viewsets.ViewSet):
    """ViewSet for working-time Calendars (workdays, holidays, shifts)."""

    @property
    def utils(self):
        return CalendarUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching calendars. {message}", exc_info=True)
            return Response({'error': f"Unexpected error fetching calendars. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-calendars', permission_classes=[IsAuthenticated])
    def fetch_calendars(self, request):
        try:
            return Response(self.utils.fetch_calendars(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching calendars. {message}", exc_info=True)
            return Response({'error': f"Unexpected error fetching calendars. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-calendar', permission_classes=[IsAuthenticated])
    def get_calendar(self, request, pk=None):
        try:
            return Response(self.utils.get_calendar_detail(pk), status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error fetching calendar. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-calendar', permission_classes=[IsAuthenticated])
    def create_calendar(self, request):
        try:
            return Response(self.utils.create_calendar(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error creating calendar. {message}", exc_info=True)
            return Response({'error': f"Unexpected error creating calendar. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-calendar', permission_classes=[IsAuthenticated])
    def update_calendar(self, request, pk=None):
        try:
            return Response(self.utils.update_calendar(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Unexpected error updating calendar. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-calendar', permission_classes=[IsAuthenticated])
    def delete_calendar(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_calendar(pk)}, status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete calendar: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error deleting calendar. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='set-workdays', permission_classes=[IsAuthenticated])
    def set_workdays(self, request, pk=None):
        try:
            payload = request.data.get('workdays', request.data)
            return Response(self.utils.set_workdays(pk, payload), status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error setting workdays for calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error setting workdays. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='create-holiday', permission_classes=[IsAuthenticated])
    def create_holiday(self, request, pk=None):
        try:
            return Response(self.utils.create_holiday(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error adding holiday to calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error adding holiday. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['DELETE'], url_path='delete-holiday/(?P<holiday_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_holiday(self, request, pk=None, holiday_id=None):
        try:
            return Response({'message': self.utils.delete_holiday(pk, holiday_id)}, status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting holiday {holiday_id}. {message}", exc_info=True)
            return Response({'error': f"Error deleting holiday. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-calendar-holiday-history', permission_classes=[IsAuthenticated])
    def get_holiday_history(self, request, pk=None):
        try:
            holiday = CalendarHoliday.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=holiday,
                identifier_fields=build_identifier_fields(holiday),
                label='Calendar Holiday',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except CalendarHoliday.DoesNotExist:
            return Response({'error': f'Calendar Holiday not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Calendar Holiday history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-calendar-holiday-model-history', permission_classes=[IsAuthenticated])
    def get_holiday_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=CalendarHoliday,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Calendar Holiday model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='create-shift', permission_classes=[IsAuthenticated])
    def create_shift(self, request, pk=None):
        try:
            return Response(self.utils.create_shift(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error adding shift to calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error adding shift. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['DELETE'], url_path='delete-shift/(?P<shift_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_shift(self, request, pk=None, shift_id=None):
        try:
            return Response({'message': self.utils.delete_shift(pk, shift_id)}, status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting shift {shift_id}. {message}", exc_info=True)
            return Response({'error': f"Error deleting shift. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-calendar-shift-history', permission_classes=[IsAuthenticated])
    def get_shift_history(self, request, pk=None):
        try:
            shift = CalendarShift.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=shift,
                identifier_fields=build_identifier_fields(shift),
                label='Calendar Shift',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except CalendarShift.DoesNotExist:
            return Response({'error': f'Calendar Shift not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Calendar Shift history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-calendar-shift-model-history', permission_classes=[IsAuthenticated])
    def get_shift_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=CalendarShift,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Calendar Shift model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='import-holidays', permission_classes=[IsAuthenticated])
    def import_holidays(self, request, pk=None):
        try:
            return Response(self.utils.import_holidays(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error importing holidays for calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error importing holidays. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='working-days', permission_classes=[IsAuthenticated])
    def working_days(self, request, pk=None):
        try:
            return Response(self.utils.get_working_days(pk), status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error resolving working days for calendar {pk}. {message}", exc_info=True)
            return Response({'error': f"Error resolving working days. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-calendar-history', permission_classes=[IsAuthenticated])
    def get_calendar_history(self, request, pk=None):
        try:
            return Response(self.utils.get_calendar_history(pk), status=STATUS.HTTP_200_OK)
        except Calendar.DoesNotExist:
            return Response({'error': f"Calendar not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching calendar history {pk}. {message}", exc_info=True)
            return Response({'error': f"Error fetching calendar history. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-calendar-model-history', permission_classes=[IsAuthenticated])
    def get_calendar_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Calendar,request=request), status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"DB error in calendar model history: {message}", exc_info=True)
            return Response({'error': f"Database error fetching calendar model history. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error in calendar model history: {message}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
