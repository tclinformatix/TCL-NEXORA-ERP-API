from rest_framework import serializers
from ..models import BOQBudgetingLine,BOQBudgetVersion
from inventory_management.manage_inventory.serializers import (ItemListSerializer,ItemDetailSerializer,UnitOfMeasureListSerializer)
from system_manager.signatory_layer.models import ERPSignatoryApproval
from snapshot.models import EmployeeModelSnapshot
from decimal import Decimal

#: How far a supplied Planned Cost may drift from Planned Quantity x Planned Rate
#: before it is treated as a real mismatch rather than rounding noise.
PLANNED_COST_TOLERANCE = Decimal('0.005')


def _committed_quantity(obj):
    """
    Total requisition quantity holding budget against a BOQ budgeting line.

    Single definition shared by the list and detail serializers — they previously computed
    `available` two different ways (list: planned − committed, detail: planned − consumption)
    and disagreed about the same record.

    `consumption` is a strict SUBSET of this figure (only requisition-linked issues ever
    increment it), so `available` subtracts committed ONLY. Subtracting consumption as well
    would count the same material twice.
    """
    # Use the queryset annotation when the list view supplied one (avoids N+1).
    annotated = getattr(obj, 'committed_quantity', None)
    if annotated is not None:
        return annotated or Decimal('0')

    from django.db.models import Sum
    from requisition_management.models import RequisitionLineItem
    from project_management.budgeting_and_estimation.utils.utils import (
        COMMITTED_REQUISITION_STATUSES,
    )
    total = RequisitionLineItem.objects.filter(
        boq_budgeting_line=obj,
        requisition__requisition_status__in=COMMITTED_REQUISITION_STATUSES,
    ).aggregate(total=Sum('requisition_quantity'))['total']
    return total or Decimal('0')


############################## BOQBudgetingLine List Serializer ###############################
class BOQBudgetingLineListSerializer(serializers.ModelSerializer):

    boq_budgeting_header_title = serializers.CharField(source='boq_budgeting_header.title',read_only=True)
    boq_budgeting_header_version = serializers.CharField(source='version_id.version_no',read_only=True)
    boq_item = serializers.SerializerMethodField()
    boq_item_sub_category = serializers.SerializerMethodField()
    boq_item_category = serializers.SerializerMethodField()
    # The line's own saved unit — distinct from `boq_item.base_uom`, the item's default
    # UOM. Without this, callers reading the list response had no way to see the unit
    # actually chosen for the line and were reading the item's base_uom instead.
    unit = serializers.SerializerMethodField()
    committed_quantity = serializers.SerializerMethodField()
    open_commitment = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()


    class Meta:
        model = BOQBudgetingLine
        fields = [
            'id','boq_budgeting_header_title','boq_budgeting_header_version',
            'boq_item','boq_item_sub_category','boq_item_category','boq_item_type',
            'planned_quantity','unit','planned_rate','planned_cost',
            # consumption = actually issued (a subset of committed);
            # open_commitment = committed − consumption; available = planned − committed.
            'consumption','committed_quantity','open_commitment','available'
        ]

    def get_unit(self,obj):
        if obj.unit:
            return UnitOfMeasureListSerializer(obj.unit).data
        return {}

    def get_committed_quantity(self, obj):
        return _committed_quantity(obj)

    def get_open_commitment(self, obj):
        """Committed but not yet consumed — the figure people reach for when they
        mistakenly subtract consumption on top of committed."""
        return _committed_quantity(obj) - (obj.consumption or Decimal('0'))

    def get_available(self, obj):
        return Decimal(obj.planned_quantity or 0) - _committed_quantity(obj)


    def get_boq_item(self,obj):
        if obj.boq_item:
            return ItemListSerializer(obj.boq_item).data
        return {}
    
    def get_boq_item_sub_category(self,obj):
        if obj.boq_item:
            return {'item_sub_category_id':obj.boq_item.sub_category.pk,
                    'item_sub_category_name':obj.boq_item.sub_category.name
                    }
        return {}
    
    def get_boq_item_category(self,obj):
        if obj.boq_item:
            return {'item_category_id':obj.boq_item.sub_category.category.pk,
                    'item_category_name':obj.boq_item.sub_category.category.name
                    }
        return {}

