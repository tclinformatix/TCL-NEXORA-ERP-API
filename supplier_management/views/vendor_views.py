from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from ..models import Vendor
from ..utils.vendor_utils import VendorUtils
from ..utils.vendor_capability_utils import VendorCapabilityUtils
from ..utils.vendor_match_utils import VendorMatchUtils

import logging

logger = logging.getLogger(__name__)


def _flatten_django_validation_error(e):
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class VendorViewSet(viewsets.ViewSet):
    """Primary Vendor Management API. Uses the `supplier` permission resource so
    existing role grants carry over unchanged."""

    @property
    def vendor_utils(self):
        return VendorUtils(self.request)

    @property
    def capability_utils(self):
        return VendorCapabilityUtils(self.request)

    # ---------------------------------------------------------------- vendor

    @require_hrm_permission('vendors', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-vendors', permission_classes=[IsAuthenticated])
    def fetch_vendors(self, request):
        try:
            filters = {
                'search': request.query_params.get('search'),
                'country': request.query_params.get('country'),
                'is_foreign': request.query_params.get('is_foreign'),
                'is_active': request.query_params.get('is_active'),
                'type_code': request.query_params.get('type_code'),
                'is_local_shop': request.query_params.get('is_local_shop'),
            }
            filters = {k: v for k, v in filters.items() if v is not None}
            return Response(self.vendor_utils.fetch_vendors(filters), status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Unexpected error while fetching vendors", exc_info=True)
            return Response({'error': "Unexpected error occurred while fetching vendors"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'view')
    @action(detail=True, methods=['GET'], url_path='get-vendor', permission_classes=[IsAuthenticated])
    def get_vendor(self, request, pk=None):
        try:
            return Response(self.vendor_utils.get_vendor_detail(pk), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except DjangoValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching vendor with ID: {pk}", exc_info=True)
            return Response({'error': f"Error fetching vendor with ID: {pk}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'create')
    @action(detail=False, methods=['POST'], url_path='create-vendor', permission_classes=[IsAuthenticated])
    def create_vendor(self, request):
        try:
            data = self.vendor_utils.create_vendor(request.data.copy())
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'error': f"Error validating vendor create request. {_flatten_django_validation_error(e)}"},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            return Response({'error': f"Error validating vendor data. {_flatten_django_validation_error(e)}"},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Unexpected error while creating vendor", exc_info=True)
            return Response({'error': "Unexpected error occurred while creating vendor"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-vendor', permission_classes=[IsAuthenticated])
    def update_vendor(self, request, pk=None):
        try:
            vendor = Vendor.objects.select_related('company').get(id=pk)
            data = self.vendor_utils.update_vendor(vendor, request.data.copy())
            return Response(data, status=STATUS.HTTP_200_OK)
        except Vendor.DoesNotExist:
            return Response({'error': f"Vendor not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            return Response({'error': f"Error validating vendor update request. {_flatten_django_validation_error(e)}"},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            return Response({'error': f"Error validating vendor data. {_flatten_django_validation_error(e)}"},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error updating vendor with ID: {pk}", exc_info=True)
            return Response({'error': "Unexpected error occurred while updating vendor"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-vendor', permission_classes=[IsAuthenticated])
    def delete_vendor(self, request, pk=None):
        try:
            vendor = Vendor.objects.get(id=pk)
            is_deleted, message = self.vendor_utils.delete_vendor(vendor)
            return Response({'message': message}, status=STATUS.HTTP_200_OK)
        except Vendor.DoesNotExist:
            return Response({'error': f"Vendor not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete vendor. It has associated records. Deactivate it instead."},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting vendor with ID: {pk}.\n{e}", exc_info=True)
            return Response({'error': f"Error deleting vendor. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'view')
    @action(detail=False, methods=['GET'], url_path='dropdown', permission_classes=[IsAuthenticated])
    def dropdown(self, request):
        try:
            return Response(self.vendor_utils.get_vendor_dropdown(), status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Error fetching vendor dropdown", exc_info=True)
            return Response({'error': "Error fetching vendor dropdown"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('purchase-order', 'create')
    @action(detail=False, methods=['POST'], url_path='quick-create-local-shop', permission_classes=[IsAuthenticated])
    def quick_create_local_shop(self, request):
        """Add (or reuse) a local shop straight from a purchase form.

        Gated on `purchase-order` create, not `vendors` create: the person
        recording the purchase is the buyer, who usually holds no vendor
        permission at all.
        """
        try:
            data = self.vendor_utils.quick_create_local_shop(request.data.copy())
            return Response(data, status=STATUS.HTTP_200_OK if data.get('reused') else STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error quick-creating local shop: {flatten_error(e)}", exc_info=True)
            return Response({'error': "Error creating local shop"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------- type assignments

    @require_hrm_permission('vendors', 'update')
    @action(detail=True, methods=['POST'], url_path='assign-type', permission_classes=[IsAuthenticated])
    def assign_type(self, request, pk=None):
        try:
            data = self.vendor_utils.assign_type(pk, request.data)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error assigning vendor type for vendor {pk}", exc_info=True)
            return Response({'error': "Error assigning vendor type"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'update')
    @action(detail=True, methods=['POST'], url_path='remove-type', permission_classes=[IsAuthenticated])
    def remove_type(self, request, pk=None):
        try:
            assignment_id = request.data.get('assignment_id')
            _, message = self.vendor_utils.remove_type(pk, assignment_id)
            return Response({'message': message}, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error removing vendor type for vendor {pk}", exc_info=True)
            return Response({'error': "Error removing vendor type"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ---------------------------------------------------------- capabilities

    @require_hrm_permission('vendors', 'view')
    @action(detail=True, methods=['GET'], url_path='capabilities', permission_classes=[IsAuthenticated])
    def get_capabilities(self, request, pk=None):
        try:
            return Response(self.capability_utils.fetch_capabilities(pk), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching capabilities for vendor {pk}", exc_info=True)
            return Response({'error': "Error fetching capabilities"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'update')
    @action(detail=True, methods=['POST'], url_path='add-capability', permission_classes=[IsAuthenticated])
    def add_capability(self, request, pk=None):
        try:
            data = self.capability_utils.create_capability(pk, request.data.copy())
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error adding capability for vendor {pk}", exc_info=True)
            return Response({'error': "Error adding capability"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'update')
    @action(detail=True, methods=['POST'], url_path='update-capability', permission_classes=[IsAuthenticated])
    def update_capability(self, request, pk=None):
        try:
            capability_id = request.data.get('capability_id')
            data = self.capability_utils.update_capability(pk, capability_id, request.data.copy())
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error updating capability for vendor {pk}", exc_info=True)
            return Response({'error': "Error updating capability"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'update')
    @action(detail=True, methods=['POST'], url_path='remove-capability', permission_classes=[IsAuthenticated])
    def remove_capability(self, request, pk=None):
        try:
            capability_id = request.data.get('capability_id')
            _, message = self.capability_utils.delete_capability(pk, capability_id)
            return Response({'message': message}, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error removing capability for vendor {pk}", exc_info=True)
            return Response({'error': "Error removing capability"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # -------------------------------------------------- cross-module dropdowns

    @require_hrm_permission('vendors', 'view')
    @action(detail=False, methods=['GET'], url_path='items-dropdown', permission_classes=[IsAuthenticated])
    def items_dropdown(self, request):
        try:
            filters = {
                'is_service': request.query_params.get('is_service'),
                'is_active': request.query_params.get('is_active'),
                'search': request.query_params.get('search'),
            }
            filters = {k: v for k, v in filters.items() if v is not None}
            # `?include_ids=a,b,c` keeps already-tagged items resolvable even when
            # they fall outside the current search page.
            include_ids = request.query_params.get('include_ids')
            if include_ids:
                filters['include_ids'] = [i for i in include_ids.split(',') if i.strip()]
            return Response(self.vendor_utils.get_items_dropdown(filters), status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Error fetching items dropdown", exc_info=True)
            return Response({'error': "Error fetching items dropdown"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'view')
    @action(detail=False, methods=['GET'], url_path='capability-match', permission_classes=[IsAuthenticated])
    def capability_match(self, request):
        """Which vendors can deliver these items? `?item_ids=a,b,c`

        Matches on three tiers (exact item / sub-category / category) so a vendor
        tagged only with an item's category still counts. Generic on purpose —
        procurement's RFQ endpoint resolves its own item ids and delegates here.
        """
        try:
            raw = request.query_params.get('item_ids') or ''
            item_ids = [i.strip() for i in raw.split(',') if i.strip()]
            company = self.vendor_utils._get_user_company()
            data = VendorMatchUtils(request).match_vendors_for_items(company, item_ids)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_django_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error matching vendor capabilities: {flatten_error(e)}", exc_info=True)
            return Response({'error': "Error matching vendor capabilities"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'view')
    @action(detail=False, methods=['GET'], url_path='categories-dropdown', permission_classes=[IsAuthenticated])
    def categories_dropdown(self, request):
        try:
            filters = {'search': request.query_params.get('search')}
            filters = {k: v for k, v in filters.items() if v is not None}
            return Response(self.vendor_utils.get_categories_dropdown(filters), status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Error fetching categories dropdown", exc_info=True)
            return Response({'error': "Error fetching categories dropdown"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # -------------------------------------------------------------- audit logs

    @require_hrm_permission('vendors', 'view')
    @action(detail=True, methods=['GET'], url_path='get-vendor-history', permission_classes=[IsAuthenticated])
    def get_vendor_history(self, request, pk=None):
        try:
            vendor = Vendor.objects.select_related('company').get(id=pk)
            history = get_object_audit_history(
                obj=vendor, identifier_fields=build_identifier_fields(vendor), label='Vendor',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except Vendor.DoesNotExist:
            return Response({'error': f"Vendor not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            logger.error(f"Database error fetching vendor history: {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Database error fetching vendor history. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.error(f"Unexpected error fetching vendor history: {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendors', 'view')
    @action(detail=False, methods=['GET'], url_path='get-vendor-model-history', permission_classes=[IsAuthenticated])
    def get_vendor_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Vendor,request=request), status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            logger.error(f"Database error fetching vendor model history: {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Database error fetching vendor model history. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.error(f"Unexpected error fetching vendor model history: {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
