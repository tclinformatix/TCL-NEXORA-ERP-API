# import logging
# from django.core.exceptions import ValidationError
# from rest_framework import viewsets, status
# from rest_framework.decorators import action
# from rest_framework.response import Response

# from authentication.permissions import IsAuthenticated
# from system_manager.error_flattener import flatten_error

# # from ..utils.asset_meter_log_utils import AssetMeterReadingUtils, AssetWorkLogUtils

# logger = logging.getLogger(__name__)

# class AssetMeterReadingViewSet(viewsets.ViewSet):
#     """
#     Meter reading endpoints scoped to a specific asset.
#     All URLs are nested under /asset/{asset_pk}/meter-reading/...
#     """
#     def _utils(self, request):
#         return AssetMeterReadingUtils(request)
    
#     # GET /asset/{asset_pk}/meter-reading/list/
#     @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
#     def list_readings(self, request, asset_pk=None):
#         """
#         Query params (optional):
#           - meter_type: HOUR_METER | ODOMETER
#         """
#         try:
#             data = self._utils(request).list_readings(asset_pk)
#             return Response(data, status=status.HTTP_200_OK)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error listing meter readings for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     # POST /asset/{asset_pk}/meter-reading/create/
#     @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
#     def create_reading(self, request, asset_pk=None):
#         """
#         Body:
#           - reading_value (required): numeric, must be >= last reading
#           - meter_type (optional):    HOUR_METER (default) | ODOMETER
#           - source_note (optional):   free text
#         """
#         try:
#             data = self._utils(request).create_reading(asset_pk)
#             return Response(data, status=status.HTTP_201_CREATED)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error creating meter reading for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

# class AssetWorkLogViewSet(viewsets.ViewSet):
#     """
#     Daily work log endpoints scoped to a specific asset.
#     All URLs are nested under /asset/{asset_pk}/work-log/...
#     """

#     def _utils(self, request):
#         return AssetWorkLogUtils(request)
    
#     # GET /asset/{asset_pk}/work-log/list/
#     @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
#     def list_work_logs(self, request, asset_pk=None):
#         """
#         Query params (optional):
#           - date_from: YYYY-MM-DD
#           - date_to:   YYYY-MM-DD
#         """
#         try:
#             data = self._utils(request).list_work_logs(asset_pk)
#             return Response(data, status=status.HTTP_200_OK)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error listing work logs for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     # GET /asset/{asset_pk}/work-log/{pk}/detail/
#     @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
#     def get_work_log(self, request, asset_pk=None, pk=None):
#         try:
#             data = self._utils(request).get_work_log(asset_pk, pk)
#             return Response(data, status=status.HTTP_200_OK)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error fetching work log {pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     # POST /asset/{asset_pk}/work-log/create/
#     @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
#     def create_work_log(self, request, asset_pk=None):
#         """
#         Body:
#           - work_date (required):         YYYY-MM-DD — one log per asset per day
#           - start_meter / end_meter:      if both provided, run_hours is auto-calculated
#           - run_hours:                    used only if meter values are not provided
#           - start_time / end_time:        optional shift times
#           - project, cost_center, operator, work_description, remarks: all optional
#         """
#         try:
#             data = self._utils(request).create_work_log(asset_pk)
#             return Response(data, status=status.HTTP_201_CREATED)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error creating work log for asset {asset_pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
#     # PUT /asset/{asset_pk}/work-log/{pk}/update/
#     @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
#     def update_work_log(self, request, asset_pk=None, pk=None):
#         """
#         work_date and asset are protected from change.
#         Blocked if fuel entries are already linked to this log.
#         run_hours is recalculated if meter values are updated.
#         """
#         try:
#             data = self._utils(request).update_work_log(asset_pk, pk)
#             return Response(data, status=status.HTTP_200_OK)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error updating work log {pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     # DELETE /asset/{asset_pk}/work-log/{pk}/delete/
#     @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
#     def delete_work_log(self, request, asset_pk=None, pk=None):
#         """Blocked if fuel entries are linked to this log."""
#         try:
#             self._utils(request).delete_work_log(asset_pk, pk)
#             return Response(status=status.HTTP_204_NO_CONTENT)
#         except ValidationError as e:
#             return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             logger.error(f"Error deleting work log {pk}: {flatten_error(e)}", exc_info=True)
#             return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
