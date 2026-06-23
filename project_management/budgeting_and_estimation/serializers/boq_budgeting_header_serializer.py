from rest_framework import serializers
from ..models import BOQBudgetingHeader, BOQBudgetVersion
from .boq_budgeting_version_serializer import (BOQBudgetVersionListSerializer,BOQBudgetVersionDetailSerializer)
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from decimal import Decimal

############################## BOQBudgetingHeader List Serializer ###############################
class BOQBudgetingHeaderListSerializer(serializers.ModelSerializer):

    boq_header_code = serializers.CharField(source='boq_header_line.boq_header.code',read_only=True)
    boq_header_pk = serializers.CharField(source='boq_header_line.boq_header.pk')
    boq_header_project_code = serializers.CharField(source='boq_header_line.boq_header.project.project_code')
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    boq_budget_versions = serializers.SerializerMethodField()

    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'id','title','boq_header_pk','boq_header_code','boq_header_project_code','vat',
            'status_display','created_at','boq_budget_versions'
        ]
    
    def get_boq_budget_versions(self,obj):
        if obj.boq_budget_versions:
            all_versions = obj.boq_budget_versions.filter(budget_header=obj).order_by('-version_no')
            return BOQBudgetVersionListSerializer(all_versions,many=True).data

############################## BOQBudgetingHeader Detail Serializer ###############################
class BOQBudgetingHeaderDetailSerializer(serializers.ModelSerializer):

    boq_header_code = serializers.CharField(source='boq_header_line.boq_header.code',read_only=True)
    boq_header_pk = serializers.CharField(source='boq_header_line.boq_header.pk')
    boq_header_project_code = serializers.CharField(source='boq_header_line.boq_header.project.project_code')
    boq_header_project_name = serializers.CharField(source='boq_header_line.boq_header.project.project_name',read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by = serializers.SerializerMethodField()
    boq_budget_versions = serializers.SerializerMethodField()
    boq_budget_latest_version_pk = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()
    can_resubmit_after_approved = serializers.SerializerMethodField()
    boq_header_line_estimated_cost = serializers.SerializerMethodField()

    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'id','title','boq_header_pk','vat','boq_header_code','boq_header_project_code','boq_header_project_name',
            'status_display','can_submit','can_resubmit','can_resubmit_after_approved','boq_budget_latest_version_pk','boq_budget_versions','signatory_details','signatory_history','created_at','created_by',
            'boq_header_line_estimated_cost'
        ]

    def get_can_resubmit_after_approved(self,obj):
        from ..boq_budgeting_header.utils import BOQBudgetingHeaderUtils
        request = self.context.get('request')
        boq_budgeting_header_utils = BOQBudgetingHeaderUtils(request)
        boq_budgeting_header = BOQBudgetingHeader.objects.select_related('boq_header_line', 'boq_header_line__boq_header__project').get(pk=obj.pk)
        latest_version = BOQBudgetVersion.objects.select_related('budget_header').filter(budget_header=boq_budgeting_header).order_by('-version_no').first()
        if not latest_version:
            return False
        can_resubmit = boq_budgeting_header_utils.can_resubmit_for_approval(latest_version)
        if obj.status == 'approved' and not can_resubmit:
            return True
        return False

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name,
                'company_name':obj.created_by.company_name
            }
        return {}
    
    def get_boq_budget_versions(self,obj):
        if obj.boq_budget_versions:
            all_versions = obj.boq_budget_versions.filter(budget_header=obj).order_by('-version_no')
            return BOQBudgetVersionDetailSerializer(all_versions,many=True).data
        return {}
    
    def get_boq_budget_latest_version_pk(self,obj):
        if obj.boq_budget_versions:
            latest_verion_pk = obj.boq_budget_versions.filter(budget_header=obj).order_by('-version_no').first().pk
            return latest_verion_pk
    
    def get_signatory_details(self, obj):
        request = self.context.get('request')
        latest_version = BOQBudgetVersion.objects.filter(budget_header=obj).order_by('-version_no').first()
        if not latest_version:
            return {}
        version_to_use = latest_version.get_approval_version()
        return ERPSignatoryApprovalUtils.get_signatory_details(request, version_to_use)

    def get_signatory_history(self, obj):
        request = self.context.get('request')
        versions = list(BOQBudgetVersion.objects.filter(budget_header=obj).values_list('pk', flat=True))
        if not versions:
            return {}
        return ERPSignatoryApprovalUtils.get_signatory_history_for_versions(request, versions)

    def get_can_submit(self, obj):
        if obj.status != 'draft':
            return False
        latest_version = BOQBudgetVersion.objects.filter(budget_header=obj).order_by('-version_no').first()
        return latest_version is not None and latest_version.version_no == 1

    def get_can_resubmit(self, obj):
        from ..boq_budgeting_header.utils import BOQBudgetingHeaderUtils
        request = self.context.get('request')
        boq_budgeting_header_utils = BOQBudgetingHeaderUtils(request)
        boq_budgeting_header = BOQBudgetingHeader.objects.select_related('boq_header_line', 'boq_header_line__boq_header__project').get(pk=obj.pk)
        latest_version = BOQBudgetVersion.objects.select_related('budget_header').filter(budget_header=boq_budgeting_header).order_by('-version_no').first()
        if not latest_version:
            return False
        return boq_budgeting_header_utils.can_resubmit_for_approval(latest_version)
    
    def get_boq_header_line_estimated_cost(self,obj):
        if obj.boq_header_line:
            return obj.boq_header_line.estimated_cost
        return Decimal('0.00')

############################## BOQBudgetingHeader Create Serializer ###############################
class BOQBudgetingHeaderCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'title','boq_header_line','vat','created_by'
        ]
    
    def validate_title(self,value):
        """Validate title """
        if not value or not value.strip():
            raise serializers.ValidationError("Title cannot be empty.")
        return value.strip()
    
    def validate_boq_header_line(self,value):
        """Validate Boq Budgeting Header line item"""
        if not value:
            raise serializers.ValidationError("BOQBudgeting Header Line is required.")
        return value
    
    def validate_created_by(self,value):
        """Validate Created by"""
        if not value:
            raise serializers.ValidationError("BOQBudgetiung Header needs to be created by a User")
        return value
        
############################## BOQBudgetingHeader Update Serializer ###############################
class BOQBudgetingHeaderUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'title','vat'
        ]
    
    def validate_title(self,value):
        """Validate title """
        if not value or not value.strip():
            raise serializers.ValidationError("Title cannot be empty.")
        return value.strip()
    
    def validate(self, attrs):

        if self.instance.status != 'draft':
            raise serializers.ValidationError(f"BOQ Budgeting Header cannot be edited as not in Draft Status.")
        return attrs


    