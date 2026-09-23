from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import RecommendationUtils
from ..models import ResourceRecommendation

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


class RecommendationViewSet(viewsets.ViewSet):
    FEATURE = 'resource-planning'

    @property
    def utils(self):
        return RecommendationUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-recommendations', permission_classes=[IsAuthenticated])
    def fetch_recommendations(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching recommendations. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'optimise')
    @action(detail=False, methods=['POST'], url_path='generate', permission_classes=[IsAuthenticated])
    def generate(self, request):
        try:
            return Response(self.utils.generate(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error generating recommendations. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error generating recommendations. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='accept', permission_classes=[IsAuthenticated])
    def accept(self, request, pk=None):
        try:
            return Response(self.utils.accept(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ResourceRecommendation.DoesNotExist:
            return Response({'error': f"Recommendation not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error accepting recommendation {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error accepting recommendation. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='dismiss', permission_classes=[IsAuthenticated])
    def dismiss(self, request, pk=None):
        try:
            return Response(self.utils.dismiss(pk), status=STATUS.HTTP_200_OK)
        except ResourceRecommendation.DoesNotExist:
            return Response({'error': f"Recommendation not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error dismissing recommendation {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error dismissing recommendation. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-recommendation-history', permission_classes=[IsAuthenticated])
    def get_recommendation_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ResourceRecommendation.DoesNotExist:
            return Response({'error': f"Recommendation not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching recommendation history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching recommendation history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-recommendation-model-history', permission_classes=[IsAuthenticated])
    def get_recommendation_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ResourceRecommendation,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching recommendation model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
