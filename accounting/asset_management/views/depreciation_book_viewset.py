import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from authentication.permissions import IsAuthenticated
from accounting.asset_management.utils.asset_utils import DepreciationBookUtils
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


class DepreciationBookViewSet(viewsets.ViewSet):
    """
    Endpoints for AssetDepreciationBook and its Schedule.

    asset_id is passed as a URL kwarg on nested routes;
    book_id is the standard {pk}.
    """

    @property
    def _utils(self):
        return DepreciationBookUtils(self.request)

    # ── Books for an asset ────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-books', permission_classes=[IsAuthenticated])
    def fetch_books(self, request):
        asset_id = request.query_params.get('asset_id')
        if not asset_id:
            return Response({'error': 'asset_id query parameter required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            data = self._utils.fetch_books(asset_id)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching books for asset {asset_id}", exc_info=True)
            return Response({'error': 'Error fetching depreciation books'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Book detail ───────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-book', permission_classes=[IsAuthenticated])
    def get_book(self, request, pk=None):
        try:
            data = self._utils.get_book_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching book {pk}", exc_info=True)
            return Response({'error': 'Error fetching depreciation book'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create book ───────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='create-book', permission_classes=[IsAuthenticated])
    def create_book(self, request):
        asset_id = request.data.get('asset_id')
        if not asset_id:
            return Response({'error': 'asset_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            payload = {k: v for k, v in request.data.items() if k != 'asset_id'}
            data = self._utils.create_book(asset_id, payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error creating depreciation book", exc_info=True)
            return Response({'error': 'Error creating depreciation book'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Generate schedule ─────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'generate')
    @action(detail=True, methods=['POST'], url_path='generate-schedule', permission_classes=[IsAuthenticated])
    def generate_schedule(self, request, pk=None):
        try:
            result = self._utils.generate_schedule(pk)
            return Response(result, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError, ValueError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error generating schedule for book {pk}", exc_info=True)
            return Response({'error': 'Error generating depreciation schedule'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Get schedule ──────────────────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-schedule', permission_classes=[IsAuthenticated])
    def get_schedule(self, request, pk=None):
        try:
            data = self._utils.get_schedule(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching schedule for book {pk}", exc_info=True)
            return Response({'error': 'Error fetching depreciation schedule'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Post depreciation period ──────────────────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'post')
    @action(detail=True, methods=['POST'], url_path='post-period', permission_classes=[IsAuthenticated])
    def post_period(self, request, pk=None):
        """
        Post depreciation for a book.
        Payload: {period_id, journal_id, sequence_no (optional)}
        If sequence_no is omitted, all unposted lines for the period are posted.
        """
        try:
            from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
            from authentication.user_handler import UserHandler
            handler = UserHandler(request)
            posted_by = str(handler.get_user_display_name() or 'System')

            result = self._utils.post_period(pk, request.data.copy(), posted_by_name=posted_by)
            return Response(result, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error posting depreciation for book {pk}", exc_info=True)
            return Response({'error': 'Error posting depreciation'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Update UOP units for a schedule line ──────────────────────────────────

    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=True, methods=['POST'], url_path='update-uop-units', permission_classes=[IsAuthenticated])
    def update_uop_units(self, request, pk=None):
        """
        For Units-of-Production books: set units_in_period on a schedule line
        and recalculate the depreciation amount.
        Payload: {sequence_no, units_in_period}
        """
        try:
            from decimal import Decimal
            from accounting.asset_management.models import AssetDepreciationSchedule
            from accounting.asset_management.utils.schedule_generator import DepreciationScheduleGenerator

            book = self._utils._get_book(pk)
            seq_no = request.data.get('sequence_no')
            units  = request.data.get('units_in_period')

            if not seq_no or units is None:
                return Response(
                    {'error': 'sequence_no and units_in_period are required.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )

            line = AssetDepreciationSchedule.objects.get(book=book, sequence_no=seq_no)
            if line.is_posted:
                return Response({'error': 'Cannot modify a posted schedule line.'}, status=STATUS.HTTP_400_BAD_REQUEST)

            line.units_in_period = Decimal(str(units))
            line.save(update_fields=['units_in_period'])

            DepreciationScheduleGenerator(book).recalculate_uop_row(line)
            line.refresh_from_db()

            from accounting.asset_management.serializers.depreciation_serializers import AssetDepreciationScheduleSerializer
            return Response(AssetDepreciationScheduleSerializer(line).data, status=STATUS.HTTP_200_OK)

        except (ValidationError, DjangoValidationError, ValueError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error updating UOP units for book {pk}", exc_info=True)
            return Response({'error': 'Error updating UOP units'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
