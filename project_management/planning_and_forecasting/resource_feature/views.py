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
from audit.utils import get_model_class_history,get_object_audit_history,build_identifier_fields

from .utils import ResourceUtils, TeamUtils
from ..availability_feature.utils import AvailabilityUtils
from ..models import Resource, Team,Skill, ResourceRate

import logging
logger = logging.getLogger(__name__)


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


# ===================== Resource =====================
class ResourceViewSet(viewsets.ViewSet):
    FEATURE = 'resource-planning'

    @property
    def utils(self):
        return ResourceUtils(self.request)

    @property
    def availability_utils(self):
        return AvailabilityUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='resource-skills/utils', permission_classes=[IsAuthenticated])
    def utility_skill_information(self, request):
        try:
            return Response(self.utils.resource_skill_utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching resource skill utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching resource skill utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='resource-rates/utils', permission_classes=[IsAuthenticated])
    def utility_rates_information(self, request):
        try:
            return Response(self.utils.resource_rates_utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching resource rates utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching resource rates utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='resource-availability/utils', permission_classes=[IsAuthenticated])
    def utility_availability_information(self, request):
        try:
            return Response(self.utils.resource_availability_utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching resource availability utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching resource availability utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-resources', permission_classes=[IsAuthenticated])
    def fetch_resources(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching resources. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching resources. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-resource', permission_classes=[IsAuthenticated])
    def get_resource(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching resource {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching resource. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-resource', permission_classes=[IsAuthenticated])
    def create_resource(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating resource. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating resource. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='register-from-source', permission_classes=[IsAuthenticated])
    def register_from_source(self, request):
        try:
            return Response(self.utils.register_from_source(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error registering resource from source. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error registering resource. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-resource', permission_classes=[IsAuthenticated])
    def update_resource(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating resource {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating resource. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-resource', permission_classes=[IsAuthenticated])
    def delete_resource(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete resource: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting resource {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting resource. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ---------------- skill matrix ----------------
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='skills', permission_classes=[IsAuthenticated])
    def get_skills(self, request, pk=None):
        try:
            return Response(self.utils.fetch_skills(pk), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching resource skills {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching resource skills. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='add-skill', permission_classes=[IsAuthenticated])
    def add_skill(self, request, pk=None):
        try:
            return Response(self.utils.add_skill(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding skill to resource {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error adding skill. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-skill/(?P<rs_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_skill(self, request, pk=None, rs_id=None):
        try:
            return Response(self.utils.update_skill(pk, rs_id, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating skill {rs_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error updating skill. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['DELETE'], url_path='remove-skill/(?P<rs_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def remove_skill(self, request, pk=None, rs_id=None):
        try:
            return Response({'message': self.utils.remove_skill(pk, rs_id)}, status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing skill {rs_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error removing skill. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='skill-matrix', permission_classes=[IsAuthenticated])
    def skill_matrix(self, request):
        try:
            return Response(self.utils.skill_matrix(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building skill matrix. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error building skill matrix. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-skill-history', permission_classes=[IsAuthenticated])
    def get_skill_history(self, request, pk=None):
        try:
            skill = Skill.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=skill,
                identifier_fields=build_identifier_fields(skill),
                label='Skill',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except Skill.DoesNotExist:
            return Response({'error': f'Skill not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Skill history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-skill-model-history', permission_classes=[IsAuthenticated])
    def get_skill_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Skill,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Skill model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ---------------- rates (view gated behind view-rates) ----------------
    @require_hrm_permission(FEATURE, 'view-rates')
    @action(detail=True, methods=['GET'], url_path='rates', permission_classes=[IsAuthenticated])
    def get_rates(self, request, pk=None):
        try:
            return Response(self.utils.fetch_rates(pk), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching resource rates {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching resource rates. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='add-rate', permission_classes=[IsAuthenticated])
    def add_rate(self, request, pk=None):
        try:
            return Response(self.utils.add_rate(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding rate to resource {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error adding rate. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-rate/(?P<rate_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_rate(self, request, pk=None, rate_id=None):
        try:
            return Response(self.utils.update_rate(pk, rate_id, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating rate {rate_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error updating rate. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-rate/(?P<rate_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_rate(self, request, pk=None, rate_id=None):
        try:
            return Response({'message': self.utils.delete_rate(pk, rate_id)}, status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting rate {rate_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting rate. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-rate-history', permission_classes=[IsAuthenticated])
    def get_rate_history(self, request, pk=None):
        try:
            rate = ResourceRate.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=rate,
                identifier_fields=build_identifier_fields(rate),
                label='Resource Rate',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except ResourceRate.DoesNotExist:
            return Response({'error': f'Resource Rate not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Resource Rate history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-rate-model-history', permission_classes=[IsAuthenticated])
    def get_rate_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ResourceRate,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Resource Rate model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ---------------- availability ----------------
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='availability', permission_classes=[IsAuthenticated])
    def availability(self, request, pk=None):
        try:
            return Response(self.availability_utils.availability(pk), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching availability {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching availability. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='refresh-availability', permission_classes=[IsAuthenticated])
    def refresh_availability(self, request, pk=None):
        try:
            return Response(self.availability_utils.refresh_availability(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error refreshing availability {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error refreshing availability. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='forecast-availability', permission_classes=[IsAuthenticated])
    def forecast_availability(self, request):
        try:
            return Response(self.availability_utils.forecast_availability(), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error forecasting availability. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error forecasting availability. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='shifts', permission_classes=[IsAuthenticated])
    def get_shifts(self, request, pk=None):
        try:
            return Response(self.availability_utils.fetch_shifts(pk), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching shifts {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching shifts. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='assign-shift', permission_classes=[IsAuthenticated])
    def assign_shift(self, request, pk=None):
        try:
            return Response(self.availability_utils.assign_shift(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error assigning shift {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error assigning shift. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ---------------- history ----------------
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-resource-history', permission_classes=[IsAuthenticated])
    def get_resource_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Resource.DoesNotExist:
            return Response({'error': f"Resource not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching resource history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching resource history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-resource-model-history', permission_classes=[IsAuthenticated])
    def get_resource_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Resource,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching resource model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Team =====================
class TeamViewSet(viewsets.ViewSet):
    FEATURE = 'resource-planning'

    @property
    def utils(self):
        return TeamUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-teams', permission_classes=[IsAuthenticated])
    def fetch_teams(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching teams. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching teams. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-team', permission_classes=[IsAuthenticated])
    def get_team(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Team.DoesNotExist:
            return Response({'error': f"Team not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching team {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching team. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-team', permission_classes=[IsAuthenticated])
    def create_team(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating team. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating team. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-team', permission_classes=[IsAuthenticated])
    def update_team(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Team.DoesNotExist:
            return Response({'error': f"Team not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating team {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating team. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-team', permission_classes=[IsAuthenticated])
    def delete_team(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Team.DoesNotExist:
            return Response({'error': f"Team not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete team: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting team {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting team. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='add-member', permission_classes=[IsAuthenticated])
    def add_member(self, request, pk=None):
        try:
            return Response(self.utils.add_member(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Team.DoesNotExist:
            return Response({'error': f"Team not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding member to team {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error adding member. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['DELETE'], url_path='remove-member/(?P<member_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def remove_member(self, request, pk=None, member_id=None):
        try:
            return Response({'message': self.utils.remove_member(pk, member_id)}, status=STATUS.HTTP_200_OK)
        except Team.DoesNotExist:
            return Response({'error': f"Team not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing member {member_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error removing member. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-team-history', permission_classes=[IsAuthenticated])
    def get_team_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Team.DoesNotExist:
            return Response({'error': f"Team not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching team history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching team history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-team-model-history', permission_classes=[IsAuthenticated])
    def get_team_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Team,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching team model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
