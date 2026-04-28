from rest_framework import serializers
from ...models import AssetSubCategoryApprovalLevel
from snapshot.models import EmployeeModelSnapshot

class AssetSubCategoryApprovalLevelSignatorySerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeModelSnapshot
        fields = ['employee_id', 'employee_full_name', 'employee_department_name', 'employee_designation_title']

class AssetSubCategoryApprovalLevelListSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="sub_category.category.name",read_only=True)
    sub_category_name = serializers.CharField(source='sub_category.name', read_only=True)
    signatory_count   = serializers.SerializerMethodField()

    class Meta:
        model  = AssetSubCategoryApprovalLevel
        fields = ['id', 'sub_category', 'category_name','sub_category_name', 'level_number', 'name', 'signatory_count']

    def get_signatory_count(self, obj):
        return obj.signatories.count()
    

class AssetSubCategoryApprovalLevelDetailSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="sub_category.category.name",read_only=True)
    sub_category_name = serializers.CharField(source='sub_category.name', read_only=True)
    signatories       = AssetSubCategoryApprovalLevelSignatorySerializer(many=True, read_only=True)

    class Meta:
        model  = AssetSubCategoryApprovalLevel
        fields = ['id', 'sub_category', 'category_name','sub_category_name', 'level_number', 'name', 'signatories']

class AssetSubCategoryApprovalLevelCreateSerializer(serializers.ModelSerializer):
    signatory_employee_ids = serializers.ListField(
        child=serializers.CharField(), write_only=True,
        help_text="List of employee_id strings to assign as signatories."
    )

    class Meta:
        model  = AssetSubCategoryApprovalLevel
        fields = ['sub_category', 'level_number', 'name', 'signatory_employee_ids']

    def validate_signatory_employee_ids(self, value):
        if not value:
            raise serializers.ValidationError("At least one signatory is required.")
        existing = EmployeeModelSnapshot.objects.filter(employee_id__in=value).values_list('employee_id', flat=True)
        missing = set(value) - set(existing)
        if missing:
            raise serializers.ValidationError(f"Employees not found: {', '.join(missing)}")
        return value

    def validate(self, attrs):
        sub_category  = attrs.get('sub_category')
        level_number  = attrs.get('level_number')

        if level_number < 1:
            raise serializers.ValidationError("Level Number must be at least 1.")

        # enforce sequential — cannot skip levels
        existing_max = AssetSubCategoryApprovalLevel.objects.filter(
            sub_category=sub_category
        ).order_by('-level_number').values_list('level_number', flat=True).first()

        expected_next = (existing_max + 1) if existing_max else 1
        if level_number > expected_next:
            raise serializers.ValidationError(
                f"Level Number must be Sequential. Expected {expected_next}, got {level_number}."
            )

        employee_ids = attrs.get('signatory_employee_ids', [])
        already_assigned = (
            AssetSubCategoryApprovalLevel.objects
            .filter(sub_category=sub_category, signatories__employee_id__in=employee_ids)
            .values_list('signatories__employee_id', flat=True)
            .distinct()
        )
        if already_assigned:
            raise serializers.ValidationError(
                {'signatory_employee_ids': f"Employees already assigned to another level: {', '.join(already_assigned)}"}
            )

        return attrs

    def create(self, validated_data):
        employee_ids = validated_data.pop('signatory_employee_ids')
        instance     = AssetSubCategoryApprovalLevel.objects.create(**validated_data)
        signatories  = EmployeeModelSnapshot.objects.filter(employee_id__in=employee_ids)
        instance.signatories.set(signatories)
        return instance
    
class AssetSubCategoryApprovalLevelUpdateSerializer(serializers.ModelSerializer):
    signatory_employee_ids = serializers.ListField(
        child=serializers.CharField(), write_only=True, required=False,
        help_text="Replaces all current signatories with this list."
    )

    class Meta:
        model  = AssetSubCategoryApprovalLevel
        fields = ['name', 'signatory_employee_ids']

    def validate_signatory_employee_ids(self, value):
        if value is not None and len(value) == 0:
            raise serializers.ValidationError("At least one signatory is required.")
        if value:
            existing = EmployeeModelSnapshot.objects.filter(employee_id__in=value).values_list('employee_id', flat=True)
            missing  = set(value) - set(existing)
            if missing:
                raise serializers.ValidationError(f"Employees not found: {', '.join(missing)}")
        return value

    def validate(self, attrs):
        employee_ids = attrs.get('signatory_employee_ids')
        if employee_ids:
            already_assigned = (
                AssetSubCategoryApprovalLevel.objects
                .filter(sub_category=self.instance.sub_category, signatories__employee_id__in=employee_ids)
                .exclude(pk=self.instance.pk)
                .values_list('signatories__employee_id', flat=True)
                .distinct()
            )
            if already_assigned:
                raise serializers.ValidationError(
                    {'signatory_employee_ids': f"Employees already assigned to another level: {', '.join(already_assigned)}"}
                )
        return attrs

    def update(self, instance, validated_data):
        employee_ids = validated_data.pop('signatory_employee_ids', None)
        instance.name = validated_data.get('name', instance.name)
        instance.save(update_fields=['name'])
        if employee_ids is not None:
            signatories = EmployeeModelSnapshot.objects.filter(employee_id__in=employee_ids)
            instance.signatories.set(signatories)
        return instance