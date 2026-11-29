from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from audit.mixins import AuditLogMixin
from ..models import (
    Asset, AssetCategory, AssetSubCategory,
    AssetAssignment, AssetStatus,
    LandAreaUnit, AssetStatusHistory,
    MeterType
)
from ..serializer import AssetAssignmentSerializer
from ..serializers.asset_category_serializer import AssetCategoryListSerializer
from ..serializers.asset_sub_category_serializer import AssetSubCategoryDetailSerializer
from ..serializers.asset_serializer import (AssetDetailsSerializer,AssetCreateSerializer,
                                            AssetUpdateSerializer,AssetListSerializer)
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot,EmployeeModelSnapshot
from snapshot.serializers import (CompanyModelSnapshotListSerializer,LocationModelSnapshotListSerializer,
                                  EmployeeModelSnapshotListSerializer)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from project_management.models import Project
from system_manager.utils.pagination_utils import Pagination
from django.utils.dateparse import parse_date
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError 

logger = logging.getLogger(__name__)


class AssetUtils:
    """Business logic for Asset CRUD, status transitions, and assignments."""

    def __init__(self, request):
        self.request      = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_location,self.user_locations = self.user_access_service_utils.get_user_location()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
        
    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def _get_queryset(self, company):
        return (
            Asset.objects
            .filter(company=company)
            .select_related("category", "sub_category", "company", "current_location", "custodian", "project")
        )

    def _get_category(self, category_id, company_id):
        try:
            return AssetCategory.objects.get(pk=category_id, company__id=company_id)
        except AssetCategory.DoesNotExist:
            raise ValidationError(f"Asset category with id {category_id} not found for this company.")

    def _get_sub_category(self, sub_category_id, category_id):
        try:
            return AssetSubCategory.objects.get(pk=sub_category_id, category__id=category_id)
        except AssetSubCategory.DoesNotExist:
            raise ValidationError(
                f"Asset sub-category with id {sub_category_id} not found under category with id'{category_id}'."
            )
        
    def _get_location(self,location_id):
        try:
            return LocationModelSnapshot.objects.get(pk=location_id)
        except LocationModelSnapshot.DoesNotExist:
            raise ValidationError(f"Location not found with id: {location_id}")
        
    def _get_custodian(self,employee_id):
        try:
            return EmployeeModelSnapshot.objects.get(employee_id=employee_id)
        except EmployeeModelSnapshot.DoesNotExist:
            raise ValidationError(f"Custodian not found with id: {employee_id}")
        
    def _get_project(self,project_code):
        try:
            return Project.objects.get(pk=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project not found with project code: {project_code}")
        
    def utility_informations(self):
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        category_id = builder.param('category_id')
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_choices('land_area_units', LandAreaUnit.choices)
            builder.add_choices('asset_status', AssetStatus.choices)
            builder.add_choices('meter_type', MeterType.choices)
        if builder.wants('asset_categories'):
            builder.add_page('asset_categories', AssetCategory.objects.filter(company__id=builder.require_company()).order_by('-created_at'),
                             lambda objs: AssetCategoryListSerializer(objs, many=True).data, ['name', 'code_prefix'])
        if builder.wants('locations'):
            builder.add_page('locations', LocationModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            reference_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('location_name'),
                             lambda objs: LocationModelSnapshotListSerializer(objs, many=True).data, ['location_name'])
        if builder.wants('projects'):
            builder.add_page('projects', Project.objects.filter(project_type__company__id=builder.require_company(),
                                project_location__in=self.user_locations).order_by('-created_at'),
                             lambda objs: [{'code': p.project_code, 'name': p.project_name} for p in objs],
                             ['project_code', 'project_name'], search_param='project_search')
        if builder.wants('employees'):
            builder.add_page('employees', EmployeeModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            employee_status='Active',
            working_location_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('employee_full_name'),
                             lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data, ['employee_id', 'employee_full_name'],
                             search_param='employee_search')
        if builder.wants('asset_sub_categories') and category_id:
            builder.add_page('asset_sub_categories', AssetSubCategory.objects.filter(category__id=category_id, category__company__id=builder.require_company()).order_by('-created_at'),
                             lambda objs: AssetSubCategoryDetailSerializer(objs, many=True).data, ['name'])
        return builder.build()

    def _get_employee(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            employee_list = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                                 employee_status='Active',
                                                                 working_location_id=self.fetch_user_location_ids())
            return EmployeeModelSnapshotListSerializer(employee_list,many=True).data
        except Exception:
            raise
    
    def _get_projects(self,company_id):
        try:
            data = []
            projects = Project.objects.filter(project_type__company__id=company_id,
                                              project_location__in=self.user_locations).order_by('-created_at')
            for item in projects:
                data.append({
                    'code':item.project_code,
                    'name':item.project_name,
                })
            return data
        except Exception:
            raise

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def _get_locations(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            locations = LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             reference_id__in=self.fetch_user_location_ids())
            return LocationModelSnapshotListSerializer(locations,many=True).data
        except Exception:
            raise

    def _get_asset_categories(self,company_id):
        try:
            categories = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
            return AssetCategoryListSerializer(categories,many=True).data
        except Exception:
            raise
    
    def _get_asset_sub_categories(self,company_id,category_id):
        try:
            sub_categories = AssetSubCategory.objects.filter(category__id=category_id,category__company__id=company_id).order_by('-created_at')
            return AssetSubCategoryDetailSerializer(sub_categories,many=True).data
        except Exception:
            raise
    
    def list_assets(self,company_pk):
        status = self.request.query_params.get("status")
        category_id = self.request.query_params.get("category_id")
        sub_category_id = self.request.query_params.get("sub_category_id")
        search = self.request.query_params.get('search')
        current_location_id = self.request.query_params.get('current_location_id')
        project_code = self.request.query_params.get('project_code')
        custodian_employee_id = self.request.query_params.get('custodian_employee_id')
        purchase_start_date = self.request.query_params.get('purchase_start_date')
        purchase_end_date = self.request.query_params.get('purchase_end_date')

        SystemManager._check_user_company_permission(self.user_companies,company_pk)

        qs = Asset.objects.filter(company__id=company_pk,
                                  current_location__in=self.user_locations).order_by('-created_at')

        if status:
            qs = qs.filter(status=status)
        if category_id:
            qs = qs.filter(category__id=category_id)
        if sub_category_id:
            qs = qs.filter(sub_category__id=sub_category_id)
        if current_location_id:
            qs = qs.filter(current_location__id=current_location_id)
        if project_code:
            qs = qs.filter(project__project_code=project_code)
        if custodian_employee_id:
            qs = qs.filter(custodian__employee_id=custodian_employee_id)
        if purchase_start_date:
            start_date = parse_date(purchase_start_date)
            if not start_date:
                raise ValidationError("Invalid purchase_start_date")
            qs = qs.filter(purchase_date__gte=purchase_start_date)
        if purchase_end_date:
            end_date = parse_date(purchase_end_date)
            if not end_date:
                raise ValidationError("Invalid purchase_end_date")
            qs = qs.filter(purchase_date__lte=purchase_end_date)
        if search:
            qs = qs.filter(Q(status__icontains=search)|
                           Q(category__name__icontains=search)|
                           Q(sub_category__name__icontains=search)|
                           Q(asset_code__icontains=search)|
                           Q(name__icontains=search)|
                           Q(current_location__location_name__icontains=search)|
                           Q(project__project_code__icontains=search)|
                           Q(custodian__employee_full_name__icontains=search))
            
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = AssetListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data

    def get_asset(self, pk):
        try:
            instance = SystemManager.validate_user_access(Asset,pk,self.user_companies)
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset with id {pk} not found.")
        return AssetDetailsSerializer(instance).data

    def create_asset(self):
        with transaction.atomic():
            data = self.request.data.copy()
            SystemManager._check_user_company_permission(self.user_companies, data['company'])

            if not data.get('category'):
                raise ValidationError("Category is required")
            if not data.get('sub_category'):
                raise ValidationError("Sub Category is required")

            # ── Resolve related objects ───────────────────────────────────
            company = CompanyModelSnapShot.objects.get(id=data['company'])
            category = self._get_category(category_id=data['category'], company_id=data['company'])
            sub_category = self._get_sub_category(sub_category_id=data['sub_category'], category_id=data['category'])
            asset_code = Asset.generate_code(category, sub_category)

            current_location = None
            project = None
            custodian = None
            if 'current_location' in data:
                current_location = self._get_location(data['current_location'])
            if 'project' in data:
                project = self._get_project(data['project'])
            if 'custodian' in data:
                custodian = self._get_custodian(data['custodian'])

            # ── Field-requirement validation (transient instance) ─────────
            model_field_names = {f.name for f in Asset._meta.get_fields()}
            explicit_fields = {"company", "category", "sub_category", "asset_code", "current_location", "project", "custodian"}
            asset_kwargs = {
                k: v for k, v in data.items()
                if k in model_field_names and k not in explicit_fields
            }
            instance = Asset(
                **asset_kwargs,
                company=company,
                category=category,
                sub_category=sub_category,
                asset_code=asset_code,
                current_location = current_location if current_location else None,
                project = project if project else None,
                custodian = custodian if custodian else None
            )
            errors = instance.validate_field_requirements()
            if errors:
                raise ValidationError(errors)

            # ── Serialize with PKs, save with instances ───────────────────
            serializer = AssetCreateSerializer(data=data)   # data still has PKs
            serializer.is_valid(raise_exception=True)
            saved = serializer.save(
                company=company,
                asset_code=asset_code,
                current_location=current_location,
                project=project,
                custodian=custodian,
            )

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=saved)
            logger.info(f"Asset '{saved.asset_code}' created for company {saved.company.pk}")
            return AssetDetailsSerializer(saved).data
        
    def update_asset(self, pk):
        with transaction.atomic():
            try:
                instance = Asset.objects.get(pk=pk)
            except Asset.DoesNotExist:
                raise ValidationError(f"Asset with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.company.id)

            if Asset.status not in [AssetStatus.DRAFT, AssetStatus.ACTIVE,AssetStatus.IDLE]:
                raise ValidationError("Asset must be in Draft, Active or Idle status to edit.")

            data = self.request.data.copy()

            # ── Prevent changing protected fields ─────────────────────────
            for field in ("category", "sub_category", "asset_code", "company"):
                data.pop(field, None)

            old_data = AssetDetailsSerializer(instance).data

            serializer = AssetUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)

            # ── Validate field requirements on the would-be state ─────────
            for attr, value in serializer.validated_data.items():
                setattr(instance, attr, value)
            errors = instance.validate_field_requirements()
            if errors:
                raise ValidationError(errors)

            updated = serializer.save()

            new_data = AssetDetailsSerializer(updated).data
            changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Asset {pk} updated.")
            return new_data

    
    def delete_asset(self, pk):
        with transaction.atomic():
            try:
                instance = Asset.objects.get(pk=pk)
            except Asset.DoesNotExist:
                raise ValidationError(f"Asset with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.company.id)

            if instance.status == AssetStatus.ACTIVE:
                raise ValidationError("Cannot delete an active asset. Dispose or idle it first.")
            if instance.gl_links.exists():
                raise ValidationError("Cannot delete this asset — it has accounting entries. Dispose it instead.")

            self.audit_logger.log_action(
                request=self.request, action="DELETE",
                instance=instance, changes=AssetDetailsSerializer(instance).data
            )
            instance.delete()
            logger.info(f"Asset {pk} deleted.")

    def get_asset_history(self,pk):
        try:
            asset = SystemManager.validate_user_access(Asset,pk,self.user_companies)
            
            history_queryset = CRUDLog.objects.for_object(asset).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_id":str(asset.pk),
                    "total_changes":0,
                    "message":"No history available for this asset",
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
                    entry["summary"] = "Asset created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset deleted"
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
                "asset_id":asset.pk,
                "asset_code":asset.asset_code,
                "asset_status":asset.status,
                "asset_name":asset.name,
                "asset_category":asset.category.name,
                "asset_subcategory":asset.sub_category.name,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset")
            
            return response_data
        
        except Asset.DoesNotExist:
            logger.warning(f"Asset with ID {pk} does not exist.")
            raise ValidationError(f"Asset with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset history: {str(e)}", exc_info=True)
            raise
    
    # ------------------------------------------------------------------
    # Status transition
    # ------------------------------------------------------------------

    _VALID_TRANSITIONS = {
        AssetStatus.DRAFT:            [AssetStatus.ACTIVE],
        AssetStatus.ACTIVE:           [AssetStatus.IDLE, AssetStatus.BREAKDOWN, AssetStatus.UNDER_MAINTENANCE, AssetStatus.DISPOSED, AssetStatus.SOLD, AssetStatus.LOST],
        AssetStatus.ASSIGNED:         [],
        AssetStatus.IDLE:             [AssetStatus.ACTIVE, AssetStatus.UNDER_MAINTENANCE, AssetStatus.DISPOSED, AssetStatus.SOLD],
        AssetStatus.BREAKDOWN:        [AssetStatus.UNDER_MAINTENANCE, AssetStatus.ACTIVE],
        AssetStatus.UNDER_MAINTENANCE:[AssetStatus.ACTIVE, AssetStatus.IDLE],
        AssetStatus.DISPOSED:         [],
        AssetStatus.SOLD:             [],
        AssetStatus.LOST:             [],
    }
    
    def change_status(self, pk):
        with transaction.atomic():
            instance = SystemManager.validate_user_access(Asset,pk,self.user_companies)
            new_status = self.request.data.get("status")
            if not new_status:
                raise ValidationError("status is required.")
            if new_status not in AssetStatus.values:
                raise ValidationError(f"Invalid status '{new_status}'.")

            allowed = self._VALID_TRANSITIONS.get(instance.status, [])
            readable = ", ".join(
                AssetStatus(choice).label for choice in allowed
            )
            if new_status == 'ASSIGNED':
                raise ValidationError("Cannot change asset status to Assigned here.")
            if new_status not in allowed:
                raise ValidationError(
                    f"Cannot transition from '{instance.get_status_display()}' to '{new_status.capitalize()}'. "
                    f"Allowed: {readable or 'none'}."
                )

            old_status      = instance.status
            instance.status = new_status
            instance.save(update_fields=["status"])

            AssetStatusHistory.objects.create(
                asset=instance,
                current_status = new_status
            )

            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=instance,
                changes={"status": {"old": old_status, "new": new_status}}
            )
            logger.info(f"Asset {pk} status: {old_status} → {new_status}")
            return AssetDetailsSerializer(instance).data
    
    def assign_asset(self, pk):
        with transaction.atomic():
            from django.utils import timezone
            company = self._get_user_company()
            try:
                instance = self._get_queryset(company).get(pk=pk)
            except Asset.DoesNotExist:
                raise ValidationError(f"Asset with id {pk} not found.")

            # Close existing open assignment
            AssetAssignment.objects.filter(
                asset=instance, assigned_to__isnull=True
            ).update(assigned_to=timezone.now().date())

            data = self.request.data.copy()
            data["asset"] = instance.id

            serializer = AssetAssignmentSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            assignment = serializer.save()

            # Mirror onto asset for quick access
            update_fields = []
            if data.get("location"):
                instance.current_location_id = data["location"]
                update_fields.append("current_location")
            if data.get("project"):
                instance.project_id = data["project"]
                update_fields.append("project")
            if data.get("operator"):
                instance.custodian_id = data["operator"]
                update_fields.append("custodian")
            if update_fields:
                instance.save(update_fields=update_fields)

            logger.info(f"Asset {pk} assigned. Assignment id={assignment.id}")
            return AssetAssignmentSerializer(assignment).data
    
    def list_assignments(self, pk):
        company = self._get_user_company()
        try:
            instance = self._get_queryset(company).get(pk=pk)
        except Asset.DoesNotExist:
            raise ValidationError(f"Asset with id {pk} not found.")

        assignments = AssetAssignment.objects.filter(asset=instance).order_by("-assigned_from")
        return AssetAssignmentSerializer(assignments, many=True).data