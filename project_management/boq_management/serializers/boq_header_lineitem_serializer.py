from decimal import Decimal

from rest_framework import serializers
from ..models import BOQHeaderLineItem
from ...budgeting_and_estimation.models import BOQBudgetingHeader

#: How far a supplied Estimated Cost may drift from Quantity x Rate before it is
#: treated as a real mismatch rather than rounding noise.
ESTIMATED_COST_TOLERANCE = Decimal('0.005')

# ==================== BOQHeaderLineItems List Serializer ====================

class BOQHeaderLineItemsListSerializer(serializers.ModelSerializer):
    """List view serializer for BOQHeaderLineItems"""
    
    boq_header_title = serializers.CharField(source='boq_header.title',read_only=True)
    # Which BOQ this line belongs to. The list is reachable across a whole
    # company, so a row that cannot name its own header is a row nobody can
    # link back to -- Nexora AI was dropping the "open this BOQ" chip for
    # exactly this reason.
    boq_header_pk = serializers.CharField(source='boq_header.pk',read_only=True)
    boq_header_code = serializers.CharField(source='boq_header.code',read_only=True)
    work_type = serializers.CharField(source='work_breakdown.work_type.work_type',read_only=True)
    work_breakdown_name = serializers.CharField(source='work_breakdown.name',read_only=True)
    work_breakdown_code = serializers.CharField(source='work_breakdown.code',read_only=True)
    unit = serializers.CharField(source='unit.name',read_only=True)
    unit_symbol = serializers.CharField(source='unit.symbol',read_only=True)
    boq_budgeting_header_pk = serializers.SerializerMethodField()

    class Meta:
        model = BOQHeaderLineItem
        fields = ['id','boq_header_pk','boq_header_code','boq_header_title','work_type','work_breakdown_name','work_breakdown_code',
                  'code','description','unit','unit_symbol','quantity','rate','estimated_cost','item_name','boq_budgeting_header_pk',
                  'reference_to_client_BOQ','created_at','updated_at']
        
    def get_boq_budgeting_header_pk(self,obj):
        boq_budgeting_header = BOQBudgetingHeader.objects.filter(boq_header_line=obj).last()
        if boq_budgeting_header:
            return boq_budgeting_header.pk
        return None


# ==================== BOQHeaderLineItems Detail Serializer ====================

class BOQHeaderLineItemsDetailSerializer(serializers.ModelSerializer):
    """Detail view serializer for BOQHeaderLineItems"""
    
    boq_header_title = serializers.CharField(source='boq_header.title',read_only=True)
    boq_header_version = serializers.CharField(source='boq_header.version',read_only=True)
    work_breakdown = serializers.SerializerMethodField()
    boq_header_pk = serializers.CharField(source='boq_header.pk',read_only=True)
    project_code = serializers.CharField(source='boq_header.project.project_code',read_only=True)
    
    class Meta:
        model = BOQHeaderLineItem
        fields = [
            'id','boq_header_pk','project_code','boq_header_title','boq_header_version','work_breakdown',
            'code','description','unit','quantity','rate','estimated_cost','item_name','created_at', 'updated_at',
            'reference_to_client_BOQ'
        ]

    def get_work_breakdown(self,obj):
        if obj.work_breakdown:
            return {
                "pk":obj.work_breakdown.pk,
                "work_type":obj.work_breakdown.work_type.work_type,
                "name": obj.work_breakdown.name,
                "code": obj.work_breakdown.code
            }
        return {}
    


# ==================== BOQHeaderLineItems Create Serializer ====================

