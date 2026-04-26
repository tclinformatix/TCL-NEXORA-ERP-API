import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from audit.utils import get_model_class_history
from ..utils.asset_request.asset_request_utils import AssetRequestUtils

logger=logging.getLogger(__name__)

class AssetRequestViewset(viewsets.ViewSet):
    
    def _utils(self, request):
        return AssetRequestUtils(request)
    
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_asset_requests(self, request):
        try:
            data = self._utils(request).list_categories()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing categories: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)