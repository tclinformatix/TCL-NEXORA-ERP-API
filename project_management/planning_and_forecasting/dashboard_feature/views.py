"""
Phase 8 · Part 1 — Dashboard thin ViewSets (foundation).

Each action parses the request, delegates to a ``*Utils`` method, and translates
exceptions to HTTP (mirrors ``quality_feature/views.py``). Feature slug
``pf-dashboard`` (view + domain ``export``, ``refresh``, ``manage-definitions``).
"""

from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from django.http import HttpResponse

from .utils import KPIThresholdConfigUtils, DashboardUtils, DashboardDefinitionUtils
from ..models import KPIThresholdConfig, DashboardDefinition, DashboardWidget

import logging
logger = logging.getLogger(__name__)

FEATURE = 'pf-dashboard'


class DashboardViewSet(viewsets.ViewSet):
    """Read cockpit endpoints (cache-first, freshness-tagged). Refresh/export/cockpits
    arrive in later parts."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return DashboardUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='project-health', permission_classes=[IsAuthenticated])
    def project_health(self, request, pk=None):
        """Project cockpit by project_code. ``?refresh=true`` (perm refresh) recomputes."""
        try:
            force = request.query_params.get('refresh') in ('true', '1', 'yes')
            return Response(self.utils.project_health(pk, force_refresh=force), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building project health {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='program-health', permission_classes=[IsAuthenticated])
    def program_health(self, request, pk=None):
        """Program rollup cockpit by program id. ``?refresh=true`` recomputes."""
        try:
            force = request.query_params.get('refresh') in ('true', '1', 'yes')
            return Response(self.utils.program_health(pk, force_refresh=force), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building program health {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='portfolio-health', permission_classes=[IsAuthenticated])
    def portfolio_health(self, request):
        """Portfolio cockpit: ``?company_id=&portfolio=&refresh=`` (lists all when no portfolio)."""
        try:
            return Response(self.utils.portfolio_health(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building portfolio health. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='financial', permission_classes=[IsAuthenticated])
    def financial(self, request):
        """Budget/cashflow/EVM cockpit: ``?scope_level=&scope_ref=``."""
        return self._cockpit_response(lambda: self.utils.cockpit_financial(), "financial cockpit")

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='risk-quality', permission_classes=[IsAuthenticated])
    def risk_quality(self, request):
        """Risk exposure + quality KPIs cockpit."""
        return self._cockpit_response(lambda: self.utils.cockpit_risk_quality(), "risk/quality cockpit")

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='resource-load', permission_classes=[IsAuthenticated])
    def resource_load(self, request):
        """Team/department load cockpit."""
        return self._cockpit_response(lambda: self.utils.cockpit_resource_load(), "resource-load cockpit")

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='forecast', permission_classes=[IsAuthenticated])
    def forecast(self, request):
        """Completion & cost forecast cockpit."""
        return self._cockpit_response(lambda: self.utils.cockpit_forecast(), "forecast cockpit")

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='widget', permission_classes=[IsAuthenticated])
    def widget(self, request, pk=None):
        """Single-widget drill-down by widget_code: ``?scope_level=&scope_ref=``."""
        return self._cockpit_response(lambda: self.utils.widget(pk), f"widget {pk}")

    def _cockpit_response(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building {label}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='kpis', permission_classes=[IsAuthenticated])
    def kpis(self, request):
        """KPI bundle for a scope: ``?scope_level=&scope_ref=&refresh=``."""
        try:
            return Response(self.utils.kpis(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching KPIs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'refresh')
    @action(detail=False, methods=['POST'], url_path='refresh', permission_classes=[IsAuthenticated])
    def refresh(self, request):
        """Force-recompute a scope's snapshot: ``?scope_level=&scope_ref=``."""
        try:
            return Response(self.utils.refresh_scope(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error refreshing dashboard. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='export', permission_classes=[IsAuthenticated])
    def export(self, request):
        """Export the current cockpit as json/csv (pdf/xlsx deferred to Phase 9)."""
        try:
            result = self.utils.export()
            if result['format'] == 'csv':
                resp = HttpResponse(result['content'], content_type='text/csv')
                resp['Content-Disposition'] = f"attachment; filename=\"{result['filename']}\""
                return resp
            return Response(result['content'], status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error exporting dashboard. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class DashboardDefinitionViewSet(viewsets.ViewSet):
    """Configurable dashboard layouts + their widgets (manage-definitions)."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return DashboardDefinitionUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-dashboards', permission_classes=[IsAuthenticated])
    def fetch_dashboards(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching dashboards. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-dashboard', permission_classes=[IsAuthenticated])
    def get_dashboard(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except DashboardDefinition.DoesNotExist:
            return Response({'error': f"Dashboard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching dashboard {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching dashboard. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=False, methods=['POST'], url_path='create-dashboard', permission_classes=[IsAuthenticated])
    def create_dashboard(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating dashboard. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-dashboard', permission_classes=[IsAuthenticated])
    def update_dashboard(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except DashboardDefinition.DoesNotExist:
            return Response({'error': f"Dashboard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating dashboard {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['DELETE'], url_path='delete-dashboard', permission_classes=[IsAuthenticated])
    def delete_dashboard(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except DashboardDefinition.DoesNotExist:
            return Response({'error': f"Dashboard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete dashboard: referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting dashboard {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting dashboard. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-widgets', permission_classes=[IsAuthenticated])
    def fetch_widgets(self, request, pk=None):
        try:
            return Response(self.utils.fetch_widgets(pk), status=STATUS.HTTP_200_OK)
        except DashboardDefinition.DoesNotExist:
            return Response({'error': f"Dashboard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching widgets {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['POST'], url_path='add-widget', permission_classes=[IsAuthenticated])
    def add_widget(self, request, pk=None):
        try:
            return Response(self.utils.add_widget(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except DashboardDefinition.DoesNotExist:
            return Response({'error': f"Dashboard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding widget to {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-widget/(?P<widget_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_widget(self, request, pk=None, widget_id=None):
        try:
            return Response(self.utils.update_widget(pk, widget_id, request.data.copy()), status=STATUS.HTTP_200_OK)
        except (DashboardDefinition.DoesNotExist, DashboardWidget.DoesNotExist) as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating widget {widget_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['DELETE'], url_path='delete-widget/(?P<widget_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_widget(self, request, pk=None, widget_id=None):
        try:
            return Response(self.utils.delete_widget(pk, widget_id), status=STATUS.HTTP_200_OK)
        except (DashboardDefinition.DoesNotExist, DashboardWidget.DoesNotExist) as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting widget {widget_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-dashboard-history', permission_classes=[IsAuthenticated])
    def get_dashboard_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except DashboardDefinition.DoesNotExist:
            return Response({'error': f"Dashboard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching dashboard history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-dashboard-model-history', permission_classes=[IsAuthenticated])
    def get_dashboard_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=DashboardDefinition,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching dashboard model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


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


class KPIThresholdConfigViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return KPIThresholdConfigUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-thresholds', permission_classes=[IsAuthenticated])
    def fetch_thresholds(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching KPI thresholds. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-threshold', permission_classes=[IsAuthenticated])
    def get_threshold(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except KPIThresholdConfig.DoesNotExist:
            return Response({'error': f"Threshold not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching threshold {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching threshold. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=False, methods=['POST'], url_path='create-threshold', permission_classes=[IsAuthenticated])
    def create_threshold(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating threshold. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-threshold', permission_classes=[IsAuthenticated])
    def update_threshold(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except KPIThresholdConfig.DoesNotExist:
            return Response({'error': f"Threshold not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating threshold {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['DELETE'], url_path='delete-threshold', permission_classes=[IsAuthenticated])
    def delete_threshold(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except KPIThresholdConfig.DoesNotExist:
            return Response({'error': f"Threshold not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete threshold: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting threshold {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting threshold. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-threshold-history', permission_classes=[IsAuthenticated])
    def get_threshold_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except KPIThresholdConfig.DoesNotExist:
            return Response({'error': f"Threshold not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching threshold history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching threshold history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-threshold-model-history', permission_classes=[IsAuthenticated])
    def get_threshold_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=KPIThresholdConfig,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching threshold model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
