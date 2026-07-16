"""Serializers for Phase 11 subcontract packages, BOQ lines, and work orders."""

from django.utils import timezone
from rest_framework import serializers

from ..models import (
    SubcontractPackage, SubcontractBOQLine, WorkOrder, MaterialIssueToSubcontractor,
)


class SubcontractBOQLineSerializer(serializers.ModelSerializer):
    margin = serializers.SerializerMethodField()
    unit = serializers.SerializerMethodField()
    boq_line = serializers.SerializerMethodField()

    class Meta:
        model = SubcontractBOQLine
        fields = ['id', 'package', 'boq_line', 'description', 'quantity', 'sub_rate',
                  'client_rate', 'amount', 'unit', 'margin', 'created_at']
        read_only_fields = ['package', 'created_at']

    def get_boq_line(self,obj):
        if obj.boq_line:
            return {
                'id':obj.boq_line.id,
                'code':obj.boq_line.code,
                'item_name':obj.boq_line.item_name,
                'unit':obj.boq_line.unit.name,
                'unit_symbol':obj.boq_line.unit.symbol
            }
        return {}

    def get_unit(self,obj):
        if obj.unit:
            return {
                'id':obj.unit.pk,
                'name':obj.unit.name,
                'symbol':obj.unit.symbol
            }
        return {}

    def get_margin(self, obj):
        return str((obj.client_rate or 0) - (obj.sub_rate or 0))


class SubcontractBOQLineWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubcontractBOQLine
        fields = ['boq_line', 'description', 'quantity', 'sub_rate', 'client_rate', 'amount', 'unit']


class SubcontractPackageListSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    execution_mode_display = serializers.CharField(source='get_execution_mode_display', read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = SubcontractPackage
        fields = ['id', 'company', 'project', 'project_code', 'execution_mode', 'execution_mode_display',
                  'subcontractor', 'package_no', 'title', 'package_value', 'status', 'status_display',
                  'can_delete',
                  'is_back_to_back', 'created_at']
        
    def get_can_delete(self,obj):
        if obj.status == 'draft':
            return True
        return False


class SubcontractPackageDetailSerializer(SubcontractPackageListSerializer):
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_award = serializers.SerializerMethodField()
    subcontractor = serializers.SerializerMethodField()

    class Meta(SubcontractPackageListSerializer.Meta):
        fields = SubcontractPackageListSerializer.Meta.fields + [
            'currency', 'retention_pct', 'advance_pct', 'advance_recovery_pct',
            'can_edit','can_delete','can_award','subcontractor',
            'awarded_at', 'updated_at'
        ]

    def get_subcontractor(self,obj):
        if obj.subcontractor:
            return {
                'id':obj.subcontractor.id,
                'code':obj.subcontractor.vendor_code,
                'supplier_name':obj.subcontractor.supplier_name
            }
        return {}

    def get_can_award(self,obj):
        if obj.status == 'draft':
            return True
        return False
    
    def get_can_edit(self,obj):
        if obj.status == 'draft':
            return True
        return False
    
    def get_can_delete(self,obj):
        if obj.status == 'draft':
            return True
        return False


class SubcontractPackageWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubcontractPackage
        fields = ['company', 'project', 'execution_mode', 'subcontractor', 'package_no', 'title',
                  'package_value', 'currency', 'retention_pct', 'advance_pct', 'advance_recovery_pct',
                  'is_back_to_back']


class WorkOrderListSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_issue = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = WorkOrder
        fields = ['id', 'company', 'project', 'project_code', 'package', 'issued_to_type',
                  'subcontractor', 'team', 'wo_no', 'value', 'status', 'status_display',
                  'can_issue','can_edit',
                  'start_date', 'due_date', 'created_at']
    
    def get_can_issue(self,obj):
        if obj.status == 'draft':
            return True
        return False
    
    def get_can_edit(self,obj):
        if obj.status == 'draft':
            return True
        return False


class WorkOrderDetailSerializer(WorkOrderListSerializer):
    class Meta(WorkOrderListSerializer.Meta):
        fields = WorkOrderListSerializer.Meta.fields + ['scope_description', 'schedule_task', 'issued_by', 'updated_at']


class WorkOrderWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkOrder
        fields = ['company', 'project', 'package', 'issued_to_type', 'subcontractor', 'team',
                  'wo_no', 'scope_description', 'schedule_task', 'start_date', 'due_date', 'value']

    def validate_start_date(self, value):
        if value <= timezone.localdate():
            raise serializers.ValidationError('Start date must be greater than today.')
        return value

    def validate(self, attrs):
        start_date = attrs.get('start_date', getattr(self.instance, 'start_date', None))
        due_date = attrs.get('due_date', getattr(self.instance, 'due_date', None))
        if start_date and due_date and due_date < start_date:
            raise serializers.ValidationError({'due_date': 'Due date must be on or after the start date.'})
        return attrs


class MaterialIssueToSubcontractorSerializer(serializers.ModelSerializer):
    outstanding_recovery = serializers.SerializerMethodField()
    package = serializers.SerializerMethodField()
    work_order = serializers.SerializerMethodField()
    subcontractor = serializers.SerializerMethodField()

    class Meta:
        model = MaterialIssueToSubcontractor
        fields = ['id', 'company', 'package', 'work_order', 'subcontractor', 'material_issue_ref',
                  'item_ref', 'issued_qty', 'issue_value', 'recovered_value', 'outstanding_recovery',
                  'issue_date', 'created_at']
        read_only_fields = ['recovered_value', 'created_at']

    def get_work_order(self,obj):
        if obj.work_order:
            return {
                'id':obj.work_order.pk,
                'wo_no':obj.work_order.wo_no
            }
        return {}
    
    def get_subcontractor(self,obj):
        if obj.subcontractor:
            return {
                'id':obj.subcontractor.id,
                'vendor_code':obj.subcontractor.vendor_code,
                'supplier_name':obj.subcontractor.supplier_name
            }
        return {}

    def get_package(self,obj):
        if obj.package:
            return {
                'id':obj.package.id,
                'package_no':obj.package.package_no,
                'title':obj.package.title
            }
        return {}

    def get_outstanding_recovery(self, obj):
        return str(obj.outstanding_recovery)