############################## BOQBudgetingLine Detail Serializer ###############################
class BOQBudgetingLineDetailSerializer(serializers.ModelSerializer):

    boq_budgeting_header_title = serializers.CharField(source='boq_budgeting_header.title',read_only=True)
    boq_budgeting_header_version = serializers.CharField(source='version_id.version_no',read_only=True)
    boq_item = serializers.SerializerMethodField()
    unit = serializers.SerializerMethodField()
    committed_quantity = serializers.SerializerMethodField()
    open_commitment = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()

    class Meta:
        model = BOQBudgetingLine
        fields = [
            'id','boq_budgeting_header_title','boq_budgeting_header_version','boq_item','planned_quantity',
            'unit','planned_rate','planned_cost',
            'consumption','committed_quantity','open_commitment','available','boq_item_type'
        ]

    def get_committed_quantity(self, obj):
        return _committed_quantity(obj)

    def get_open_commitment(self, obj):
        return _committed_quantity(obj) - (obj.consumption or Decimal('0'))

    def get_available(self, obj):
        # Was `planned − consumption`, which disagreed with the list serializer and with
        # BudgetUtils.get_available_budget_quantity for the same record. Availability is
        # driven by what is COMMITTED; consumption is a subset of that (see _committed_quantity).
        return Decimal(obj.planned_quantity or 0) - _committed_quantity(obj)

    def get_boq_item(self,obj):
        if obj.boq_item:
            return ItemDetailSerializer(obj.boq_item).data
        return {}

    def get_unit(self,obj):
        if obj.unit:
            return UnitOfMeasureListSerializer(obj.unit).data
        return {}
    
    def validate(self, attrs):

        version_id = attrs.get('version_id')
        boq_budgeting_header = attrs.get('boq_budgeting_header')
        if boq_budgeting_header != version_id.budget_header:
            raise serializers.ValidationError("Version ID and BOQ Budgeting Header must be same")
        return attrs
    
