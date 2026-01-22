from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission

from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType
from accounting.subsidiary_ledger_management.utils.subsidiary_report_utils import SubsidiaryLedgerReportUtils
import logging

logger = logging.getLogger(__name__)


def _flatten_django_validation_error(e):
    """Flatten Django validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)

class SubsidiaryLedgerReportViewSet(viewsets.ViewSet):
    """ViewSet for Subsidiary Ledger reporting (statement and breakdown)"""

    @property
    def report_utils(self):
        return SubsidiaryLedgerReportUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)

    @require_hrm_permission('subsidiary_ledger', 'view')
    @action(detail=True, methods=['GET'], url_path='statement', permission_classes=[IsAuthenticated])
    def get_ledger_statement(self, request, pk=None):
        """
        Get ledger statement for a specific subsidiary entity.
        
        URL: /ledger/subsidiary/{subsidiary_entity_id}/statement/
        
        Query params:
            - date_from: Start date (YYYY-MM-DD)
            - date_to: End date (YYYY-MM-DD)
            - account: Filter by account ID
            - page: Page number (default: 1)
            - page_size: Items per page (default: 50)
        """
        try:
            date_from = request.query_params.get('date_from')
            date_to = request.query_params.get('date_to')
            account_id = request.query_params.get('account')
            page = int(request.query_params.get('page', 1))
            page_size = int(request.query_params.get('page_size', 50))

            # Validate page_size
            if page_size < 1:
                page_size = 50
            elif page_size > 500:
                page_size = 500

            data = self.report_utils.get_subsidiary_ledger_statement(
                subsidiary_entity_id=pk,
                date_from=date_from,
                date_to=date_to,
                account_id=account_id,
                page=page,
                page_size=page_size
            )
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValueError as e:
            return Response(
                {'error': f"Invalid parameter value: {str(e)}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Error generating ledger statement for entity: {pk}", exc_info=True)
            return Response(
                {'error': "Error generating ledger statement"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subsidiary_ledger', 'view')
    @action(detail=True, methods=['GET'], url_path='breakdown', permission_classes=[IsAuthenticated])
    def get_account_breakdown(self, request, pk=None):
        """
        Get account breakdown grouped by subsidiary entity.
        
        URL: /ledger/account/{account_id}/breakdown/
        
        Query params:
            - date_from: Start date (YYYY-MM-DD)
            - date_to: End date (YYYY-MM-DD)
            - entity_type: Filter by entity type (SUPPLIER, CUSTOMER, etc.)
        """
        try:
            date_from = request.query_params.get('date_from')
            date_to = request.query_params.get('date_to')
            entity_type = request.query_params.get('entity_type')

            # Validate entity_type if provided
            if entity_type and entity_type not in SubsidiaryEntityType.values:
                return Response(
                    {'error': f"Invalid entity_type. Must be one of: {', '.join(SubsidiaryEntityType.values)}"},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )

            data = self.report_utils.get_account_breakdown(
                account_id=pk,
                date_from=date_from,
                date_to=date_to,
                entity_type=entity_type
            )
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error generating account breakdown for account: {pk}", exc_info=True)
            return Response(
                {'error': "Error generating account breakdown"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )