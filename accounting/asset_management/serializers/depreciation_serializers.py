from rest_framework import serializers
from accounting.asset_management.models import (
    AssetDepreciationBook, AssetDepreciationSchedule,
    AssetDepreciationRevision,
)


class AssetDepreciationBookListSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model  = AssetDepreciationBook
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'book_name', 'book_type', 'depreciation_method', 'convention',
            'cost_basis', 'salvage_value', 'useful_life_months',
            'current_book_value', 'accumulated_depreciation',
            'is_primary', 'is_active', 'is_closed', 'is_schedule_generated',
            'start_date', 'end_date',
        ]


class AssetDepreciationBookDetailSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)
    depreciable_base = serializers.SerializerMethodField()
    remaining_life_months = serializers.SerializerMethodField()

    class Meta:
        model  = AssetDepreciationBook
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'book_name', 'book_type', 'depreciation_method', 'convention',
            'cost_basis', 'salvage_value',
            'useful_life_months', 'useful_life_units', 'declining_balance_rate',
            'asset_account', 'accumulated_depreciation_account', 'depreciation_expense_account',
            'current_book_value', 'accumulated_depreciation', 'units_consumed',
            'is_primary', 'is_active', 'is_closed', 'is_schedule_generated',
            'currency', 'start_date', 'end_date',
            'depreciable_base', 'remaining_life_months',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'current_book_value', 'accumulated_depreciation', 'created_at', 'updated_at']

    def get_depreciable_base(self, obj):
        return str(obj.depreciable_base())

    def get_remaining_life_months(self, obj):
        return obj.remaining_life_months()


class AssetDepreciationBookCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model  = AssetDepreciationBook
        fields = [
            'book_name', 'book_type', 'depreciation_method', 'convention',
            'cost_basis', 'salvage_value',
            'useful_life_months', 'useful_life_units', 'declining_balance_rate',
            'asset_account', 'accumulated_depreciation_account', 'depreciation_expense_account',
            'is_primary', 'currency', 'start_date',
        ]

    def validate(self, data):
        method = data.get('depreciation_method')
        if method != 'UNITS_OF_PRODUCTION' and not data.get('useful_life_months'):
            raise serializers.ValidationError(
                {'useful_life_months': 'Required for time-based depreciation methods.'}
            )
        if method == 'UNITS_OF_PRODUCTION' and not data.get('useful_life_units'):
            raise serializers.ValidationError(
                {'useful_life_units': 'Required for Units of Production method.'}
            )
        return data

    def create(self, validated_data):
        book = super().create(validated_data)
        book.current_book_value = book.cost_basis
        book.save(update_fields=['current_book_value'])
        return book


class AssetDepreciationScheduleSerializer(serializers.ModelSerializer):
    period_name = serializers.CharField(source='period.name', read_only=True, default=None)

    class Meta:
        model  = AssetDepreciationSchedule
        fields = [
            'id', 'sequence_no', 'period', 'period_name',
            'period_start_date', 'period_end_date',
            'opening_book_value', 'depreciation_amount',
            'accumulated_depreciation', 'closing_book_value',
            'units_in_period',
            'is_posted', 'journal_entry', 'posted_at', 'posted_by_display_name',
            'is_revised', 'revised_amount', 'revised_at',
        ]
        read_only_fields = [
            'id', 'sequence_no', 'period_start_date', 'period_end_date',
            'opening_book_value', 'depreciation_amount',
            'accumulated_depreciation', 'closing_book_value',
            'is_posted', 'journal_entry', 'posted_at', 'posted_by_display_name',
        ]


class AssetDepreciationRevisionSerializer(serializers.ModelSerializer):
    effective_period_name = serializers.CharField(
        source='effective_from_period.name', read_only=True
    )

    class Meta:
        model  = AssetDepreciationRevision
        fields = [
            'id', 'book', 'revision_date', 'revision_type',
            'effective_from_period', 'effective_period_name',
            'previous_value', 'new_value',
            'reason', 'notes', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']


class AssetFinancialSummarySerializer(serializers.Serializer):
    """Compact financial snapshot of an asset across all its books."""

    id               = serializers.UUIDField(read_only=True)
    asset_code       = serializers.CharField(read_only=True)
    name             = serializers.CharField(read_only=True)
    status           = serializers.CharField(read_only=True)
    acquisition_cost = serializers.SerializerMethodField()
    books            = serializers.SerializerMethodField()
    total_revaluations = serializers.SerializerMethodField()
    total_impairments  = serializers.SerializerMethodField()

    def get_books(self, obj):
        return [
            {
                'book_id':                  str(b.id),
                'book_name':                b.book_name,
                'book_type':                b.book_type,
                'depreciation_method':      b.depreciation_method,
                'cost_basis':               str(b.cost_basis),
                'salvage_value':            str(b.salvage_value),
                'accumulated_depreciation': str(b.accumulated_depreciation),
                'current_book_value':       str(b.current_book_value),
                'is_closed':                b.is_closed,
                'useful_life_months':       b.useful_life_months,
                'remaining_life_months':    b.remaining_life_months(),
            }
            for b in obj.depreciation_books.filter(is_active=True)
        ]

    def get_acquisition_cost(self, obj):
        acq = getattr(obj, 'accounting_acquisition', None)
        return str(acq.total_cost) if acq else None

    def get_total_revaluations(self, obj):
        from django.db.models import Sum
        result = obj.accounting_revaluations.aggregate(total=Sum('adjustment_to_gross'))
        return str(result['total'] or 0)

    def get_total_impairments(self, obj):
        from django.db.models import Sum
        result = obj.accounting_impairments.aggregate(total=Sum('impairment_loss'))
        return str(result['total'] or 0)
