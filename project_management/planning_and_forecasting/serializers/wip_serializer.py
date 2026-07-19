from rest_framework import serializers

from ..models.wip import WIPEntry, WIPBalance, WIPReliefDocument, WIPReliefLine
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils


class WIPEntrySerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    project_name = serializers.CharField(source='project.project_name', read_only=True, default=None)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, default=None)
    item_category_name = serializers.CharField(source='item_category.name', read_only=True, default=None)
    direction_display = serializers.CharField(source='get_direction_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    source_model = serializers.CharField(source='source_content_type.model', read_only=True, default=None)
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)

    class Meta:
        model = WIPEntry
        fields = [
            'id', 'project', 'project_code', 'project_name',
            'cost_center', 'cost_center_name', 'item_category', 'item_category_name',
            'direction', 'direction_display', 'amount_base', 'entry_date',
            'status', 'status_display', 'source_model', 'source_object_id',
            'journal_entry', 'journal_doc_no', 'created_at',
        ]


class WIPBalanceSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    project_name = serializers.CharField(source='project.project_name', read_only=True, default=None)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, default=None)
    item_category_name = serializers.CharField(source='item_category.name', read_only=True, default=None)
    outstanding_base = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = WIPBalance
        fields = [
            'id', 'project', 'project_code', 'project_name',
            'cost_center', 'cost_center_name', 'item_category', 'item_category_name',
            'capitalized_base', 'relieved_base', 'outstanding_base', 'updated_at',
        ]


class WIPReliefLineSerializer(serializers.ModelSerializer):
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, default=None)
    item_category_name = serializers.CharField(source='item_category.name', read_only=True, default=None)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = WIPReliefLine
        fields = ['id', 'cost_center', 'cost_center_name', 'item_category', 'item_category_name', 'amount_base',
                  'can_edit','can_delete']
    
    def get_can_delete(self,obj):
        if obj.document.status in ("draft","rejected"):
            return True
        return False
    
    def get_can_edit(self,obj):
        if obj.document.status in ("draft","rejected"):
            return True
        return False


class WIPReliefListSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    project_name = serializers.CharField(source='project.project_name', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    trigger_display = serializers.CharField(source='get_trigger_display', read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = WIPReliefDocument
        fields = [
            'id', 'company', 'project', 'project_code', 'project_name', 'contract',
            'relief_no', 'trigger', 'trigger_display', 'relief_date','can_delete',
            'total_amount_base', 'status', 'status_display', 'created_at',
        ]

    def get_can_delete(self,obj):
        if obj.status in ("draft","rejected"):
            return True
        return False


class WIPReliefDetailSerializer(WIPReliefListSerializer):
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    can_add_lines = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()


    class Meta(WIPReliefListSerializer.Meta):
        fields = WIPReliefListSerializer.Meta.fields + [
            'narration', 'journal_entry', 'journal_doc_no', 'approved_at', 'updated_at',
            'can_add_lines','can_edit','can_delete','can_submit','can_reverse',
            'signatory_details','signatory_history'
        ]

    def get_can_add_lines(self,obj):
        if obj.status in ("draft","rejected"):
            return True
        return False
    
    def get_can_edit(self,obj):
        if obj.status in ("draft","rejected"):
            return True
        return False

    def get_can_reverse(self,obj):
        if obj.status == "approved":
            return True
        return False

    def get_can_submit(self,obj):
        if obj.status in ('draft','rejected'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