class BOQHeaderLineItemsCreateSerializer(serializers.ModelSerializer):
    """Create serializer for BOQHeader"""

    # Not required on input: `validate()` derives it from Quantity x Rate when the
    # caller leaves it blank, and cross-checks it otherwise.
    estimated_cost = serializers.DecimalField(
        max_digits=18, decimal_places=3, required=False, allow_null=True,
    )

    class Meta:
        model = BOQHeaderLineItem
        fields = [
            'boq_header', 'work_breakdown', 'description', 'unit', 'quantity',
            'rate','estimated_cost','reference_to_client_BOQ','item_name','code'
        ]
        read_only_fields = ['code']

    def validate_item_name(self,value):
        if not value:
            raise serializers.ValidationError("Item name is required")
        return value

    def validate_description(self, value):
        """Validate description"""
        if not value or not value.strip():
            raise serializers.ValidationError("Description cannot be empty.")
        return value.strip()

    def validate_unit(self, value):
        if value is None:
            raise serializers.ValidationError("Unit is required.")
        return value

    def validate_quantity(self, value):
        """Validate quantity"""
        if value <= 0:
            raise serializers.ValidationError("Quantity must be greater than zero.")
        return value

    def validate_rate(self, value):
        """Validate rate"""
        if value <= 0:
            raise serializers.ValidationError("Rate must be greater than zero.")
        return value

    def validate_estimated_cost(self, value):
        """Validate estimated cost"""
        if value is not None and value <= 0:
            raise serializers.ValidationError("Estimated Cost must be greater than zero.")
        return value

    def validate(self, attrs):
        quantity = attrs.get('quantity')
        rate = attrs.get('rate')
        estimated_cost = attrs.get('estimated_cost')
        if quantity is not None and rate is not None:
            expected = (quantity * rate).quantize(Decimal('0.001'))
            if estimated_cost is None:
                attrs['estimated_cost'] = expected
            else:
                if abs(estimated_cost - expected) > ESTIMATED_COST_TOLERANCE:
                    raise serializers.ValidationError({
                        'estimated_cost': (
                            f"Estimated Cost ({estimated_cost}) does not match "
                            f"Quantity x Rate ({expected})."
                        )
                    })
        return attrs

    def create(self, validated_data):
        """Create BOQHeaderLineItem"""
        boq_header_lineitems = BOQHeaderLineItem(**validated_data)
        boq_header_lineitems.save()
        return boq_header_lineitems

    def validate_reference_to_client_BOQ(self,value):
        if value is None:
            raise serializers.ValidationError("Client BOQ Reference is required")
        return value


# ==================== BOQHeaderLineItems Update Serializer ====================

class BOQHeaderLineItemsUpdateSerializer(serializers.ModelSerializer):
    """Update serializer for BOQHeaderLineItems"""

    estimated_cost = serializers.DecimalField(
        max_digits=18, decimal_places=3, required=False, allow_null=True,
    )

    class Meta:
        model = BOQHeaderLineItem
        fields = [
            'work_breakdown', 'description', 'unit', 'quantity',
            'rate','estimated_cost','reference_to_client_BOQ',
            'item_name'
        ]
        read_only_fields = ['code']

    def validate_item_name(self,value):
        if not value:
            raise serializers.ValidationError("Item name is required")
        return value

    def validate_work_breakdown(self, value):
        # The model allows NULL, so a payload that sends `null` (e.g. a client that
        # stringified NaN) would silently clear the link and strip Work Type / Work
        # Breakdown off every later listing. An explicit key must carry a real value.
        if value is None:
            raise serializers.ValidationError("Work Breakdown is required.")
        return value

    def validate_description(self, value):
        """Validate description"""
        if not value or not value.strip():
            raise serializers.ValidationError("Description cannot be empty.")
        return value.strip()

    def validate_unit(self, value):
        if value is None:
            raise serializers.ValidationError("Unit is required.")
        return value

    def validate_quantity(self, value):
        """Validate quantity"""
        if value <= 0:
            raise serializers.ValidationError("Quantity must be greater than zero.")
        return value

    def validate_rate(self, value):
        """Validate rate"""
        if value <= 0:
            raise serializers.ValidationError("Rate must be greater than zero.")
        return value

    def validate_estimated_cost(self, value):
        """Validate estimated cost"""
        if value is not None and value <= 0:
            raise serializers.ValidationError("Estimated Cost must be greater than zero.")
        return value

    def validate(self, attrs):
        quantity = attrs.get('quantity', getattr(self.instance, 'quantity', None))
        rate = attrs.get('rate', getattr(self.instance, 'rate', None))
        if quantity is not None and rate is not None:
            expected = (quantity * rate).quantize(Decimal('0.001'))
            # Only cross-check a cost the caller actually sent this request —
            # falling back to the stored value would compare it against a
            # freshly recomputed `expected` even when quantity/rate is all
            # that changed, rejecting a perfectly ordinary "just update the
            # quantity" edit because the OLD cost no longer matches the NEW
            # quantity.
            if 'estimated_cost' in attrs and attrs['estimated_cost'] is not None:
                if abs(attrs['estimated_cost'] - expected) > ESTIMATED_COST_TOLERANCE:
                    raise serializers.ValidationError({
                        'estimated_cost': (
                            f"Estimated Cost ({attrs['estimated_cost']}) does not "
                            f"match Quantity x Rate ({expected})."
                        )
                    })
            else:
                attrs['estimated_cost'] = expected
        return attrs

    def validate_reference_to_client_BOQ(self,value):
        if value is None:
            raise serializers.ValidationError("Client BOQ Reference is required")
        return value
