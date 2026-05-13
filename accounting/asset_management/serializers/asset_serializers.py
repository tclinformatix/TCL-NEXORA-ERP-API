"""
Read-only asset serializers for the accounting module.
Asset CRUD is managed in the asset_management app.
These serializers are used only for embedding asset context in responses.
"""
from rest_framework import serializers
from asset_management.models import Asset


class AssetMinimalSerializer(serializers.ModelSerializer):
    """Minimal read-only asset snapshot embedded in depreciation/event responses."""
    category_name = serializers.CharField(source='category.name', read_only=True)

    class Meta:
        model  = Asset
        fields = ['id', 'asset_code', 'name', 'status', 'category', 'category_name']
        read_only_fields = fields
