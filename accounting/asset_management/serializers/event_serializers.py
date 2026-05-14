from rest_framework import serializers
from accounting.asset_management.models import (
    AssetAcquisition, AssetDisposal, AssetRevaluation,
    AssetImpairment, AssetTransfer,
)


class AssetAcquisitionSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model  = AssetAcquisition
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'acquisition_date', 'purchase_price',
            'freight_cost', 'installation_cost', 'other_cost', 'total_cost',
            'journal_entry',
            'vendor_subsidiary_entity', 'vendor_name',
            'invoice_number', 'invoice_date',
            'notes', 'created_at',
        ]
        read_only_fields = ['id', 'total_cost', 'journal_entry', 'created_at']


class AssetDisposalSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model  = AssetDisposal
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'disposal_date', 'disposal_type',
            'gross_cost_at_disposal', 'accumulated_depreciation_at_disposal',
            'book_value_at_disposal', 'proceeds', 'gain_loss',
            'journal_entry',
            'buyer_subsidiary_entity', 'buyer_name',
            'notes', 'created_at',
        ]
        read_only_fields = [
            'id', 'gross_cost_at_disposal', 'accumulated_depreciation_at_disposal',
            'book_value_at_disposal', 'gain_loss', 'journal_entry', 'created_at',
        ]


class AssetRevaluationSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model  = AssetRevaluation
        fields = [
            'id', 'asset', 'asset_code', 'asset_name', 'book',
            'revaluation_date', 'revaluation_type',
            'previous_gross_value', 'new_gross_value', 'adjustment_to_gross',
            'previous_accumulated_depreciation', 'new_accumulated_depreciation', 'adjustment_to_accum_dep',
            'new_book_value',
            'journal_entry',
            'reason', 'created_at',
        ]
        read_only_fields = [
            'id', 'revaluation_type',
            'adjustment_to_gross', 'adjustment_to_accum_dep', 'new_book_value',
            'journal_entry', 'created_at',
        ]


class AssetImpairmentSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model  = AssetImpairment
        fields = [
            'id', 'asset', 'asset_code', 'asset_name', 'book',
            'impairment_date',
            'carrying_amount_before', 'recoverable_amount', 'impairment_loss',
            'journal_entry',
            'reason', 'created_at',
        ]
        read_only_fields = ['id', 'impairment_loss', 'journal_entry', 'created_at']


class AssetTransferSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model  = AssetTransfer
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'transfer_date',
            'from_location', 'to_location',
            'from_department', 'to_department',
            'from_custodian_name', 'to_custodian_name',
            'journal_entry',
            'notes', 'created_at',
        ]
        read_only_fields = ['id', 'journal_entry', 'created_at']
