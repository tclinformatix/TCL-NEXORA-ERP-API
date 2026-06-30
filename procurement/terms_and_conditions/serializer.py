from rest_framework import serializers
from .models import TermsandConditions
from snapshot.models import EmployeeModelSnapshot

class TermsandConditionsListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = TermsandConditions
        fields = ['id', 'company_name', 'title', 'is_active', 'created_at']


class TermsandConditionsDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    company_id = serializers.CharField(source='company.id',read_only=True)
    for_supplier = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    updated_by_name = serializers.CharField(source='updated_by.employee_full_name', read_only=True)

    class Meta:
        model = TermsandConditions
        fields = [
            'id', 'company_name', 'company_id','title', 'terms_and_conditions',
            'for_supplier', 'is_active',
            'created_at', 'created_by_name',
            'updated_at', 'updated_by_name',
        ]

    def get_for_supplier(self, obj):
        return [
            {'id': str(s.id), 'supplier_name': s.supplier_name}
            for s in obj.for_supplier.all()
        ]


class TermsandConditionsCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = TermsandConditions
        fields = ['company', 'title', 'terms_and_conditions', 'for_supplier', 'is_active']

    def create(self, validated_data):
        request = self.context.get('request')
        for_supplier = validated_data.pop('for_supplier', [])
        creator = EmployeeModelSnapshot.objects.get(employee_id=request.user.username)
        instance = TermsandConditions.objects.create(
            **validated_data,
            created_by=creator
        )
        instance.for_supplier.set(for_supplier)
        return instance


class TermsandConditionsUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = TermsandConditions
        fields = ['title', 'terms_and_conditions', 'for_supplier', 'is_active']

    def update(self, instance, validated_data):
        request = self.context.get('request')
        from django.utils import timezone
        for_supplier = validated_data.pop('for_supplier', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        updator = EmployeeModelSnapshot.objects.get(employee_id=request.user.username)
        instance.updated_by = updator
        instance.updated_at = timezone.now()
        instance.save()
        if for_supplier is not None:
            instance.for_supplier.set(for_supplier)
        return instance