from rest_framework import serializers
from procurement.purchase_order.models import RequisitionRaisedForPO
from requisition_management.models import Requisition, RequisitionLineItem
from procurement.quotation.models import RequestForQuotation

class RequisitionLineItemBriefSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='requisition_item.name', read_only=True)
    item_sku = serializers.CharField(source='requisition_item.sku', read_only=True)
    unit_name = serializers.CharField(source='unit.name', read_only=True, allow_null=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True, allow_null=True)
    order_status_display = serializers.CharField(source='get_order_status_display', read_only=True)
    receive_status_display = serializers.CharField(source='get_receive_status_display', read_only=True)
    item_type_display = serializers.CharField(source='get_requisition_item_type_display', read_only=True)

    class Meta:
        model = RequisitionLineItem
        fields = [
            'id', 'line_no',
            'requisition_item', 'item_name', 'item_sku',
            'requisition_item_type', 'item_type_display',
            'requisition_quantity', 'unit', 'unit_name', 'unit_symbol',
            'unit_price', 'line_total',
            'ordered_quantity', 'received_quantity',
            'order_status', 'order_status_display',
            'receive_status', 'receive_status_display',
            'requisition_remarks', 'specification',
        ]


class RequisitionBriefSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True)
    status_display = serializers.CharField(source='get_requisition_status_display', read_only=True)
    requested_by_name = serializers.CharField(
        source='requested_by.employee_full_name', read_only=True, allow_null=True
    )

    class Meta:
        model = Requisition
        fields = [
            'id', 'requisition_no',
            'project', 'project_code', 'project_name',
            'requisition_status', 'status_display',
            'total_amount', 'required_by_date',
            'raised_for_purchase_order',
            'requested_by', 'requested_by_name',
        ]


class RequisitionRaisedForPOListSerializer(serializers.ModelSerializer):
    requisition_no_display = serializers.CharField(
        source='requisition_no.requisition_no', read_only=True
    )
    requisition_id = serializers.UUIDField(source='requisition_no.id', read_only=True)
    project_name = serializers.CharField(
        source='requisition_no.project.project_name', read_only=True
    )
    project_code = serializers.CharField(
        source='requisition_no.project.project_code', read_only=True
    )
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True
    )
    line_items_count = serializers.SerializerMethodField()

    class Meta:
        model = RequisitionRaisedForPO
        fields = [
            'id', 'raise_no',
            'requisition_no', 'requisition_no_display', 'requisition_id',
            'project_code', 'project_name',
            'status', 'status_display',
            'remarks',
            'line_items_count',
            'created_by', 'created_by_name',
            'created_at', 'last_updated_at',
        ]

    def get_line_items_count(self, obj):
        return obj.requisition_line_items.count()


class RequisitionRaisedForPODetailSerializer(serializers.ModelSerializer):
    requisition_no_display = serializers.CharField(
        source='requisition_no.requisition_no', read_only=True
    )
    requisition_id = serializers.UUIDField(source='requisition_no.id', read_only=True)
    requisition_info = RequisitionBriefSerializer(source='requisition_no', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True
    )
    created_by_employee_id = serializers.CharField(
        source='created_by.employee_id', read_only=True
    )
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )
    line_items = RequisitionLineItemBriefSerializer(
        source='requisition_line_items', many=True, read_only=True
    )
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_raise_for_rfq = serializers.SerializerMethodField()
    can_create_po = serializers.SerializerMethodField()

    class Meta:
        model = RequisitionRaisedForPO
        fields = [
            'id', 'raise_no',
            'requisition_no', 'requisition_no_display', 'requisition_id',
            'requisition_info',
            'status', 'status_display',
            'remarks',
            'line_items',
            'created_by', 'created_by_name', 'created_by_employee_id',
            'created_at',
            'last_updated_by', 'last_updated_by_name', 'last_updated_at',
            'can_edit', 'can_delete', 'can_raise_for_rfq', 'can_create_po',
        ]

    def get_can_raise_for_rfq(self,obj):
        return True

    def get_can_create_po(self, obj):
        # Mirrors the create_po guard: a live raise with lines not yet fully on a PO.
        from procurement.purchase_order.utils.raise_line_availability import open_lines
        if obj.status not in ('PENDING', 'RFQ', 'PO_CREATED', 'PO_APPROVED'):
            return False
        return open_lines(obj.requisition_line_items.all()).exists()

    def get_can_edit(self, obj):
        return obj.status == 'PENDING'

    def get_can_delete(self, obj):
        return obj.status == 'PENDING'


class RequisitionRaisedForPOUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = RequisitionRaisedForPO
        fields = ['remarks']
