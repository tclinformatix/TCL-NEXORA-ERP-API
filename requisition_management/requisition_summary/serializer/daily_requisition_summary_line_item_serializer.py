from rest_framework import serializers
from django.utils import timezone
from ..models import DailyRequisitionSummaryLineItem, DailyRequisitionSummaryHeader
from requisition_management.models import RequisitionLineItem
from decimal import Decimal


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


class DailyRequisitionSummaryLineItemListSerializer(serializers.ModelSerializer):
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
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
        ]


class DailyRequisitionSummaryLineItemDetailSerializer(serializers.ModelSerializer):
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
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "header_type",
            "requisition_line",
            "paid",
            "approved_amount",
            "remarks",
        ]

    def validate_requisition_line(self, line):
        if not _get_line_project(line):
            raise serializers.ValidationError(
                "Requisition line must have a project work with an associated project."
            )
        if line.requisition.requisition_status != 'SUBMITTED':
            raise serializers.ValidationError(
                f"Requisition line {line.pk} cannot be added: its requisition must be in SUBMITTED status."
            )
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
        amount = requisition_line.line_total or Decimal('0.00')
        paid = attrs.get("paid", Decimal('0.00'))
        attrs["due"] = amount - paid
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
            "paid",
            "approved_amount",
            "remarks",
        ]

    def validate(self, attrs):
        instance = self.instance
        amount = instance.requisition_line.line_total or Decimal('0.00')
        paid = attrs.get("paid", instance.paid if instance else Decimal('0.00'))

        attrs["due"] = amount - paid
        if attrs['due'] < Decimal('0.00'):
            raise serializers.ValidationError("Due amount cannot be negative")
        return attrs


class AddLineItemToTodaySummarySerializer(serializers.Serializer):

    header_type = serializers.ChoiceField(choices=DailyRequisitionSummaryLineItem._meta.get_field("header_type").choices)
    requisition_line = serializers.PrimaryKeyRelatedField(queryset=RequisitionLineItem.objects.all())

    def validate_requisition_line(self, line):
        if not _get_line_project(line):
            raise serializers.ValidationError("Requisition line must have a project work with an associated project.")

        if line.requisition.requisition_status != 'SUBMITTED':
            raise serializers.ValidationError(
                f"Requisition line {line.pk} cannot be added: its requisition must be in SUBMITTED status."
            )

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

    def create(self, validated_data):
        requisition_line: RequisitionLineItem = validated_data["requisition_line"]
        header_type = validated_data["header_type"]
        added_by = validated_data.get("added_by")
        amount = requisition_line.line_total
        project = _get_line_project(requisition_line)
        today = timezone.localdate()

        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project
        )

        line_item = DailyRequisitionSummaryLineItem.objects.create(
            summary_header=header,
            header_type=header_type,
            requisition_line=requisition_line,
            added_by=added_by,
            amount = amount
        )
        return line_item

    def to_representation(self, instance):
        return DailyRequisitionSummaryLineItemDetailSerializer(instance).data


class AddMultipleLineItemsToTodaySummarySerializer(serializers.Serializer):

    header_type = serializers.ChoiceField(
        choices=DailyRequisitionSummaryLineItem._meta.get_field("header_type").choices
    )
    requisition_lines = serializers.PrimaryKeyRelatedField(
        queryset=RequisitionLineItem.objects.all(),
        many=True,
    )

    def validate_requisition_lines(self, lines):
        if not lines:
            raise serializers.ValidationError("At least one requisition line is required.")

        for line in lines:
            if not _get_line_project(line):
                raise serializers.ValidationError(
                    f"Requisition line {line.pk} must have a project work with an associated project."
                )
            if line.requisition.requisition_status != 'SUBMITTED':
                raise serializers.ValidationError(
                    f"Requisition line {line.pk} cannot be added: its requisition must be in SUBMITTED status."
                )

        projects = {_get_line_project(line).pk for line in lines}
        if len(projects) > 1:
            raise serializers.ValidationError(
                "All requisition lines must belong to the same project."
            )

        today = timezone.localdate()
        line_ids = [line.pk for line in lines]
        already_added = DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__date=today,
            requisition_line_id__in=line_ids,
        ).values_list("requisition_line_id", flat=True)
        if already_added:
            raise serializers.ValidationError(
                f"The following requisition lines are already added for today ({today}): {list(already_added)}."
            )

        return lines

    def create(self, validated_data):
        lines = validated_data["requisition_lines"]
        header_type = validated_data["header_type"]
        added_by = validated_data.get("added_by")
        amount = lines[0].line_total
        project = _get_line_project(lines[0])
        today = timezone.localdate()

        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project
        )

        created = DailyRequisitionSummaryLineItem.objects.bulk_create([
            DailyRequisitionSummaryLineItem(
                summary_header=header,
                header_type=header_type,
                requisition_line=line,
                added_by=added_by,
                amount=amount
            )
            for line in lines
        ])
        return created

    def to_representation(self, instance):
        return DailyRequisitionSummaryLineItemDetailSerializer(instance, many=True).data
