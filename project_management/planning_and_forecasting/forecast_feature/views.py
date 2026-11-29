from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import build_identifier_fields, get_model_class_history, get_object_audit_history

from django.db.models import ProtectedError

from .utils import ScheduleForecastUtils
from ..models import ProjectSchedule, ScheduleAnalysis, DelayEvent, SimulationRun

import logging
logger = logging.getLogger(__name__)

FEATURE = 'schedule-forecast'


def _vmsg(e):
    """
    Human-readable text for a validation error.

    Django's ValidationError carries `message_dict`/`messages`; DRF's carries
    `.detail` and neither of those, so this used to fall through to `str(e)` and
    put a raw repr in front of the user -- a create with a missing field showed
    "{'manager': [ErrorDetail(string='This field may not be null.', code='null')]}".
    `flatten_error` already understands both shapes.
    """
    return flatten_error(e)


class ScheduleForecastViewSet(viewsets.ViewSet):
    """CPM/PERT schedule-forecast analysis for a ProjectSchedule (slug `schedule-forecast`)."""

    @property
    def utils(self):
        return ScheduleForecastUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching utility information. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching utility information. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'recalculate')
    @action(detail=True, methods=['POST'], url_path='recalculate', permission_classes=[IsAuthenticated])
    def recalculate(self, request, pk=None):
        try:
            return Response(self.utils.recalculate(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error running analysis for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error running schedule analysis. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='critical-path', permission_classes=[IsAuthenticated])
    def critical_path(self, request, pk=None):
        try:
            return Response(self.utils.get_critical_path(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ScheduleAnalysis.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching critical path for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching critical path. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='analysis', permission_classes=[IsAuthenticated])
    def analysis(self, request, pk=None):
        try:
            as_of = request.query_params.get('as_of')
            return Response(self.utils.get_analysis(pk, as_of), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ScheduleAnalysis.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching analysis for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching analysis. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='float-analysis', permission_classes=[IsAuthenticated])
    def float_analysis(self, request, pk=None):
        try:
            return Response(self.utils.get_float_analysis(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ScheduleAnalysis.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching float analysis for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching float analysis. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='evm', permission_classes=[IsAuthenticated])
    def evm(self, request, pk=None):
        try:
            as_of = request.query_params.get('as_of')
            persist = str(request.query_params.get('persist', 'true')).lower() != 'false'
            return Response(self.utils.compute_evm(pk, as_of, persist=persist), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing EVM for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing EVM. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='snapshots', permission_classes=[IsAuthenticated])
    def snapshots(self, request, pk=None):
        try:
            return Response(self.utils.get_snapshots(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching snapshots for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching snapshots. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='completion-prediction', permission_classes=[IsAuthenticated])
    def completion_prediction(self, request, pk=None):
        try:
            method = request.query_params.get('method', 'composite')
            return Response(self.utils.get_completion_prediction(pk, method), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error predicting completion for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error predicting completion. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='burn', permission_classes=[IsAuthenticated])
    def burn(self, request, pk=None):
        try:
            series_type = request.query_params.get('type', 'burn_down')
            period = request.query_params.get('period', 'week')
            return Response(self.utils.generate_burn(pk, series_type, period), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error generating burn series for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error generating burn series. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='milestone-predictions', permission_classes=[IsAuthenticated])
    def milestone_predictions(self, request, pk=None):
        try:
            return Response(self.utils.predict_milestones(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ScheduleAnalysis.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error predicting milestones for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error predicting milestones. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'reschedule')
    @action(detail=True, methods=['POST'], url_path='auto-reschedule', permission_classes=[IsAuthenticated])
    def auto_reschedule(self, request, pk=None):
        try:
            return Response(self.utils.auto_reschedule(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error auto-rescheduling {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error auto-rescheduling. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'simulate')
    @action(detail=True, methods=['POST'], url_path='simulate', permission_classes=[IsAuthenticated])
    def simulate(self, request, pk=None):
        try:
            return Response(self.utils.queue_simulation(pk, request.data.copy()), status=STATUS.HTTP_202_ACCEPTED)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error queuing simulation for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error queuing simulation. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='simulations', permission_classes=[IsAuthenticated])
    def simulations(self, request, pk=None):
        try:
            return Response(self.utils.fetch_simulations(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching simulations for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching simulations. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-analysis-history', permission_classes=[IsAuthenticated])
    def get_analysis_history(self, request, pk=None):
        try:
            return Response(self.utils.get_schedule_history(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching analysis history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching analysis history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-analysis-model-history', permission_classes=[IsAuthenticated])
    def get_analysis_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ScheduleAnalysis,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching analysis model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class DelayEventViewSet(viewsets.ViewSet):
    """CRUD for schedule delay events (slug `schedule-forecast`)."""

    @property
    def utils(self):
        return ScheduleForecastUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def delay_utils(self, request):
        try:
            return Response(self.utils.delay_utils(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching delay utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching delay utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-delay-events', permission_classes=[IsAuthenticated])
    def fetch_delay_events(self, request):
        try:
            schedule_id = request.query_params.get('schedule')
            if not schedule_id:
                return Response({'error': "schedule is required"}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response(self.utils.fetch_delay_events(schedule_id), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': "Schedule not found"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching delay events. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching delay events. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-delay-event', permission_classes=[IsAuthenticated])
    def create_delay_event(self, request):
        try:
            return Response(self.utils.create_delay_event(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': "Schedule not found"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating delay event. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error creating delay event. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-delay-event', permission_classes=[IsAuthenticated])
    def update_delay_event(self, request, pk=None):
        try:
            return Response(self.utils.update_delay_event(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except DelayEvent.DoesNotExist:
            return Response({'error': f"Delay event not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating delay event {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error updating delay event. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-delay-event', permission_classes=[IsAuthenticated])
    def delete_delay_event(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_delay_event(pk)}, status=STATUS.HTTP_200_OK)
        except DelayEvent.DoesNotExist:
            return Response({'error': f"Delay event not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete: referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting delay event {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting delay event. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-delay-event-history', permission_classes=[IsAuthenticated])
    def get_delay_event_history(self, request, pk=None):
        try:
            delay_event = DelayEvent.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=delay_event,
                identifier_fields=build_identifier_fields(delay_event),
                label='Delay Event',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except DelayEvent.DoesNotExist:
            return Response({'error': f'Delay Event not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Delay Event history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-delay-event-model-history', permission_classes=[IsAuthenticated])
    def get_delay_event_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=DelayEvent,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching delay-event model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class SimulationRunViewSet(viewsets.ViewSet):
    """Poll Monte-Carlo simulation results (slug `schedule-forecast`)."""

    @property
    def utils(self):
        return ScheduleForecastUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-simulation', permission_classes=[IsAuthenticated])
    def get_simulation(self, request, pk=None):
        try:
            return Response(self.utils.get_simulation(pk), status=STATUS.HTTP_200_OK)
        except SimulationRun.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching simulation {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching simulation. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
