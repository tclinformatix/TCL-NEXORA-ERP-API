from django.contrib import admin
from .models import (
    AssetCategory, AssetSubCategory, AssetFieldRequirement,
    Asset, AssetStatusHistory, AssetCustodianHistory,
    AssetRequest,
    AssetAssignment, AssetReturnRequest,
    AssetMeterReading, AssetWorkLog, AssetFuelLog,
    AssetMaintenancePlan, AssetWorkOrder, AssetWorkOrderPart,
    AssetAccountingProfile, AssetGLLink,
    AssetSubCategoryApprovalLevel,
)
from system_manager.signatory_layer.models import ERPSignatoryApproval

# testing workflow for actions

class AssetSubCategoryInline(admin.TabularInline):
    model = AssetSubCategory
    extra = 0
    fields = ("name", "code_prefix", "description")
    readonly_fields = ("code_prefix",)


class AssetFieldRequirementInline(admin.TabularInline):
    model = AssetFieldRequirement
    extra = 0
    fields = ("field_name", "requirement", "sub_category")


@admin.register(AssetCategory)
class AssetCategoryAdmin(admin.ModelAdmin):
    list_display = ("code_prefix", "name", "company", "default_is_depreciable", "default_depreciation_method", "default_useful_life_months", "created_at")
    list_filter = ("company", "default_depreciation_method")
    search_fields = ("name", "code_prefix")
    readonly_fields = ("code_prefix", "created_at", "updated_at")
    inlines = [AssetSubCategoryInline, AssetFieldRequirementInline]
    fieldsets = (
        (None, {"fields": ("company", "name", "code_prefix", "description", "category_type")}),
        ("Depreciation Defaults", {
            "fields": ("default_is_depreciable", "default_depreciation_method", "default_useful_life_months", "default_residual_percent", "default_depreciation_rate", "default_convention")
        }),
        ("Timestamps", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(AssetSubCategory)
class AssetSubCategoryAdmin(admin.ModelAdmin):
    list_display = ("code_prefix", "name", "category", "created_at")
    list_filter = ("category",)
    search_fields = ("name", "code_prefix")
    readonly_fields = ("code_prefix", "created_at", "updated_at")


@admin.register(AssetFieldRequirement)
class AssetFieldRequirementAdmin(admin.ModelAdmin):
    list_display = ("field_name", "requirement", "category", "sub_category")
    list_filter = ("requirement", "category")
    search_fields = ("field_name",)


class AssetStatusHistoryInline(admin.TabularInline):
    model = AssetStatusHistory
    extra = 0
    readonly_fields = ("current_status", "created_at")
    can_delete = False


class AssetMeterReadingInline(admin.TabularInline):
    model = AssetMeterReading
    extra = 0
    readonly_fields = ("reading_at",)


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ("pk","asset_code", "name", "company", "category", "sub_category", "status", "purchase_cost", "created_at")
    list_filter = ("company", "category", "sub_category", "status")
    search_fields = ("asset_code", "name", "serial_no", "registration_no", "chassis_no")
    readonly_fields = ("asset_code", "created_at", "updated_at")
    inlines = [AssetStatusHistoryInline, AssetMeterReadingInline]
    fieldsets = (
        ("Identity", {
            "fields": ("company", "asset_code", "name", "category", "sub_category", "status")
        }),
        ("General Info", {
            "fields": ("brand", "model", "serial_no", "chassis_no", "engine_no", "year_of_manufacture"),
            "classes": ("collapse",),
        }),
        ("Vehicle", {
            "fields": ("registration_no", "registration_expiry"),
            "classes": ("collapse",),
        }),
        ("Location / Land", {
            "fields": ("address", "land_area", "land_area_unit", "gps_coordinates"),
            "classes": ("collapse",),
        }),
        ("IT Equipment", {
            "fields": ("ip_address", "mac_address", "hostname", "os_version"),
            "classes": ("collapse",),
        }),
        ("Machinery / Plant", {
            "fields": ("capacity", "capacity_unit"),
            "classes": ("collapse",),
        }),
        ("Financial", {
            "fields": ("purchase_date", "purchase_cost", "warranty_end_date"),
            "classes": ("collapse",),
        }),
        ("Insurance", {
            "fields": ("insurance_policy_no", "insurance_expiry", "insured_value"),
            "classes": ("collapse",),
        }),
        ("Logs", {
            "fields": ("requires_fuel_log", "requires_meter_log", "requires_work_log"),
            "classes": ("collapse",),
        }),
        ("Assignment", {
            "fields": ("current_location", "project", "custodian"),
            "classes": ("collapse",),
        }),
        ("Timestamps", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(AssetStatusHistory)
class AssetStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ("asset", "current_status", "created_at")
    list_filter = ("current_status",)
    search_fields = ("asset__asset_code", "asset__name")
    readonly_fields = ("asset", "current_status", "created_at")


@admin.register(AssetCustodianHistory)
class AssetCustodianHistoryAdmin(admin.ModelAdmin):
    list_display = ("asset", "custodian", "assigned_from", "assigned_to")
    search_fields = ("asset__asset_code", "asset__name")
    readonly_fields = ("assigned_from", "created_at")


@admin.register(AssetRequest)
class AssetRequestAdmin(admin.ModelAdmin):
    list_display = ("pk", "company", "requester", "sub_category", "request_type", "quantity", "status", "required_date", "created_at")
    list_filter = ("company", "request_type", "duration_type", "status")
    search_fields = ("requester__employee_full_name", "sub_category__name")
    readonly_fields = ("created_at", "updated_at")

    def delete_model(self, request, obj):
        ERPSignatoryApproval.objects.filter(
            task_object_id=obj.id
        ).delete()
        super().delete_model(request, obj)


    def delete_queryset(self, request, queryset):

        for obj in queryset:
            ERPSignatoryApproval.objects.filter(
                task_object_id=obj.id
            ).delete()

        super().delete_queryset(request, queryset)


class AssetReturnRequestInline(admin.TabularInline):
    model = AssetReturnRequest
    extra = 0
    readonly_fields = ("created_at", "updated_at")


@admin.register(AssetAssignment)
class AssetAssignmentAdmin(admin.ModelAdmin):
    list_display = ("id","asset", "operator", "location", "project", "status", "assigned_from", "assigned_to")
    list_filter = ("status",)
    search_fields = ("asset__asset_code", "asset__name")
    readonly_fields = ("assigned_from",)
    inlines = [AssetReturnRequestInline]


@admin.register(AssetReturnRequest)
class AssetReturnRequestAdmin(admin.ModelAdmin):
    list_display = ("assignment", "status", "created_at")
    list_filter = ("status",)
    readonly_fields = ("created_at", "updated_at")

    def delete_model(self, request, obj):
        ERPSignatoryApproval.objects.filter(
            task_object_id=obj.id
        ).delete()
        super().delete_model(request, obj)


    def delete_queryset(self, request, queryset):

        for obj in queryset:
            ERPSignatoryApproval.objects.filter(
                task_object_id=obj.id
            ).delete()

        super().delete_queryset(request, queryset)


@admin.register(AssetMeterReading)
class AssetMeterReadingAdmin(admin.ModelAdmin):
    list_display = ("id","asset", "meter_type", "reading_value", "source_note", "reading_at")
    list_filter = ("meter_type",)
    search_fields = ("asset__asset_code",)
    readonly_fields = ("reading_at", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("asset", "meter_type", "reading_value", "source_note")}),
        ("Timestamps", {"fields": ("reading_at", "created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(AssetWorkLog)
class AssetWorkLogAdmin(admin.ModelAdmin):
    list_display = ("id","asset", "work_date", "run_hours", "operator", "project", "cost_center", "asset_meter_reading", "asset_fuel_reading")
    list_filter = ("project", "cost_center")
    search_fields = ("asset__asset_code",)
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Work Log", {
            "fields": ("asset", "work_date", "asset_meter_reading", "asset_fuel_reading"),
        }),
        ("Time & Meter", {
            "fields": ("start_time", "end_time", "start_meter", "end_meter", "run_hours"),
            "classes": ("collapse",),
        }),
        ("Assignment", {
            "fields": ("project", "cost_center", "operator"),
            "classes": ("collapse",),
        }),
        ("Details", {
            "fields": ("work_description", "remarks"),
            "classes": ("collapse",),
        }),
        ("Timestamps", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(AssetFuelLog)
class AssetFuelLogAdmin(admin.ModelAdmin):
    list_display = ("id","asset", "fuel_date", "fuel_type", "quantity", "unit", "rate_per_unit", "total_cost", "supplier")
    list_filter = ("fuel_type", "unit")
    search_fields = ("asset__asset_code", "slip_no")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("asset", "fuel_date", "fuel_type", "quantity", "unit", "rate_per_unit", "total_cost")}),
        ("Details", {
            "fields": ("supplier", "slip_no", "notes"),
            "classes": ("collapse",),
        }),
        ("Timestamps", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(AssetMaintenancePlan)
class AssetMaintenancePlanAdmin(admin.ModelAdmin):
    list_display = ("asset", "name", "interval_days", "interval_hours", "last_service_date", "active")
    list_filter = ("active",)
    search_fields = ("asset__asset_code", "name")


class AssetWorkOrderPartInline(admin.TabularInline):
    model = AssetWorkOrderPart
    extra = 0


@admin.register(AssetWorkOrder)
class AssetWorkOrderAdmin(admin.ModelAdmin):
    list_display = ("wo_number", "asset", "maintenance_type", "status", "scheduled_date", "total_cost", "assigned_to")
    list_filter = ("maintenance_type", "status")
    search_fields = ("wo_number", "asset__asset_code")
    readonly_fields = ("wo_number", "total_cost", "created_at", "updated_at")
    inlines = [AssetWorkOrderPartInline]


@admin.register(AssetWorkOrderPart)
class AssetWorkOrderPartAdmin(admin.ModelAdmin):
    list_display = ("part_name", "part_number", "work_order", "quantity", "unit_cost", "total_cost", "supplier")
    search_fields = ("part_name", "part_number", "work_order__wo_number")
    readonly_fields = ("total_cost",)


@admin.register(AssetAccountingProfile)
class AssetAccountingProfileAdmin(admin.ModelAdmin):
    list_display = ("category", "is_active")
    list_filter = ("is_active",)
    search_fields = ("category__name",)


@admin.register(AssetGLLink)
class AssetGLLinkAdmin(admin.ModelAdmin):
    list_display = ("asset", "event_type", "event_display_name", "journal_entry", "posted_at")
    list_filter = ("event_type",)
    search_fields = ("asset__asset_code", "event_display_name")
    readonly_fields = ("posted_at",)


@admin.register(AssetSubCategoryApprovalLevel)
class AssetSubCategoryApprovalLevelAdmin(admin.ModelAdmin):
    list_display = ("sub_category", "level_number", "name")
    list_filter = ("sub_category",)
    filter_horizontal = ("signatories",)
