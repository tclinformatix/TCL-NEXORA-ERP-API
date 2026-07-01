from rest_framework import serializers
from ..models import (
    Asset,
    AssetFieldRequirement,
    AssetCustodianHistory,
    AssetStatusHistory,
    AssetAssignment,
    AssetStatus
)
from ..serializers.asset_custodian_history_serializer import AssetCustodianHistoryDetailsSerializer
from ..serializers.asset_status_history_serializer import AssetStatusHistoryDetailsSerializer
from django.utils import timezone

class AssetListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list / table views."""
    category_name = serializers.CharField(source="category.name", read_only=True)
    sub_category_name = serializers.CharField(source="sub_category.name",read_only=True)
    current_location = serializers.CharField(source="current_location.location_name",read_only=True)
    custodian = serializers.CharField(source="custodian.employee_full_name", read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = Asset
        fields = [
            "id", "asset_code", "name", "category", "category_name",
            "sub_category","sub_category_name",
            "status", "purchase_cost", "purchase_date",
            "current_location", "custodian",
            "can_delete"
        ]

    def get_can_delete(self,obj):
        if obj.status in [AssetStatus.IDLE,AssetStatus.DISPOSED]:
            return True
        return False

class AssetDetailsSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.company_name", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    asset_depreciation = serializers.SerializerMethodField()
    sub_category_name = serializers.CharField(source="sub_category.name", read_only=True, default=None)
    current_location_name = serializers.CharField(source="current_location.location_name", read_only=True, default=None)
    project_name = serializers.CharField(source="project.name", read_only=True, default=None)
    custodian_name = serializers.CharField(source="custodian.employee_full_name", read_only=True, default=None)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    land_area_unit_display = serializers.CharField(source="get_land_area_unit_display", read_only=True)

    field_requirements = serializers.SerializerMethodField()
    asset_custodian_history = serializers.SerializerMethodField()
    asset_status_history = serializers.SerializerMethodField()
    asset_assignment_history = serializers.SerializerMethodField()

    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = Asset
        fields = [
            # ── Core identity ────────────────────────────────────────────
            "id", "company", "company_name",
            "asset_code", "name",
            "category", "category_name",
            "sub_category", "sub_category_name",
            "status", "status_display",

            # Depreciation
            "asset_depreciation",

            # ── General identification ───────────────────────────────────
            "brand", "model", "serial_no",
            "year_of_manufacture",

            # ── Vehicle & Heavy Machinery ────────────────────────────────
            "chassis_no", "engine_no",
            "registration_no", "registration_expiry",

            # ── Location / Land / Building ───────────────────────────────
            "address", "land_area", "land_area_unit", "land_area_unit_display",
            "gps_coordinates",

            # ── IT Equipment ─────────────────────────────────────────────
            "ip_address", "mac_address", "hostname", "os_version",

            # ── Machinery / Plant ────────────────────────────────────────
            "capacity", "capacity_unit",

            # ── Financial ────────────────────────────────────────────────
            "purchase_date", "purchase_cost", "warranty_end_date",

            # ── Insurance ────────────────────────────────────────────────
            "insurance_policy_no", "insurance_expiry", "insured_value",

            # ── Assignment ───────────────────────────────────────────────
            "current_location", "current_location_name",
            "project", "project_name",
            "custodian", "custodian_name",
            
            # ── Logs ───────────────────────────────────────────────
            "requires_fuel_log","requires_meter_log",
            "requires_work_log",

            # ── Meta ─────────────────────────────────────────────────────
            "field_requirements",
            "created_at", "updated_at",

            #__History_____________________________________________________
            "asset_custodian_history",
            "asset_status_history",
            "asset_assignment_history",

            "can_edit","can_delete"
        ]
        read_only_fields = ["id", "asset_code", "company", "created_at", "updated_at"]

    def get_can_delete(self,obj):
        if obj.status in [AssetStatus.IDLE,AssetStatus.DISPOSED]:
            return True
        return False

    def get_can_edit(self,obj):
        if obj.status in [AssetStatus.DRAFT,AssetStatus.ACTIVE,AssetStatus.IDLE]:
            return True
        return False

    def get_field_requirements(self, obj):
        return AssetFieldRequirement.get_schema_for(obj.category, obj.sub_category)
    
    def get_asset_custodian_history(self,obj):
        return AssetCustodianHistoryDetailsSerializer(obj.asset_custodian_history.all().order_by('-created_at'),many=True).data
    
    def get_asset_status_history(self,obj):
        return AssetStatusHistoryDetailsSerializer(obj.asset_status_history.all().order_by('-created_at'),many=True).data
    
    def get_asset_depreciation(self,obj):
        return {
            'is_depreciable':obj.category.default_is_depreciable,
            'depreciation_method':obj.category.get_default_depreciation_method_display(),
            'useful_life_months':obj.category.default_useful_life_months,
            'residual_percent':obj.category.default_residual_percent,
            'depreciation_rate':obj.category.default_depreciation_rate,
            'convention':obj.category.default_convention
        }
    
    def get_asset_assignment_history(self,obj):
        assignments = AssetAssignment.objects.filter(asset=obj).order_by('-created_at')
        result = []
        for assignment in assignments:
            result.append({
                'id':assignment.pk,
                'assigned_from':assignment.assigned_from,
                'assigned_to':assignment.assigned_to,
                'status':assignment.get_status_display(),
                'location':assignment.location.location_name if assignment.location else None,
                'project':assignment.project.project_name if assignment.project else None,
                'operator':assignment.operator.employee_full_name if assignment.operator else None,
                'notes':assignment.notes,
                'condition':assignment.condition
            })
        return result
        
class AssetCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Asset
        fields = [
            # ── Core (company & asset_code are auto-set) ─────────────────
            "name", "category", "sub_category", "status",

            # ── General identification ───────────────────────────────────
            "brand", "model", "serial_no", "year_of_manufacture",

            # ── Vehicle & Heavy Machinery ────────────────────────────────
            "chassis_no", "engine_no",
            "registration_no", "registration_expiry",

            # ── Location / Land / Building ───────────────────────────────
            "address", "land_area", "land_area_unit", "gps_coordinates",

            # ── IT Equipment ─────────────────────────────────────────────
            "ip_address", "mac_address", "hostname", "os_version",

            # ── Machinery / Plant ────────────────────────────────────────
            "capacity", "capacity_unit",

            # ── Financial ────────────────────────────────────────────────
            "purchase_date", "purchase_cost", "warranty_end_date",

            # ── Insurance ────────────────────────────────────────────────
            "insurance_policy_no", "insurance_expiry", "insured_value",

            # ── Assignment ───────────────────────────────────────────────
            "current_location", "project", "custodian",

            # ── Logs ───────────────────────────────────────────────
            "requires_fuel_log","requires_meter_log",
            "requires_work_log"
        ]

    def validate_current_location(self,location):
        if not location:
            raise serializers.ValidationError("Current Location is required")
        return location
    
    # def validate_project(self,project):
    #     if not project:
    #         raise serializers.ValidationError("Project is required")
    #     return project
    
    def validate_custodian(self,custodian):
        if not custodian:
            raise serializers.ValidationError("Custodian is required")
        return custodian


    def validate_sub_category(self, sub_category):
        """Ensure the sub_category belongs to the chosen category."""
        category = self.initial_data.get("category")

        if not sub_category:
            raise serializers.ValidationError("Sub Category is required")
        
        if sub_category and category and str(sub_category.category_id) != str(category):
            raise serializers.ValidationError(
                "Sub-category does not belong to the selected category."
            )
        return sub_category

    def validate(self, attrs):
        requires_fuel_log = attrs.get("requires_fuel_log")
        requires_meter_log = attrs.get("requires_meter_log")
        requires_work_log = attrs.get("requires_work_log")

        if requires_work_log and not (requires_fuel_log and requires_meter_log):
            raise serializers.ValidationError(
                {"requires_work_log": "Work log requires both fuel log and meter log to be enabled."}
            )

        return attrs

    def create(self, validated_data):
        asset = super().create(validated_data)
        AssetStatusHistory.objects.create(
            asset = asset,
            current_status = asset.status
        )
        if asset.custodian:
            AssetCustodianHistory.objects.create(
                asset = asset,
                custodian = asset.custodian
            )
        return asset

class AssetUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = Asset
        fields = [
            # ── Core (only name is editable) ─────────────────────────────
            "name","status",

            # ── General identification ───────────────────────────────────
            "brand", "model", "serial_no", "year_of_manufacture",

            # ── Vehicle & Heavy Machinery ────────────────────────────────
            "chassis_no", "engine_no",
            "registration_no", "registration_expiry",

            # ── Location / Land / Building ───────────────────────────────
            "address", "land_area", "land_area_unit", "gps_coordinates",

            # ── IT Equipment ─────────────────────────────────────────────
            "ip_address", "mac_address", "hostname", "os_version",

            # ── Machinery / Plant ────────────────────────────────────────
            "capacity", "capacity_unit",

            # ── Financial ────────────────────────────────────────────────
            "purchase_date", "purchase_cost", "warranty_end_date",

            # ── Insurance ────────────────────────────────────────────────
            "insurance_policy_no", "insurance_expiry", "insured_value",

            # ── Assignment ───────────────────────────────────────────────
            "current_location", "project", "custodian",

            # ── Logs ───────────────────────────────────────────────
            "requires_fuel_log","requires_meter_log",
            "requires_work_log"
        ]

    def validate_current_location(self,location):
        if not location:
            raise serializers.ValidationError("Current Location is required")
        return location
    
    # def validate_project(self,project):
    #     if not project:
    #         raise serializers.ValidationError("Project is required")
    #     return project
    
    def validate_custodian(self,custodian):
        if not custodian:
            raise serializers.ValidationError("Custodian is required")
        return custodian

    def validate(self, attrs):
        instance = self.instance
        requires_fuel_log  = attrs.get("requires_fuel_log",  instance.requires_fuel_log)
        requires_meter_log = attrs.get("requires_meter_log", instance.requires_meter_log)
        requires_work_log  = attrs.get("requires_work_log",  instance.requires_work_log)

        if requires_work_log and not (requires_fuel_log and requires_meter_log):
            raise serializers.ValidationError(
                {"requires_work_log": "Work log requires both fuel log and meter log to be enabled."}
            )

        return attrs

    def update(self, instance, validated_data):

        old_custodian_id = Asset.objects.filter(pk=instance.pk).values_list('custodian_id', flat=True).first()
        asset = super().update(instance, validated_data)
        new_custodian = asset.custodian

        if old_custodian_id != asset.custodian_id:
            AssetCustodianHistory.objects.filter(
                asset=asset,
                assigned_to__isnull=True,
            ).update(assigned_to=timezone.now().date())

            if new_custodian:
                AssetCustodianHistory.objects.create(
                    asset=asset,
                    custodian=new_custodian,
                )

        return asset