from rest_framework import serializers
from django.utils import timezone
from ..models import DailyRequisitionSummaryLineItem, DailyRequisitionSummaryHeader
from requisition_management.models import RequisitionLineItem
from decimal import Decimal, ROUND_HALF_UP

AMOUNT_PLACES = Decimal("0.001")

LINE_QUERYSET = RequisitionLineItem.objects.select_related(
    "requisition", "project_work__project", "unit", "requisition_item",
)


def _get_line_project(line):
    """
    Resolve the project a requisition line belongs to.

    BUDGETED_BOQ_ITEMS lines carry a mandatory project_work, but GENERAL_ITEMS
    lines may leave project_work unset (see RequisitionLineItem.ITEM_TYPE).
    The parent Requisition always has a mandatory project, so fall back to it.
    """
    if line.project_work:
        return line.project_work.project
    return line.requisition.project


def staged_amount(line, staged_quantity):
    """
    What staging `staged_quantity` of `line` costs. Uses the unit price; lines
    priced only by their total are scaled proportionally instead.
    """
    staged = Decimal(staged_quantity)
    requested = line.requisition_quantity or Decimal("0")
    if staged == requested:
        return line.line_total or Decimal("0")
    if line.unit_price and line.unit_price > 0:
        amount = staged * line.unit_price
    elif requested > 0:
        amount = (line.line_total or Decimal("0")) * staged / requested
    else:
        amount = line.line_total or Decimal("0")
    return amount.quantize(AMOUNT_PLACES, rounding=ROUND_HALF_UP)


def validate_staged_quantity(line, staged_quantity):
    if staged_quantity is None:
        return
    requested = line.requisition_quantity or Decimal("0")
    if staged_quantity <= 0:
        raise serializers.ValidationError({"staged_quantity": "Staged quantity must be greater than zero."})
    if requested > 0 and staged_quantity > requested:
        raise serializers.ValidationError({
            "staged_quantity": f"Staged quantity cannot exceed the requisitioned quantity ({requested.normalize():f})."
        })


def _validate_line_can_be_staged(line):
    if not _get_line_project(line):
        raise serializers.ValidationError("Requisition line must have a project work with an associated project.")
    if line.requisition.requisition_status != 'SUBMITTED':
        raise serializers.ValidationError(
            f"Requisition line {line.pk} cannot be added: its requisition must be in SUBMITTED status."
        )


class _LineContextMixin(serializers.Serializer):
    item_name = serializers.CharField(source='requisition_line.requisition_item.name', read_only=True, default=None)
    unit_name = serializers.SerializerMethodField()
    requisition_quantity = serializers.DecimalField(source='requisition_line.requisition_quantity', max_digits=18, decimal_places=3, read_only=True)
    unit_price = serializers.DecimalField(source='requisition_line.unit_price', max_digits=18, decimal_places=3, read_only=True)
    line_total = serializers.DecimalField(source='requisition_line.line_total', max_digits=18, decimal_places=3, read_only=True)
    effective_staged_quantity = serializers.SerializerMethodField()
    is_partial = serializers.SerializerMethodField()

    def get_unit_name(self, obj):
        unit = obj.requisition_line.unit if obj.requisition_line.unit_id else None
        return (unit.symbol or unit.name) if unit else None

    def get_effective_staged_quantity(self, obj):
        value = obj.staged_quantity if obj.staged_quantity is not None else obj.requisition_line.requisition_quantity
        return f"{value:.3f}" if value is not None else None

    def get_is_partial(self, obj):
        requested = obj.requisition_line.requisition_quantity
        return obj.staged_quantity is not None and requested is not None and obj.staged_quantity < requested


LINE_CONTEXT_FIELDS = [
    "item_name",
    "unit_name",
    "requisition_quantity",
    "staged_quantity",
    "effective_staged_quantity",
    "unit_price",
    "line_total",
    "is_partial",
]


class DailyRequisitionSummaryLineItemListSerializer(_LineContextMixin, serializers.ModelSerializer):
    requisition_pk = serializers.CharField(source='requisition_line.requisition.id',read_only=True)
    requistion_no = serializers.CharField(source='requisition_line.requisition.requisition_no',read_only=True)
    description = serializers.CharField(source='requisition_line.requisition_remarks',read_only=True)
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "id",
            "summary_header",
            "header_type",
            "requisition_line",
            "requisition_pk",
            "requistion_no",
            "description",
            *LINE_CONTEXT_FIELDS,
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
        ]


class DailyRequisitionSummaryLineItemDetailSerializer(_LineContextMixin, serializers.ModelSerializer):
    requistion_no = serializers.CharField(source='requisition_line.requisition.requisition_no')
    description = serializers.CharField(source='requisition_line.requisition_remarks',read_only=True)
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "id",
            "summary_header",
            "header_type",
            "requisition_line",
            "requistion_no",
            "description",
            *LINE_CONTEXT_FIELDS,
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
            "created_at",
            "updated_at"
        ]
        depth = 1


