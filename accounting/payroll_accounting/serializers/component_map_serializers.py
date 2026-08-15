"""
Serializers for PayrollComponentAccountMap and PayrollLocationCostCenterMap.

Both are simple lookup tables, so the classes stay thin. The validation that matters is
account type per component kind — an allowance mapped to a liability account produces a
voucher that balances but is nonsense, which is the worst kind of accounting error because
nothing downstream complains.
"""

from rest_framework import serializers

from accounting.payroll_accounting.models import (
    PayrollComponentAccountMap,
    PayrollComponentKind,
    PayrollLocationCostCenterMap,
)


# Which side of the accrual a component lands on, and therefore what its account must be.
_EXPENSE_KINDS = (
    PayrollComponentKind.ALLOWANCE,
    PayrollComponentKind.BONUS,
    PayrollComponentKind.OVERTIME,
)
_LIABILITY_KINDS = (
    PayrollComponentKind.DEDUCTION,
    PayrollComponentKind.TAX,
)


class PayrollComponentAccountMapListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)
    account_name = serializers.CharField(source='account.name', read_only=True, default=None)
    account_code = serializers.CharField(source='account.code', read_only=True, default=None)
    account_type = serializers.CharField(source='account.account_type', read_only=True, default=None)
    component_kind_display = serializers.CharField(source='get_component_kind_display', read_only=True, default=None)

    class Meta:
        model = PayrollComponentAccountMap
        fields = [
            'id', 'company', 'company_name',
            'component_kind', 'component_kind_display', 'component_ref_id', 'component_label',
            'account', 'account_name', 'account_code', 'account_type',
            'is_active', 'created_at', 'updated_at',
        ]


class _ComponentMapValidationMixin:
    def validate(self, attrs):
        errors = {}

        kind = attrs.get('component_kind') or getattr(self.instance, 'component_kind', None)
        account = attrs.get('account') or getattr(self.instance, 'account', None)
        company = attrs.get('company') or getattr(self.instance, 'company', None)

        if kind and account:
            label = dict(PayrollComponentKind.choices).get(kind, kind).lower()
            article = 'An' if label[:1] in 'aeiou' else 'A'
            if kind in _EXPENSE_KINDS and account.account_type not in ('EXPENSE', 'EXPENDITURE'):
                errors['account'] = (
                    f"{article} {label} is a cost to the company, so it must map to an expense "
                    f"account. '{account.code} {account.name}' is {account.account_type}."
                )
            elif kind in _LIABILITY_KINDS and account.account_type not in (
                'LIABILITY', 'EQUITY & LIABILITIES'
            ):
                errors['account'] = (
                    f"{article} {label} is withheld from the employee and owed onward, so it "
                    f"must map to a liability account. '{account.code} {account.name}' is "
                    f"{account.account_type}."
                )

        if company and account and account.company_id != company.id:
            errors['account'] = 'That account belongs to a different company.'

        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class PayrollComponentAccountMapCreateSerializer(_ComponentMapValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollComponentAccountMap
        fields = [
            'company', 'component_kind', 'component_ref_id', 'component_label',
            'account', 'is_active',
        ]


class PayrollComponentAccountMapUpdateSerializer(_ComponentMapValidationMixin, serializers.ModelSerializer):
    """
    ``company``, ``component_kind`` and ``component_ref_id`` are the identity of the row and
    are not writable — changing them would silently re-point a different HRM component's
    postings rather than editing this one.
    """

    class Meta:
        model = PayrollComponentAccountMap
        fields = ['component_label', 'account', 'is_active']


class PayrollLocationCostCenterMapListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, default=None)

    class Meta:
        model = PayrollLocationCostCenterMap
        fields = [
            'id', 'company', 'company_name',
            'location_reference_id', 'location_label',
            'cost_center', 'cost_center_name',
            'is_active', 'created_at', 'updated_at',
        ]


class _LocationMapValidationMixin:
    def validate(self, attrs):
        company = attrs.get('company') or getattr(self.instance, 'company', None)
        cost_center = attrs.get('cost_center') or getattr(self.instance, 'cost_center', None)
        if company and cost_center and cost_center.company_id not in (None, company.id):
            raise serializers.ValidationError(
                {'cost_center': 'That cost center belongs to a different company.'}
            )
        return attrs


class PayrollLocationCostCenterMapCreateSerializer(_LocationMapValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollLocationCostCenterMap
        fields = [
            'company', 'location_reference_id', 'location_label', 'cost_center', 'is_active',
        ]


class PayrollLocationCostCenterMapUpdateSerializer(_LocationMapValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollLocationCostCenterMap
        fields = ['location_label', 'cost_center', 'is_active']
