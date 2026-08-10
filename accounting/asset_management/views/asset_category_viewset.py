import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from authentication.permissions import IsAuthenticated
from accounting.asset_management.utils.asset_utils import AssetCategoryGLConfigUtils
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


def _flatten(e):
    if hasattr(e, 'message_dict'):
        return ' | '.join(
            f"{f}: {'; '.join(str(m) for m in msgs)}"
            for f, msgs in e.message_dict.items()
        )
    if hasattr(e, 'messages'):
        return ' '.join(str(m) for m in e.messages)
    return str(e)


class AssetCategoryGLConfigViewSet(viewsets.ViewSet):
    """
    GL account mapping for asset categories.
    Asset categories are managed in the asset_management app;
    this viewset only manages the accounting GL configuration on top of them.
    """

    @property
    def _utils(self):
        return AssetCategoryGLConfigUtils(self.request)

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-configs', permission_classes=[IsAuthenticated])
    def fetch_configs(self, request):
        try:
            filters = {
                k: v for k, v in {
                    'search': request.query_params.get('search'),
                }.items() if v is not None
            }
            data = self._utils.fetch_configs(filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Error fetching GL configs", exc_info=True)
            return Response({'error': 'Error fetching GL configs'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Detail ────────────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-config', permission_classes=[IsAuthenticated])
    def get_config(self, request, pk=None):
        try:
            data = self._utils.get_config(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching GL config {pk}", exc_info=True)
            return Response({'error': 'Error fetching GL config'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Get config by category ────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-config-for-category', permission_classes=[IsAuthenticated])
    def get_config_for_category(self, request, pk=None):
        """pk is the asset_management.AssetCategory id."""
        try:
            data = self._utils.get_config_for_category(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching GL config for category {pk}", exc_info=True)
            return Response({'error': 'Error fetching GL config'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create ────────────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='create-config', permission_classes=[IsAuthenticated])
    def create_config(self, request):
        try:
            data = self._utils.create_config(request.data.copy())
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error creating GL config", exc_info=True)
            return Response({'error': 'Error creating GL config'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Update ────────────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-config', permission_classes=[IsAuthenticated])
    def update_config(self, request, pk=None):
        try:
            data = self._utils.update_config(pk, request.data.copy())
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error updating GL config {pk}", exc_info=True)
            return Response({'error': 'Error updating GL config'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Enum choices ──────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='depreciation-methods', permission_classes=[IsAuthenticated])
    def depreciation_methods(self, request):
        from accounting.asset_management.models import DepreciationMethod, DepreciationConvention
        return Response({
            'methods':     [{'value': v, 'label': l} for v, l in DepreciationMethod.choices],
            'conventions': [{'value': v, 'label': l} for v, l in DepreciationConvention.choices],
        })
