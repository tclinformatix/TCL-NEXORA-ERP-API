from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot,LocationModelSnapshot
from snapshot.serializers import EmployeeModelSnapshotListSerializer,CompanyModelSnapshotListSerializer
from ...serializers.signatory_layer.erp_signatory_layer_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from django.db import DatabaseError
from ..models import ERPSignatoryEngine, ERPSignatoryLayer, ERPSignatoryApproval
from django.utils.timezone import localtime
from system_manager.signatory_layer.models import ERPSignatoryLayer
from system_manager.serializers.signatory_layer.erp_signatory_engine_serializer import ERPSignatoryEngineListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
import logging
logger = logging.getLogger(__name__)

MODEL_NAME = 'ERP Signatory Layer'


class ERPSignatoryLayerUtils:
    """Utils for ERP Signatory Layer"""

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

    def utils(self):
        try:
            information = {}

            company = self.user_access_service_utils.get_user_company()[1]
            company_id = self.request.query_params.get('company_id')

            if company_id:
                SystemManager._check_user_company_permission(company,company_id)
                try:
                    company_inst = CompanyModelSnapShot.objects.get(id=company_id)
                except CompanyModelSnapShot.DoesNotExist:
                    logger.error(f"Error getting Utility Informations from ERP Signatory Layer Utils: {str(e)}",exc_info=True)
                    raise
                
                engine = ERPSignatoryEngine.objects.filter(company=company_inst)
                employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company_inst.reference_id)
                
                engine = ERPSignatoryEngineListSerializer(engine,many=True).data
                employees = EmployeeModelSnapshotListSerializer(employees,many=True).data

                information['engine'] = engine
                information['employees'] = employees
            
            information['companies'] = CompanyModelSnapshotListSerializer(company,many=True).data
            return information
        except Exception as e:
            logger.error(f"Error getting Utility Informations from ERP Signatory Layer Utils: {str(e)}",exc_info=True)
            raise

    def _get_user_data(self):
        """Get the user's company from request"""
        try:
            informations = {}
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            company = user_data.get('user_company')
            location = user_data.get('user_location')
            if not company:
                raise ValidationError("User company not found.")
            informations['company'] = company
            informations['location'] = location
            return informations
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def fetch_erp_signatory_layers(self, engine_pk, filters=None):
        """Fetch all layers for a specific engine"""
        try:
            engine = ERPSignatoryEngine.objects.get(pk=engine_pk)
            
            queryset = ERPSignatoryLayer.objects.select_related('engine').prefetch_related('signatories').filter(
                engine=engine
            )
            
            if filters:
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(name__icontains=search_term)
                    )
            
            queryset = queryset.order_by('layer_number')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = ERPSignatoryLayerListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError(f"ERP Signatory Engine with key: {engine_pk} not found.")
        except Exception:
            raise

    def get_effective_layers(self, engine_pk, project_pk=None):
        """
        Display-only preview of the full layer chain a task will get, merging in
        the project's own ProjectSignatoryLayer chain (if the engine has
        allow_project_signatory enabled and a project is given) ahead of this
        engine's own layers, renumbered 1..n. Submitter/PM rows are dynamic
        role-based entries (not layer-based) so they're not included here.
        """
        try:
            engine = ERPSignatoryEngine.objects.get(pk=engine_pk)

            effective_layers = []
            display_number = 0

            if engine.allow_project_signatory and project_pk:
                from project_management.models import Project, ProjectSignatoryLayer

                try:
                    project = Project.objects.get(pk=project_pk)
                except Project.DoesNotExist:
                    raise ValidationError(f"Project with key: {project_pk} not found.")

                project_layers = ProjectSignatoryLayer.objects.filter(
                    project=project
                ).order_by('layer_number').prefetch_related('signatories')

                for layer in project_layers:
                    display_number += 1
                    effective_layers.append({
                        'display_layer_number': display_number,
                        'source': 'project',
                        'id': layer.pk,
                        'name': layer.name,
                        'signatories': [
                            {
                                'id': s.pk,
                                'employee_id': s.employee_id,
                                'employee_full_name': s.employee_full_name,
                            }
                            for s in layer.signatories.all()
                        ],
                    })

            engine_layers = engine.layers.order_by('layer_number').prefetch_related('signatories')
            for layer in engine_layers:
                display_number += 1
                effective_layers.append({
                    'display_layer_number': display_number,
                    'source': 'engine',
                    'id': layer.pk,
                    'name': layer.name,
                    'signatories': [
                        {
                            'id': s.pk,
                            'employee_id': s.employee_id,
                            'employee_full_name': s.employee_full_name,
                        }
                        for s in layer.signatories.all()
                    ],
                })

            return effective_layers
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError(f"ERP Signatory Engine with key: {engine_pk} not found.")
        except Exception:
            raise

    def get_erp_signatory_layer_detail(self, pk):
        """Get detailed information about a layer"""
        try:
            layer = ERPSignatoryLayer.objects.select_related(
                'engine', 'engine__company', 'engine__location'
            ).prefetch_related('signatories').get(pk=pk)
            
            serializer = ERPSignatoryLayerDetailsSerializer(layer)
            return serializer.data
        except ERPSignatoryLayer.DoesNotExist:
            raise ValidationError(f"{MODEL_NAME} with key: {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_erp_signatory_layer(self,payload):
        """Create a new layer for an engine"""
        try:
            engine = ERPSignatoryEngine.objects.get(pk=payload.get('engine'))
            payload['engine'] = engine.pk
            payload['layer_number'] = engine.get_highest_layer_number() + 1
            
            serializer = ERPSignatoryLayerCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Handle signatories if provided
            signatories = payload.get('signatories', [])
            if signatories:
                instance.add_signatories(*signatories)
            
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ERPSignatoryLayerDetailsSerializer(instance).data
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError(f"ERP Signatory Engine with key: {payload.get('engine')} not found.")
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_erp_signatory_layer(self, layer, payload):
        """Update an existing layer"""
        try:
            previous_data = ERPSignatoryLayerDetailsSerializer(layer).data
            
            serializer = ERPSignatoryLayerUpdateSerializer(layer, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Handle signatories if provided
            if 'signatories' in payload:
                instance.set_signatories(payload['signatories'])
            
            changed_data = ERPSignatoryLayerDetailsSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, f"{MODEL_NAME} updated successfully.", ERPSignatoryLayerDetailsSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_erp_signatory_layer(self, layer):
        """Delete a layer"""
        try:   
            higher_exists = ERPSignatoryLayer.objects.filter(
                engine = layer.engine,
                layer_number__gt = layer.layer_number
            ).exists()
            if higher_exists:
                raise ValidationError(
                    "Cannot delete this level — higher levels exist. Delete them first to maintain sequence."
                )
                   
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=layer
            )
            
            layer.delete()
            return True, f"{MODEL_NAME} deleted successfully."
        except Exception:
            raise

    @transaction.atomic
    def add_signatories_to_layer(self, layer, employee_pks):
        """Add signatories to a layer"""
        try:
            from snapshot.models import EmployeeModelSnapshot
            employees = EmployeeModelSnapshot.objects.filter(pk__in=employee_pks)
            
            if employees.count() != len(employee_pks):
                raise ValidationError("One or more employees not found.")
            
            layer.add_signatories(*employees)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=layer,
                changes={'signatories': {'old': 'N/A', 'new': f'Added {len(employee_pks)} signatory(ies)'}}
            )
            
            return True, "Signatories added successfully.", ERPSignatoryLayerDetailsSerializer(layer).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def remove_signatories_from_layer(self, layer, employee_pks):

        try:
            layer.signatories.remove(*employee_pks)
            
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=layer,
                changes={'signatories': {'old': 'N/A', 'new': f'Removed {len(employee_pks)} signatory(ies)'}}
            )
            
            return True, "Signatories removed successfully.", ERPSignatoryLayerDetailsSerializer(layer).data
        except Exception:
            raise

    def get_erp_signatory_layer_history(self, pk):
        try:
            layer = ERPSignatoryLayer.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(layer).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "pk": layer.pk,
                    "engine_name": str(layer.engine),
                    "layer_number": layer.layer_number,
                    "name": layer.name,
                    "total_changes": 0,
                    "message": f"No history available for this {MODEL_NAME}",
                    "history": []
                }
            
            formatted_history = []
            
            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": localtime(log_entry.timestamp).isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                
                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                if log_entry.action == 'CREATE':
                    entry["summary"] = f"{MODEL_NAME} created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = f"{MODEL_NAME} deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            response_data = {
                "pk": layer.pk,
                "engine_name": str(layer.engine),
                "layer_number": layer.layer_number,
                "name": layer.name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for {MODEL_NAME}")
            
            return response_data
        
        except ERPSignatoryLayer.DoesNotExist:
            logger.warning(f"{MODEL_NAME} with ID {pk} does not exist.")
            raise ValidationError(f"{MODEL_NAME} with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching {MODEL_NAME} history: {str(e)}", exc_info=True)
            raise