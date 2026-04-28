import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from ..utils.asset_assignment_responsible_utils import AssetAssignmentResponsibleUtils
from ..models import AssetAssignmentResponsible
from audit.utils import get_model_class_history

logger=logging.getLogger(__name__)

class AssetAssignmentResponsibleViewset(viewsets.ViewSet):

    def _utils(self,request):
        return AssetAssignmentResponsibleUtils(request=request)
    
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_responsibles(self, request):
        try:
            data = self._utils(request).fetch_asset_assignment_responsible_list()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching Asset Assignment Responsible: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_responsible(self, request, pk=None):
        try:
            data = self._utils(request).get_asset_assignment_responsible(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching Asset Assignment Responsible with {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_responsible(self, request):
        try:
            data = self._utils(request).create_assignment_responsible()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating Asset Assignment Responsible: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_responsible(self, request, pk=None):
        try:
            data = self._utils(request).update_assignment_responsible(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating Asset Assignment Responsible with {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_responsible(self, request, pk=None):
        try:
            self._utils(request).delete_assignment_responsible(pk)
            return Response({'success':True,'message':f'Asset Assignment Responsible with id {pk} is deleted'},status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting Asset Assignment Responsible with {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=["GET"], url_path="get-responsible-history", permission_classes=[IsAuthenticated])
    def get_responsible_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_assignment_responsible_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Assignment Responsible history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Assignment Responsible history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Assignment Responsible model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='get-responsible-model-history', permission_classes=[IsAuthenticated])
    def get_responsible_model_history(self,request):
        try:
            approval_level_model_history = get_model_class_history(AssetAssignmentResponsible)
            return Response(approval_level_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Assignment Responsible model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Assignment Responsible model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Assignment Responsible model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )