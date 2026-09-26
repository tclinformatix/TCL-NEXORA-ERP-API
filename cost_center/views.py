import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db import transaction
from django.db.models import Q, ProtectedError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from audit.mixins import AuditLogMixin
from audit.utils import get_model_class_history

from cost_center.models import CostCenter, CostCenterType
from cost_center.serializers.cost_center_serializers import (
    CostCenterTypeSerializer,
    CostCenterListSerializer,
    CostCenterDetailSerializer,
)

logger = logging.getLogger(__name__)


class CostCenterTypeViewSet(viewsets.ViewSet):
    """CRUD for cost-center / project types, scoped to the acting company."""

    @property
    def _company(self):
        return UserAccessServiceUtils(self.request).get_scoped_company()

    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = CostCenterType.objects.filter(company=self._company).order_by('type_name')
            return Response({'data': CostCenterTypeSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('cost center type fetch failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_type(self, request):
        try:
            serializer = CostCenterTypeSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(company=self._company)
            return Response({'message': f'Cost center type "{obj.type_name}" created.',
                             'data': CostCenterTypeSerializer(obj).data}, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            logger.error('cost center type create failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_type(self, request, pk=None):
        try:
            obj = CostCenterType.objects.get(pk=pk, company=self._company)
        except CostCenterType.DoesNotExist:
            return Response({'error': 'Cost center type not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            serializer = CostCenterTypeSerializer(obj, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response({'message': 'Cost center type updated.',
                             'data': CostCenterTypeSerializer(obj).data})
        except Exception as e:
            logger.error('cost center type update failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_type(self, request, pk=None):
        try:
            obj = CostCenterType.objects.get(pk=pk, company=self._company)
        except CostCenterType.DoesNotExist:
            return Response({'error': 'Cost center type not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            obj.delete()
            return Response({'message': 'Cost center type deleted.'})
        except ProtectedError:
            return Response({'error': 'Type is in use by cost centers and cannot be deleted.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)


class CostCenterViewSet(AuditLogMixin, viewsets.ViewSet):
    """CRUD for the company Cost Center master. Cost centers tag every journal line,
    cheque, etc. for profitability, so they are scoped per company and soft-deleted."""

    @property
    def _company(self):
        return UserAccessServiceUtils(self.request).get_scoped_company()

    def _clear_other_payroll_defaults(self, location_id, keep_pk):
        """One default per location: unsetting the old one is part of setting a new one.

        Without this, saving a second ``is_payroll_default=True`` row at an already-defaulted
        location hits the database's unique constraint as a raw IntegrityError - correct, but
        not how "switch the default" should have to be expressed from the UI.
        """
        if not location_id:
            return
        (
            CostCenter.objects
            .filter(company=self._company, cost_center_location_id=location_id,
                     is_payroll_default=True)
            .exclude(pk=keep_pk)
            .update(is_payroll_default=False)
        )

    @action(detail=False, methods=['GET'], url_path='model-history', permission_classes=[IsAuthenticated])
    def model_history(self, request):
        """Change log for the CostCenter model (all records)."""
        try:
            return Response(get_model_class_history(model_class=CostCenter,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('cost center model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = CostCenter.objects.filter(company=self._company).select_related(
                'cost_center_type', 'cost_center_location', 'cost_center_project', 'manager'
            ).order_by('cost_center_name')

            if request.query_params.get('cost_center_type'):
                qs = qs.filter(cost_center_type_id=request.query_params['cost_center_type'])
            if request.query_params.get('is_active') is not None:
                qs = qs.filter(is_active=request.query_params['is_active'].lower() == 'true')
            search = request.query_params.get('search')
            if search:
                qs = qs.filter(Q(cost_center_name__icontains=search) | Q(short_name__icontains=search))

            return Response({'data': CostCenterListSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('cost center fetch failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['GET'], url_path='get', permission_classes=[IsAuthenticated])
    def get_one(self, request, pk=None):
        try:
            obj = CostCenter.objects.get(pk=pk, company=self._company)
            return Response({'data': CostCenterDetailSerializer(obj).data})
        except CostCenter.DoesNotExist:
            return Response({'error': 'Cost center not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    @transaction.atomic
    def create_center(self, request):
        try:
            serializer = CostCenterDetailSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            # Cleared before the insert, not after: the unique constraint is checked at
            # statement time, so a second is_payroll_default=True row at an already-defaulted
            # location would fail on insert if the old one were still flagged.
            if serializer.validated_data.get('is_payroll_default'):
                location = serializer.validated_data.get('cost_center_location')
                self._clear_other_payroll_defaults(location.pk if location else None, keep_pk=None)
            obj = serializer.save(company=self._company)
            self.log_action(request, 'CREATE', obj,
                            changes={'created': CostCenterDetailSerializer(obj).data},
                            operation=f'Created cost center {obj.cost_center_name}')
            return Response({'message': f'Cost center "{obj.cost_center_name}" created.',
                             'data': CostCenterDetailSerializer(obj).data}, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            logger.error('cost center create failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    @transaction.atomic
    def update_center(self, request, pk=None):
        try:
            obj = CostCenter.objects.get(pk=pk, company=self._company)
        except CostCenter.DoesNotExist:
            return Response({'error': 'Cost center not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            old_data = CostCenterDetailSerializer(obj).data
            serializer = CostCenterDetailSerializer(obj, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if serializer.validated_data.get('is_payroll_default'):
                location = serializer.validated_data.get(
                    'cost_center_location', obj.cost_center_location,
                )
                self._clear_other_payroll_defaults(
                    location.pk if location else None, keep_pk=obj.pk,
                )
            serializer.save()
            changes = self._get_changes(old_data, CostCenterDetailSerializer(obj).data)
            if changes:
                self.log_action(request, 'UPDATE', obj, changes=changes,
                                operation=f'Updated cost center {obj.cost_center_name}')
            return Response({'message': 'Cost center updated.',
                             'data': CostCenterDetailSerializer(obj).data})
        except Exception as e:
            logger.error('cost center update failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_center(self, request, pk=None):
        try:
            obj = CostCenter.objects.get(pk=pk, company=self._company)
        except CostCenter.DoesNotExist:
            return Response({'error': 'Cost center not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            self.log_action(request, 'DELETE', obj,
                            changes={'deleted': CostCenterDetailSerializer(obj).data},
                            operation=f'Deleted cost center {obj.cost_center_name}')
            obj.delete()
            return Response({'message': 'Cost center deleted.'})
        except ProtectedError:
            return Response({'error': 'Cost center is referenced by transactions and cannot be deleted; '
                                      'deactivate it instead.'}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=True, methods=['POST'], url_path='deactivate', permission_classes=[IsAuthenticated])
    def deactivate_center(self, request, pk=None):
        try:
            obj = CostCenter.objects.get(pk=pk, company=self._company)
            was_payroll_default = obj.is_payroll_default
            obj.is_active = False
            # An inactive centre cannot remain a payroll default: the constraint only
            # applies to active rows, so leaving the flag set here would not error - it
            # would just point payroll's resolver at a centre it has to skip.
            obj.is_payroll_default = False
            obj.save(update_fields=['is_active', 'is_payroll_default'])
            changes = {'is_active': {'old': True, 'new': False}}
            if was_payroll_default:
                changes['is_payroll_default'] = {'old': True, 'new': False}
            self.log_action(request, 'UPDATE', obj, changes=changes,
                            operation=f'Deactivated cost center {obj.cost_center_name}')
            return Response({'message': 'Cost center deactivated.'})
        except CostCenter.DoesNotExist:
            return Response({'error': 'Cost center not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
