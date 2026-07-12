from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from ..models import Vendor
from snapshot.models import CompanyModelSnapShot
from ..serializers.supplier_serializers import (
    SupplierListSerializer,
    SupplierDetailSerializer,
    SupplierCreateSerializer,
    SupplierUpdateSerializer,
)
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)


class SupplierUtils:
    """Utils for Supplier operations"""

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

    def _get_user_company(self):
        """Resolve the company this request is scoped to.

        Honors an explicit `?company_uuid=`/`?company=`/`?company_id=` (or body)
        company selector — validating the user may access it — and falls back to
        the user's own company. This supports users who operate across companies.
        """
        try:
            return self.user_access_service_utils.get_scoped_company()
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def _get_current_user(self):
        """Get the current ERP user"""
        user_data = self.user_handler.prepare_user_data(user=self.request.user)
        return user_data.get('erp_user')

    def fetch_suppliers(self, filters=None):
        """Fetch all suppliers with optional filters"""
        try:
            company = self._get_user_company()

            queryset = Vendor.objects.filter(
                company=company
            ).select_related('company')

            # Apply filters
            if filters:
                if filters.get('supplier_name'):
                    queryset = queryset.filter(supplier_name__icontains=filters['supplier_name'])
                
                if filters.get('country'):
                    queryset = queryset.filter(country__icontains=filters['country'])
                
                if filters.get('is_foreign') is not None:
                    is_foreign = filters['is_foreign']
                    if isinstance(is_foreign, str):
                        is_foreign = is_foreign.lower() in ('true', '1', 'yes')
                    queryset = queryset.filter(is_a_foreign_supplier=is_foreign)
                
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(supplier_name__icontains=search_term) |
                        Q(contact_no__icontains=search_term) |
                        Q(email__icontains=search_term) |
                        Q(representative__icontains=search_term)
                    )

            queryset = queryset.order_by('-created_at')
            serializer = SupplierListSerializer(queryset, many=True)
            return serializer.data

        except Exception:
            raise

    def get_supplier_detail(self, supplier_id):
        """Get detailed information about a supplier"""
        try:
            company = self._get_user_company()

            supplier = Vendor.objects.select_related(
                'company'
            ).get(id=supplier_id, company=company)

            serializer = SupplierDetailSerializer(supplier)
            return serializer.data

        except Vendor.DoesNotExist:
            raise ValidationError(f"Supplier with ID {supplier_id} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_supplier(self, payload):
        """Create a new supplier"""
        try:
            company = self._get_user_company()

            serializer = SupplierCreateSerializer(data=payload, context={'company': company})
            serializer.is_valid(raise_exception=True)

            instance = Vendor.objects.create(
                company=company,
                **serializer.validated_data
            )

            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )

            return SupplierDetailSerializer(instance).data

        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_supplier(self, supplier, payload):
        """Update an existing supplier"""
        try:
            previous_data = SupplierDetailSerializer(supplier).data

            serializer = SupplierUpdateSerializer(
                supplier, data=payload, partial=True,
                context={'company': supplier.company},
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            changed_data = SupplierDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )

            return True, "Supplier updated successfully.", SupplierDetailSerializer(instance).data

        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_supplier(self, supplier):
        """Delete a supplier"""
        try:
            # Check for related records (e.g., purchase orders, invoices)
            # Add your business logic checks here
            # Example:
            # if supplier.purchase_orders.exists():
            #     return False, "Cannot delete supplier with existing purchase orders."

            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=supplier
            )

            supplier.delete()
            return True, "Supplier deleted successfully."

        except Exception:
            raise

    def get_supplier_dropdown(self):
        """Get suppliers for dropdown selection"""
        try:
            company = self._get_user_company()

            suppliers = Vendor.objects.filter(
                company=company
            ).values('id', 'supplier_name').order_by('supplier_name')

            # Emit both keys so legacy consumers (AP/Payment/Vendor-Bill read
            # ``supplier_name``) and new vendor front-ends (read ``vendor_name``)
            # both work off the same payload.
            return [
                {'id': s['id'], 'supplier_name': s['supplier_name'], 'vendor_name': s['supplier_name']}
                for s in suppliers
            ]

        except Exception:
            raise