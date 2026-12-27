import logging
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from ..models import AssetFieldRequirement,AssetField,AssetSubCategory
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.db import DatabaseError
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from system_manager.utils.system_manager_utils import SystemManager


logger = logging.getLogger(__name__)

class AssetFieldRequirementUtils:
    """
    Business logic for AssetFieldRequirement CRUD + schema generation.

    The schema endpoint (/schema/) returns the full field visibility map for a
    category/sub-category pair — used by the frontend to render the dynamic
    asset form.
    """

    def __init__(self, request):
        self.request      = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
        
    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            return self.user_access_service_utils.get_scoped_company()
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    
    def get_requirement(self, pk):
        from ..serializers.asset_field_requirement_serializer import AssetFieldRequirementDetailsSerializer
        company_ids = {company.id for company in self.user_companies}
        try:
            instance = AssetFieldRequirement.objects.select_related(
                "category", "sub_category"
            ).get(pk=pk)
        except AssetFieldRequirement.DoesNotExist:
            raise ValidationError(f"Field requirement with id {pk} not found.")

        # Scope check
        if instance.category and instance.category.company_id not in company_ids:
            raise ValidationError(f"Field requirement with id {pk} not found.")
        if instance.sub_category and instance.sub_category.category.company_id not in company_ids:
            raise ValidationError(f"Field requirement with id {pk} not found.")

        return AssetFieldRequirementDetailsSerializer(instance).data
    
    def create_category_requirement(self,category_pk):
        from ..serializers.asset_field_requirement_serializer import AssetFieldRequirementCreateSerializer,AssetFieldRequirementDetailsSerializer
        with transaction.atomic():

            data = self.request.data.copy()
            data['category'] = category_pk

            if not data['company_id']:
                raise ValidationError("Company ID is required")

            SystemManager._check_user_company_permission(self.user_companies,data['company_id'])

            serializer = AssetFieldRequirementCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(
                f"FieldRequirement created: "
                f"cat={category_pk} "
                f"field={instance.field_name} req={instance.requirement}"
            )
            return AssetFieldRequirementDetailsSerializer(instance).data
    
    def create_sub_category_requirement(self,sub_category_pk):
        from ..serializers.asset_field_requirement_serializer import AssetFieldRequirementCreateSerializer,AssetFieldRequirementDetailsSerializer
        with transaction.atomic():

            data = self.request.data.copy()
            data['sub_category'] = sub_category_pk

            data['category'] = AssetSubCategory.objects.get(id=sub_category_pk).category.pk
            
            if not data['company_id']:
                raise ValidationError("Company ID is required")

            SystemManager._check_user_company_permission(self.user_companies,data['company_id'])
            
            serializer = AssetFieldRequirementCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()


            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(
                f"FieldRequirement created: "
                f"sub_cat={sub_category_pk} "
                f"field={instance.field_name} req={instance.requirement}"
            )
            return AssetFieldRequirementDetailsSerializer(instance).data
    
    def update_requirement(self, pk, category_pk=None, sub_category_pk=None):
        from ..serializers.asset_field_requirement_serializer import AssetFieldRequirementDetailsSerializer,AssetFieldRequirementUpdateSerializer
        with transaction.atomic():
            try:
                lookup = {"pk": pk}
                if sub_category_pk:
                    lookup["sub_category__pk"] = sub_category_pk
                elif category_pk:
                    lookup["category__pk"] = category_pk

                instance = AssetFieldRequirement.objects.select_related(
                    "category", "sub_category"
                ).get(**lookup)
            except AssetFieldRequirement.DoesNotExist:
                raise ValidationError(f"Field requirement with id {pk} not found.")

            old_data = AssetFieldRequirementDetailsSerializer(instance).data
            serializer = AssetFieldRequirementUpdateSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetFieldRequirementDetailsSerializer(updated).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"FieldRequirement {pk} updated to {updated.requirement}.")
            return AssetFieldRequirementDetailsSerializer(updated).data
    
    def delete_requirement(self, pk, category_pk=None, sub_category_pk=None):
        from ..serializers.asset_field_requirement_serializer import AssetFieldRequirementDetailsSerializer
        with transaction.atomic():
            try:
                lookup = {"pk": pk}
                if sub_category_pk:
                    lookup["sub_category__pk"] = sub_category_pk
                elif category_pk:
                    lookup["category__pk"] = category_pk

                instance = AssetFieldRequirement.objects.select_related(
                    "category", "sub_category"
                ).get(**lookup)
            except AssetFieldRequirement.DoesNotExist:
                raise ValidationError(f"Field requirement with id {pk} not found.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetFieldRequirementDetailsSerializer(instance).data
            )
            instance.delete()
            logger.info(f"FieldRequirement {pk} deleted.")
    
    def get_asset_field_requirement_history(self,pk):
        try:
            asset_field_requirement=AssetFieldRequirement.objects.get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(asset_field_requirement).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_field_requirement_id":str(asset_field_requirement.pk),
                    "total_changes":0,
                    "message":"No history available for this asset field requirement",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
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
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Asset Field Requirement created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Field Requirement deleted"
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
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "asset_field_requirement_id": asset_field_requirement.pk,
                "category":asset_field_requirement.category.name if asset_field_requirement.category else None,
                "sub_category":asset_field_requirement.sub_category.name if asset_field_requirement.sub_category else None,
                "field_name":asset_field_requirement.field_name,
                "requirement":asset_field_requirement.requirement,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Field Requirement")
            
            return response_data
        
        except AssetFieldRequirement.DoesNotExist:
            logger.warning(f"Asset Field Requirement with ID {pk} does not exist.")
            raise ValidationError(f"Asset Field Requirement with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Field Requirement history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Field Requirement history: {str(e)}", exc_info=True)
            raise

    @staticmethod
    def _validate_work_log_dependencies(field_name, requirement, category, sub_category, exclude_id=None):
        from ..models import FieldRequirementLevel
        if field_name != AssetField.REQUIRES_WORK_LOG:
            return

        if requirement != FieldRequirementLevel.REQUIRED:
            raise ValidationError({
                "requirement": "Work log must always be set to REQUIRED."
            })

        peers = {AssetField.REQUIRES_FUEL_LOG: None, AssetField.REQUIRES_METER_LOG: None}

        for peer in peers:
            if sub_category:
                qs = AssetFieldRequirement.objects.filter(
                    sub_category=sub_category,
                    field_name=peer,
                )
                if exclude_id:
                    qs = qs.exclude(pk=exclude_id)
                instance = qs.first()

                if instance is None:
                    # fall back to parent category
                    instance = AssetFieldRequirement.objects.filter(
                        category=sub_category.category,
                        sub_category__isnull=True,
                        field_name=peer,
                    ).first()
            elif category:
                qs = AssetFieldRequirement.objects.filter(
                    category=category,
                    sub_category__isnull=True,
                    field_name=peer,
                )
                if exclude_id:
                    qs = qs.exclude(pk=exclude_id)
                instance = qs.first()
            else:
                instance = None

            peers[peer] = instance

        label = lambda peer: peer.label if hasattr(peer, 'label') else str(peer)

        missing = [label(p) for p, inst in peers.items() if inst is None]
        not_required = [
            label(p) for p, inst in peers.items()
            if inst is not None and inst.requirement != FieldRequirementLevel.REQUIRED
        ]

        errors = []
        if missing:
            errors.append(
                f"Work log requires the following to also be configured: {', '.join(missing)}."
            )
        if not_required:
            errors.append(
                f"The following must be set to REQUIRED before enabling work log: {', '.join(not_required)}."
            )

        if errors:
            raise ValidationError({"field_name": " ".join(errors)})