class DailyRequisitionSummaryLineItemCreateSerializer(serializers.ModelSerializer):
    requisition_line = serializers.PrimaryKeyRelatedField(queryset=LINE_QUERYSET)

    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "header_type",
            "requisition_line",
            "staged_quantity",
            "paid",
            "approved_amount",
            "remarks",
        ]

    def validate_requisition_line(self, line):
        _validate_line_can_be_staged(line)
        today = timezone.localdate()
        if DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__date=today,
            requisition_line=line,
        ).exists():
            raise serializers.ValidationError(
                f"Requisition line {line.pk} is already added for today ({today})."
            )
        return line

    def validate(self, attrs):
        requisition_line = attrs.get("requisition_line")
        staged = attrs.get("staged_quantity")
        if staged is None:
            staged = requisition_line.requisition_quantity
        validate_staged_quantity(requisition_line, staged)
        attrs["staged_quantity"] = staged
        attrs["amount"] = staged_amount(requisition_line, staged)
        paid = attrs.get("paid", Decimal('0.00'))
        attrs["due"] = attrs["amount"] - paid
        if attrs["due"] < Decimal('0.00'):
            raise serializers.ValidationError("Due amount cannot be negative.")
        return attrs

    def create(self, validated_data):
        requisition_line = validated_data["requisition_line"]
        project = _get_line_project(requisition_line)
        today = timezone.localdate()
        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project,
        )
        return DailyRequisitionSummaryLineItem.objects.create(
            summary_header=header,
            **validated_data,
        )


class DailyRequisitionSummaryLineItemUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "summary_header",
            "header_type",
            "requisition_line",
            "staged_quantity",
            "paid",
            "approved_amount",
            "remarks",
        ]

    def validate(self, attrs):
        instance = self.instance
        line = attrs.get("requisition_line", instance.requisition_line)
        if "staged_quantity" in attrs or "requisition_line" in attrs:
            staged = attrs.get("staged_quantity")
            if staged is None:
                staged = instance.staged_quantity if "requisition_line" not in attrs and instance.staged_quantity is not None else line.requisition_quantity
            validate_staged_quantity(line, staged)
            attrs["staged_quantity"] = staged
            amount = staged_amount(line, staged)
            attrs["amount"] = amount
        else:
            amount = instance.amount if instance.amount is not None else (line.line_total or Decimal('0.00'))
        paid = attrs.get("paid", instance.paid if instance else Decimal('0.00'))

        attrs["due"] = amount - paid
        if attrs['due'] < Decimal('0.00'):
            raise serializers.ValidationError("Paid amount cannot exceed the staged amount.")
        return attrs


class AddLineItemToTodaySummarySerializer(serializers.Serializer):

    header_type = serializers.ChoiceField(choices=DailyRequisitionSummaryLineItem._meta.get_field("header_type").choices)
    requisition_line = serializers.PrimaryKeyRelatedField(queryset=LINE_QUERYSET)
    staged_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, required=False, allow_null=True)

    def validate_requisition_line(self, line):
        _validate_line_can_be_staged(line)

        today = timezone.localdate()
        already_exists = DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__date=today,
            requisition_line=line,
        ).exists()
        if already_exists:
            raise serializers.ValidationError(
                f"Requisition line {line.pk} is already added for today ({today})."
            )

        return line

    def validate(self, attrs):
        validate_staged_quantity(attrs["requisition_line"], attrs.get("staged_quantity"))
        return attrs

    def create(self, validated_data):
        requisition_line: RequisitionLineItem = validated_data["requisition_line"]
        header_type = validated_data["header_type"]
        added_by = validated_data.get("added_by")
        staged = validated_data.get("staged_quantity")
        if staged is None:
            staged = requisition_line.requisition_quantity
        project = _get_line_project(requisition_line)
        today = timezone.localdate()

        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project
        )

        amount = staged_amount(requisition_line, staged)
        line_item = DailyRequisitionSummaryLineItem.objects.create(
            summary_header=header,
            header_type=header_type,
            requisition_line=requisition_line,
            added_by=added_by,
            staged_quantity=staged,
            amount=amount,
            due=amount,
        )
        return line_item

    def to_representation(self, instance):
        return DailyRequisitionSummaryLineItemDetailSerializer(instance).data


class AddMultipleLineItemsToTodaySummarySerializer(serializers.Serializer):

    header_type = serializers.ChoiceField(
        choices=DailyRequisitionSummaryLineItem._meta.get_field("header_type").choices
    )
    requisition_lines = serializers.PrimaryKeyRelatedField(
        queryset=LINE_QUERYSET,
        many=True,
    )

    def validate_requisition_lines(self, lines):
        if not lines:
            raise serializers.ValidationError("At least one requisition line is required.")

        for line in lines:
            _validate_line_can_be_staged(line)

        projects = {_get_line_project(line).pk for line in lines}
        if len(projects) > 1:
            raise serializers.ValidationError(
                "All requisition lines must belong to the same project."
            )

        today = timezone.localdate()
        line_ids = [line.pk for line in lines]
        already_added = list(DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__date=today,
            requisition_line_id__in=line_ids,
        ).values_list("requisition_line_id", flat=True))
        if already_added:
            raise serializers.ValidationError(
                f"The following requisition lines are already added for today ({today}): {already_added}."
            )

        return lines

    def create(self, validated_data):
        lines = validated_data["requisition_lines"]
        header_type = validated_data["header_type"]
        added_by = validated_data.get("added_by")
        project = _get_line_project(lines[0])
        today = timezone.localdate()

        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project
        )

        # Each line keeps its own total; staging less is done afterwards, per line.
        created = DailyRequisitionSummaryLineItem.objects.bulk_create([
            DailyRequisitionSummaryLineItem(
                summary_header=header,
                header_type=header_type,
                requisition_line=line,
                added_by=added_by,
                staged_quantity=line.requisition_quantity,
                amount=line.line_total or Decimal("0"),
                due=line.line_total or Decimal("0"),
            )
            for line in lines
        ])
        return created

    def to_representation(self, instance):
        return DailyRequisitionSummaryLineItemDetailSerializer(instance, many=True).data