############################## BOQBudgetingLine Create Serializer ###############################
class BOQBudgetingLineCreateSerializer(serializers.ModelSerializer):
    # Not required on input: `validate()` derives it from
    # Planned Quantity x Planned Rate when the caller leaves it blank, and
    # cross-checks it otherwise.
    planned_cost = serializers.DecimalField(
        max_digits=18, decimal_places=3, required=False, allow_null=True,
    )

    class Meta:
        model = BOQBudgetingLine
        fields = [
            'boq_budgeting_header','version_id','boq_item',
            'planned_quantity','unit','planned_rate','planned_cost',
            'consumption','boq_item_type'
        ]

    def validate_boq_budgeting_header(self,value):
        """Validate header """
        if not value:
            raise serializers.ValidationError("BOQBudgeting Header is required")
        return value
    
    def validate_version_id(self,value):
        """Validate BOQ Budgeting Header version"""
        if not value:
            raise serializers.ValidationError("BOQBudgeting Header Version Number is required.")
        return value
    
    def validate_boq_item(self,value):
        """Validate BOQ item"""
        if not value:
            raise serializers.ValidationError("BOQBudgeting Item is required")
        return value
    
    def validate_boq_item_type(self,value):
        if not value:
            raise serializers.ValidationError("BOQBudgeting Item Type is required")
        return value

    def validate_planned_quantity(self,value):
        if not value:
            raise serializers.ValidationError("Planning Quantity is required")
        if value < 0:
            raise serializers.ValidationError("Planning Quantity cannot be negative")
        return value

    def validate_unit(self,value):
        if not value:
            raise serializers.ValidationError("Unit is required")
        return value

    def validate_planned_rate(self,value):
        if not value:
            raise serializers.ValidationError("Planning Rate is required")
        if value < 0:
            raise serializers.ValidationError("Planning Rate cannot be negative")
        return value
    
    def validate_planned_cost(self,value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Planning Cost cannot be negative")
        return value

    def validate(self, attrs):
        boq_budgeting_header = attrs.get('boq_budgeting_header')
        version_id = attrs.get('version_id')
        boq_item = attrs.get('boq_item')

        if boq_budgeting_header != version_id.budget_header:
            raise serializers.ValidationError("BOQ Budgeting Header does not match with its version number")
        if boq_budgeting_header.status != 'draft':
            raise serializers.ValidationError("BOQ Budgeting Header not in Draft Status. Cannot not add now.")

        if boq_item and BOQBudgetingLine.objects.filter(
            boq_budgeting_header=boq_budgeting_header,
            boq_item=boq_item,
        ).exists():
            raise serializers.ValidationError({
                'boq_item': 'This item already exists in the BOQ budgeting header.'
            })

        planned_quantity = attrs.get('planned_quantity')
        planned_rate = attrs.get('planned_rate')
        planned_cost = attrs.get('planned_cost')
        if planned_quantity is not None and planned_rate is not None:
            expected = (planned_quantity * planned_rate).quantize(Decimal('0.001'))
            if planned_cost is None:
                attrs['planned_cost'] = expected
            elif abs(planned_cost - expected) > PLANNED_COST_TOLERANCE:
                raise serializers.ValidationError({
                    'planned_cost': (
                        f"Planned Cost ({planned_cost}) does not match Planned "
                        f"Quantity x Planned Rate ({expected})."
                    )
                })

        return attrs

############################## BOQBudgetingLine Update Serializer ###############################
class BOQBudgetingLineUpdateSerializer(serializers.ModelSerializer):
    planned_cost = serializers.DecimalField(
        max_digits=18, decimal_places=3, required=False, allow_null=True,
    )

    class Meta:
        model = BOQBudgetingLine
        fields = [
            'boq_item','planned_quantity','unit','planned_rate','planned_cost','version_id',
            'boq_item_type'
        ]

    def validate_boq_item(self,value):
        """Validate BOQ item"""
        if not value:
            raise serializers.ValidationError("BOQBudgeting Item is required")
        return value
    
    def validate_boq_item_type(self,value):
        if not value:
            raise serializers.ValidationError("BOQBudgeting Item Type is required")
        return value

    def validate_planned_quantity(self,value):
        if not value:
            raise serializers.ValidationError("Planning Quantity is required")
        if value < 0:
            raise serializers.ValidationError("Planning Quantity cannot be negative")
        return value

    def validate_unit(self,value):
        if not value:
            raise serializers.ValidationError("Unit is required")
        return value

    def validate_planned_rate(self,value):
        if not value:
            raise serializers.ValidationError("Planning Rate is required")
        if value < 0:
            raise serializers.ValidationError("Planning Rate cannot be negative")
        return value
    
    def validate_planned_cost(self,value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Planning Cost cannot be negative")
        return value

    def validate(self, attrs):
        from django.contrib.contenttypes.models import ContentType

        instance = getattr(self, 'instance', None)

        planned_quantity = attrs.get(
            'planned_quantity', getattr(instance, 'planned_quantity', None),
        )
        planned_rate = attrs.get('planned_rate', getattr(instance, 'planned_rate', None))
        if planned_quantity is not None and planned_rate is not None:
            expected = (planned_quantity * planned_rate).quantize(Decimal('0.001'))
            # Only cross-check a cost the caller actually sent this request —
            # see BOQHeaderLineItemsUpdateSerializer.validate() for why falling
            # back to the stored value would reject an ordinary
            # quantity/rate-only edit.
            if 'planned_cost' in attrs and attrs['planned_cost'] is not None:
                if abs(attrs['planned_cost'] - expected) > PLANNED_COST_TOLERANCE:
                    raise serializers.ValidationError({
                        'planned_cost': (
                            f"Planned Cost ({attrs['planned_cost']}) does not match "
                            f"Planned Quantity x Planned Rate ({expected})."
                        )
                    })
            else:
                attrs['planned_cost'] = expected

        # boq_item = attrs.get('boq_item')
        # if boq_item and instance:
        #     duplicate_exists = BOQBudgetingLine.objects.filter(
        #         boq_budgeting_header=instance.boq_budgeting_header,
        #         boq_item=boq_item,
        #     ).exclude(pk=instance.pk).exists()
        #     if duplicate_exists:
        #         raise serializers.ValidationError({
        #             'boq_item': 'This item already exists in the BOQ budgeting header.'
        #         })

        version = attrs.get('version_id') or (instance.version_id if instance else None)
        header = instance.boq_budgeting_header if instance else attrs.get('boq_budgeting_header')

        if not version or not header:
            raise serializers.ValidationError("Header and version are required.")

        latest_version = BOQBudgetVersion.objects.filter(
            budget_header=header
        ).order_by('-version_no').first()

        if version.id != latest_version.id:
            raise serializers.ValidationError(
                f"Only latest version -({latest_version.version_no}), is editable."
            )

        version_status = self.instance.version_id.version_status
        if version_status == 'draft':
            return attrs
        elif version_status in ['approved','rejected','revised','deleted']:
            raise serializers.ValidationError(f"Line items cannot be eddited as BOQ Budgeting Version for the BOQ Budgeting Header is {(self.instance.version_id.version_status).capitalize()}.")
        else:
            #submitted status
            request = self.context.get('request')
            employee = EmployeeModelSnapshot.objects.filter(
                employee_id=request.user.employee_id
                ).first()
            content_type = ContentType.objects.get_for_model(self.instance.version_id)
            if ERPSignatoryApproval.can_employee_action_now(employee,self.instance.version_id,allow_time=False)[0] or ERPSignatoryApproval._is_last_layer_signatory(employee,content_type,self.instance.version_id.pk):
                return attrs
            raise serializers.ValidationError(f"You are now allowed to edit now.")

    