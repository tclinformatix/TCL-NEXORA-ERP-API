from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity,
)
from accounting.models import JournalLine
from snapshot.models import CompanyModelSnapShot
from audit.mixins import AuditLogMixin

from accounting.subsidiary_ledger_management.serializers import (
    SubsidiaryEntityListSerializer,
    SubsidiaryEntityDetailSerializer,
    SubsidiaryEntityCreateSerializer,
    SubsidiaryEntityUpdateSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)


class SubsidiaryEntityUtils:
    """Utils for SubsidiaryEntity operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
    
    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    
    def fetch_subsidiary_entities(self, filters: Optional[dict] = None):
        """
        Fetch all subsidiary entities with optional filters.
        Filters: entity_type, code, display_name, is_active, search
        """
        try:
            company = self._get_user_company()

            queryset = SubsidiaryEntity.objects.filter(
                company=company
            ).select_related('company', 'content_type')

            # Apply filters
            if filters:
                if filters.get('entity_type'):
                    queryset = queryset.filter(entity_type=filters['entity_type'])
                
                if filters.get('code'):
                    queryset = queryset.filter(code__icontains=filters['code'])
                
                if filters.get('display_name'):
                    queryset = queryset.filter(display_name__icontains=filters['display_name'])
                
                if filters.get('is_active') is not None:
                    is_active = filters['is_active']
                    if isinstance(is_active, str):
                        is_active = is_active.lower() in ('true', '1', 'yes')
                    queryset = queryset.filter(is_active=is_active)
                
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(code__icontains=search_term) |
                        Q(display_name__icontains=search_term)
                    )

            queryset = queryset.order_by('entity_type', 'code', '-created_at')
            serializer = SubsidiaryEntityListSerializer(queryset, many=True)
            return serializer.data

        except Exception:
            raise
    
    def get_subsidiary_entity_detail(self, entity_id: str):
        """Get detailed information about a subsidiary entity"""
        try:
            company = self._get_user_company()
            
            entity = SubsidiaryEntity.objects.select_related(
                'company', 'content_type'
            ).get(id=entity_id, company=company)

            serializer = SubsidiaryEntityDetailSerializer(entity)
            return serializer.data

        except SubsidiaryEntity.DoesNotExist:
            raise ValidationError(f"Subsidiary entity with ID {entity_id} not found.")
        except Exception:
            raise
    
    @transaction.atomic
    def create_subsidiary_entity(self, payload: dict):
        """Create a new subsidiary entity"""
        try:
            company = self._get_user_company()
            payload['company'] = company.id

            serializer = SubsidiaryEntityCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )

            return SubsidiaryEntityDetailSerializer(instance).data

        except ValidationError:
            raise
        except Exception:
            raise
    
    @transaction.atomic
    def update_subsidiary_entity(self, entity: SubsidiaryEntity, payload: dict):
        """Update an existing subsidiary entity"""
        try:
            previous_data = SubsidiaryEntityDetailSerializer(entity).data

            serializer = SubsidiaryEntityUpdateSerializer(entity, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            changed_data = SubsidiaryEntityDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )

            return True, "Subsidiary entity updated successfully.", SubsidiaryEntityDetailSerializer(instance).data

        except ValidationError:
            raise
        except Exception:
            raise
    
    @transaction.atomic
    def deactivate_subsidiary_entity(self, entity: SubsidiaryEntity):
        """Deactivate a subsidiary entity (soft delete)"""
        try:
            if not entity.is_active:
                return False, "Subsidiary entity is already inactive."

            # Check if there are posted journal lines using this entity
            posted_lines_count = JournalLine.objects.filter(
                subsidiary_entity=entity,
                entry__status='POSTED'
            ).count()

            if posted_lines_count > 0:
                logger.warning(
                    f"Deactivating subsidiary entity {entity.id} with {posted_lines_count} posted journal lines."
                )

            entity.is_active = False
            entity.save(update_fields=['is_active', 'updated_at'])

            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=entity,
                changes={'is_active': {'old': True, 'new': False}}
            )

            return True, "Subsidiary entity deactivated successfully."

        except Exception:
            raise