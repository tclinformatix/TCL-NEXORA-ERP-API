from rest_framework import serializers
from accounting.asset_management.models import AssetCategoryGLConfig


class AssetCategoryGLConfigListSerializer(serializers.ModelSerializer):
    category_name   = serializers.CharField(source='category.name', read_only=True)
    category_prefix = serializers.CharField(source='category.code_prefix', read_only=True)
    asset_account_name = serializers.CharField(source='asset_account.name', read_only=True)
    asset_account_code = serializers.CharField(source='asset_account.code', read_only=True, default=None)
    accumulated_depreciation_account_name = serializers.CharField(source='accumulated_depreciation_account.name', read_only=True, default=None)
    accumulated_depreciation_account_code = serializers.CharField(source='accumulated_depreciation_account.code', read_only=True, default=None)
    depreciation_expense_account_name = serializers.CharField(source='depreciation_expense_account.name', read_only=True, default=None)
    depreciation_expense_account_code = serializers.CharField(source='depreciation_expense_account.code', read_only=True, default=None)
    impairment_loss_account_name = serializers.CharField(source='impairment_loss_account.name', read_only=True, default=None)
    impairment_loss_account_code = serializers.CharField(source='impairment_loss_account.code', read_only=True, default=None)
    gain_on_disposal_account_name = serializers.CharField(source='gain_on_disposal_account.name', read_only=True, default=None)
    gain_on_disposal_account_code = serializers.CharField(source='gain_on_disposal_account.code', read_only=True, default=None)
    loss_on_disposal_account_name = serializers.CharField(source='loss_on_disposal_account.name', read_only=True, default=None)
    loss_on_disposal_account_code = serializers.CharField(source='loss_on_disposal_account.code', read_only=True, default=None)
    revaluation_surplus_account_name = serializers.CharField(source='revaluation_surplus_account.name', read_only=True, default=None)
    revaluation_surplus_account_code = serializers.CharField(source='revaluation_surplus_account.code', read_only=True, default=None)

    class Meta:
        model  = AssetCategoryGLConfig
        fields = [
            'id', 'category', 'category_name', 'category_prefix',
            'asset_account', 'asset_account_name', 'asset_account_code',
            'accumulated_depreciation_account', 'accumulated_depreciation_account_name', 'accumulated_depreciation_account_code',
            'depreciation_expense_account', 'depreciation_expense_account_name', 'depreciation_expense_account_code',
            'impairment_loss_account', 'impairment_loss_account_name', 'impairment_loss_account_code',
            'gain_on_disposal_account', 'gain_on_disposal_account_name', 'gain_on_disposal_account_code',
            'loss_on_disposal_account', 'loss_on_disposal_account_name', 'loss_on_disposal_account_code',
            'revaluation_surplus_account', 'revaluation_surplus_account_name', 'revaluation_surplus_account_code',
            'created_at',
        ]


class AssetCategoryGLConfigDetailSerializer(serializers.ModelSerializer):
    category_name   = serializers.CharField(source='category.name', read_only=True)
    category_prefix = serializers.CharField(source='category.code_prefix', read_only=True)

    asset_account_name                    = serializers.CharField(source='asset_account.name', read_only=True)
    accumulated_depreciation_account_name = serializers.CharField(
        source='accumulated_depreciation_account.name', read_only=True, default=None
    )
    depreciation_expense_account_name     = serializers.CharField(
        source='depreciation_expense_account.name', read_only=True, default=None
    )
    impairment_loss_account_name          = serializers.CharField(
        source='impairment_loss_account.name', read_only=True, default=None
    )
    gain_on_disposal_account_name         = serializers.CharField(
        source='gain_on_disposal_account.name', read_only=True, default=None
    )
    loss_on_disposal_account_name         = serializers.CharField(
        source='loss_on_disposal_account.name', read_only=True, default=None
    )
    revaluation_surplus_account_name      = serializers.CharField(
        source='revaluation_surplus_account.name', read_only=True, default=None
    )

    class Meta:
        model  = AssetCategoryGLConfig
        fields = [
            'id', 'category', 'category_name', 'category_prefix',
            'asset_account', 'asset_account_name',
            'accumulated_depreciation_account', 'accumulated_depreciation_account_name',
            'depreciation_expense_account', 'depreciation_expense_account_name',
            'impairment_loss_account', 'impairment_loss_account_name',
            'gain_on_disposal_account', 'gain_on_disposal_account_name',
            'loss_on_disposal_account', 'loss_on_disposal_account_name',
            'revaluation_surplus_account', 'revaluation_surplus_account_name',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class AssetCategoryGLConfigCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model  = AssetCategoryGLConfig
        fields = [
            'category',
            'asset_account',
            'accumulated_depreciation_account',
            'depreciation_expense_account',
            'impairment_loss_account',
            'gain_on_disposal_account',
            'loss_on_disposal_account',
            'revaluation_surplus_account',
        ]

    def validate_category(self, value):
        company = self.context.get('company')
        if company and value.company_id != company.id:
            raise serializers.ValidationError(
                "Asset category does not belong to this company."
            )
        if AssetCategoryGLConfig.objects.filter(category=value).exists():
            raise serializers.ValidationError(
                f"GL config already exists for category '{value}'."
            )
        return value


class AssetCategoryGLConfigUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model  = AssetCategoryGLConfig
        fields = [
            'asset_account',
            'accumulated_depreciation_account',
            'depreciation_expense_account',
            'impairment_loss_account',
            'gain_on_disposal_account',
            'loss_on_disposal_account',
            'revaluation_surplus_account',
        ]
