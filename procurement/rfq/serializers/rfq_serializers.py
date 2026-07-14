from rest_framework import serializers

from procurement.quotation.models import RequestForQuotation, RFQStatus
from .rfq_line_item_serializers import RFQLineItemSerializer
from django.utils import timezone
from procurement.quotation.models import SupplierQuotation

class RFQListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for RFQ list views.
    Includes counts and source identifiers but not nested line items.
    """

    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, allow_null=True
    )
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )

    # Source
    raised_requisition_for_po_id = serializers.UUIDField(
        read_only=True, allow_null=True
    )
    po_id = serializers.UUIDField(read_only=True, allow_null=True)

    # Counts
    supplier_count = serializers.SerializerMethodField()
    line_items_count = serializers.SerializerMethodField()
    quotation_count = serializers.SerializerMethodField()

    # Terms
    terms_and_conditions_id = serializers.IntegerField(
        read_only=True, allow_null=True
    )

    class Meta:
        model = RequestForQuotation
        fields = [
            'id',
            'rfq_no',
            'status', 'status_display',
            'deadline',
            'delivery_location',
            'item_required_delivery_date',
            'notes',
            'terms_and_conditions_id',
            'raised_requisition_for_po_id',
            'po_id',
            'supplier_count',
            'line_items_count',
            'quotation_count',
            'created_by', 'created_by_name',
            'created_at',
            'last_updated_by', 'last_updated_by_name',
            'last_updated_at',
        ]

    def get_supplier_count(self, obj):
        return obj.selected_suppliers.count()

    def get_line_items_count(self, obj):
        return obj.rfq_line_items.count()

    def get_quotation_count(self, obj):
        return obj.supplier_quotations.count()


class RFQDetailSerializer(RFQListSerializer):
    """
    Full RFQ detail serializer — extends list with nested line items,
    invited suppliers, and active comparison reference.
    """

    line_items = RFQLineItemSerializer(source='rfq_line_items', many=True, read_only=True)
    selected_suppliers_info = serializers.SerializerMethodField()
    active_comparison_id = serializers.SerializerMethodField()
    submitted_quotation_count = serializers.SerializerMethodField()
    supplier_quotation = serializers.SerializerMethodField()
    requisition_no = serializers.SerializerMethodField()
    requisition_pk = serializers.SerializerMethodField()
    raised_requisition_for_po_code = serializers.SerializerMethodField()
    raised_requisition_for_po_pk = serializers.SerializerMethodField()
    can_publish = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta(RFQListSerializer.Meta):
        fields = RFQListSerializer.Meta.fields + [
            'line_items',
            'selected_suppliers_info',
            'active_comparison_id',
            'submitted_quotation_count',
            'can_publish','can_cancel',
            'raised_requisition_for_po_code',
            'raised_requisition_for_po_pk',
            'requisition_no',
            'requisition_pk',
            'supplier_quotation'
        ]

    def get_supplier_quotation(self,obj):
        supplier_quotations = SupplierQuotation.objects.filter(rfq=obj)
        data = []
        for quotation in supplier_quotations:
            data.append({
                'supplier_quotation_pk':quotation.pk,
                'supplier_name':quotation.supplier.supplier_name,   
            })
        return data

    def get_requisition_no(self,obj):
        if obj.raised_requisition_for_po.requisition_no:
            return obj.raised_requisition_for_po.requisition_no.requisition_no
        return None
    
    def get_requisition_pk(self,obj):
        if obj.raised_requisition_for_po.requisition_no:
            return  obj.raised_requisition_for_po.requisition_no.pk
        return None

    def get_raised_requisition_for_po_code(self, obj):
        if obj.raised_requisition_for_po:
            return obj.raised_requisition_for_po.raise_no
        return None

    def get_raised_requisition_for_po_pk(self, obj):
        if obj.raised_requisition_for_po:
            return str(obj.raised_requisition_for_po.pk)
        return None

    def get_can_publish(self,obj):
        if obj.status == RFQStatus.DRAFT:
            return True
        return False
    
    def get_can_cancel(self,obj):
        if obj.status in [RFQStatus.DRAFT,RFQStatus.PUBLISHED]:
            return True
        return False

    def get_selected_suppliers_info(self, obj):
        return [
            {
                'id': str(s.id),
                'supplier_name': s.supplier_name,
                'supplier_code': getattr(s, 'supplier_code', None),
            }
            for s in obj.selected_suppliers.all()
        ]

    def get_active_comparison_id(self, obj):
        active_cs = obj.quotation_comparisons.filter(
            comparison_status__in=('DRAFT', 'PENDING_APPROVAL')
        ).first()
        return str(active_cs.id) if active_cs else None

    def get_submitted_quotation_count(self, obj):
        return obj.supplier_quotations.filter(quotation_status='SUBMITTED').count()
