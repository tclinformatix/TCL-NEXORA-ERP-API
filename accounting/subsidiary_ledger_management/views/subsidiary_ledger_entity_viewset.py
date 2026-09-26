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
from audit.utils import get_model_class_history

from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity,
    SubsidiaryEntityType,
    AccountSubLedgerPolicy,
)
from accounting.subsidiary_ledger_management.utils.subsidiary_entity_utils import SubsidiaryEntityUtils
from accounting.subsidiary_ledger_management.serializers import SubsidiaryEntityListSerializer
from requisition_management.pagination import CustomPageNumberPagination

import logging
from system_manager.utils.company_scope import scoped_get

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


class SubsidiaryEntityViewSet(viewsets.ViewSet):
    """ViewSet for SubsidiaryEntity read/search operations"""

    pagination_class = CustomPageNumberPagination

    @property
    def entity_utils(self):
        return SubsidiaryEntityUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('subsidiary_entity', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='model-history', permission_classes=[IsAuthenticated])
    def model_history(self, request):
        """Change log for the SubsidiaryEntity model (all records)."""
        try:
            return Response(get_model_class_history(model_class=SubsidiaryEntity,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching subsidiary entity model history", exc_info=True)
            return Response(
                {'error': f"Error fetching model history. {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subsidiary_entity', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-entities', permission_classes=[IsAuthenticated])
    def fetch_entities(self, request):
        """
        Fetch all subsidiary entities for the user's company with optional filters.
        Query params: entity_type, code, display_name, is_active, search
        """
        try:
            filters = {
                'entity_type': request.query_params.get('entity_type'),
                'code': request.query_params.get('code'),
                'display_name': request.query_params.get('display_name'),
                'is_active': request.query_params.get('is_active'),
                'search': request.query_params.get('search'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v is not None}

            queryset = self.entity_utils.fetch_subsidiary_entities(filters)
            page = self.paginator.paginate_queryset(queryset, request)
            return self.paginator.get_paginated_response(SubsidiaryEntityListSerializer(page, many=True).data)

        except Exception:
            logger.error("Unexpected error while fetching subsidiary entities", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while fetching subsidiary entities"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('subsidiary_entity', 'view')
    @action(detail=True, methods=['GET'], url_path='get-entity', permission_classes=[IsAuthenticated])
    def get_entity_detail(self, request, pk=None):
        """Get detailed information about a specific subsidiary entity"""
        try:
            data = self.entity_utils.get_subsidiary_entity_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error fetching subsidiary entity with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching subsidiary entity with ID: {pk}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('subsidiary_entity', 'create')
    @action(detail=False, methods=['POST'], url_path='create-entity', permission_classes=[IsAuthenticated])
    def create_entity(self, request):
        """Create a new subsidiary entity"""
        try:
            payload = request.data.copy()
            data = self.entity_utils.create_subsidiary_entity(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating subsidiary entity create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating subsidiary entity data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error("Unexpected error while creating subsidiary entity", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while creating subsidiary entity"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
            
    @require_hrm_permission('subsidiary_entity', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-entity', permission_classes=[IsAuthenticated])
    def update_entity(self, request, pk=None):
        """Update an existing subsidiary entity"""
        try:
            entity = scoped_get(request, SubsidiaryEntity, id=pk)
            payload = request.data.copy()

            is_updated, message, data = self.entity_utils.update_subsidiary_entity(entity, payload)

            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)

            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        except SubsidiaryEntity.DoesNotExist:
            return Response(
                {'error': f"Subsidiary entity not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating subsidiary entity update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Error updating subsidiary entity with ID: {pk}", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while updating subsidiary entity"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('subsidiary_entity', 'delete')
    @action(detail=True, methods=['POST'], url_path='deactivate-entity', permission_classes=[IsAuthenticated])
    def deactivate_entity(self, request, pk=None):
        """Deactivate a subsidiary entity (soft delete)"""
        try:
            entity = scoped_get(request, SubsidiaryEntity, id=pk)
            is_deactivated, message = self.entity_utils.deactivate_subsidiary_entity(entity)

            if is_deactivated:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )

            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        except SubsidiaryEntity.DoesNotExist:
            return Response(
                {'error': f"Subsidiary entity not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deactivating subsidiary entity with ID: {pk}.\n{e}", exc_info=True)
            return Response(
                {'error': f"Error deactivating subsidiary entity. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['GET'], url_path='entity-types', permission_classes=[IsAuthenticated])
    def get_entity_types(self, request):
        """Get list of available subsidiary entity types"""
        try:
            entity_types = [
                {'value': choice[0], 'label': choice[1]}
                for choice in SubsidiaryEntityType.choices
            ]
            return Response(entity_types, status=STATUS.HTTP_200_OK)

        except Exception:
            logger.error("Error fetching entity types", exc_info=True)
            return Response(
                {'error': "Error fetching entity types"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    