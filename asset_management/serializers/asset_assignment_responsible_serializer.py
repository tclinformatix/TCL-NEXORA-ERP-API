from rest_framework import serializers
from ..models import AssetAssignmentResponsible
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot
from snapshot.serializers import EmployeeModelSnapshotListSerializer,CompanyModelSnapshotListSerializer


class AssetAssignmentResponsibleListSerializer(serializers.ModelSerializer):
    category_name     = serializers.CharField(source='sub_category.category.name', read_only=True)
    sub_category_name = serializers.CharField(source='sub_category.name', read_only=True)
    employee          = EmployeeModelSnapshotListSerializer(read_only=True)

    class Meta:
        model  = AssetAssignmentResponsible
        fields = ['id', 'sub_category', 'category_name', 'sub_category_name', 'employee']


class AssetAssignmentResponsibleDetailSerializer(serializers.ModelSerializer):
    category_name     = serializers.CharField(source='sub_category.category.name', read_only=True)
    sub_category_name = serializers.CharField(source='sub_category.name', read_only=True)
    employee          = EmployeeModelSnapshotListSerializer(read_only=True)
    company_information = serializers.SerializerMethodField()

    class Meta:
        model  = AssetAssignmentResponsible
        fields = ['id', 'sub_category', 'category_name', 'sub_category_name', 'employee','company_information']

    def get_company_information(self,obj):
        company = CompanyModelSnapShot.objects.get(reference_id=obj.employee.company_reference_id)
        return CompanyModelSnapshotListSerializer(company).data


class AssetAssignmentResponsibleCreateSerializer(serializers.ModelSerializer):
    employee_id = serializers.CharField(write_only=True)

    class Meta:
        model  = AssetAssignmentResponsible
        fields = ['sub_category', 'employee_id']

    def validate(self, attrs):
        sub_category = attrs.get('sub_category')
        employee_id  = attrs.get('employee_id')

        try:
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee_id)
        except EmployeeModelSnapshot.DoesNotExist:
            raise serializers.ValidationError({'employee_id': f"Employee '{employee_id}' not found."})

        if AssetAssignmentResponsible.objects.filter(sub_category=sub_category, employee=employee).exists():
            raise serializers.ValidationError(
                f"Employee '{employee.employee_full_name}' is already a responsible for this sub category."
            )

        attrs['employee'] = employee
        return attrs

    def create(self, validated_data):
        validated_data.pop('employee_id')
        return AssetAssignmentResponsible.objects.create(**validated_data)


class AssetAssignmentResponsibleUpdateSerializer(serializers.ModelSerializer):
    employee_id = serializers.CharField(write_only=True)

    class Meta:
        model  = AssetAssignmentResponsible
        fields = ['employee_id']

    def validate(self, attrs):
        employee_id = attrs.get('employee_id')

        try:
            employee = EmployeeModelSnapshot.objects.get(employee_id=employee_id)
        except EmployeeModelSnapshot.DoesNotExist:
            raise serializers.ValidationError({'employee_id': f"Employee '{employee_id}' not found."})

        if AssetAssignmentResponsible.objects.filter(
            sub_category=self.instance.sub_category, employee=employee
        ).exclude(pk=self.instance.pk).exists():
            raise serializers.ValidationError(
                f"Employee '{employee.employee_full_name}' is already a responsible for this sub category."
            )

        attrs['employee'] = employee
        return attrs

    def update(self, instance, validated_data):
        validated_data.pop('employee_id')
        instance.employee = validated_data['employee']
        instance.save(update_fields=['employee'])
        return instance
