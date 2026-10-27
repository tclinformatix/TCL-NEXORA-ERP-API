"""
One-row-per-company configuration models (sales, production, inter-company accounting) share the
same API: read the company's row, create or update it in one call.

    class SalesConfigViewSet(CompanyConfigViewSetMixin, viewsets.ViewSet):
        config_model = SalesAccountingConfig
        serializer_class = SalesAccountingConfigSerializer

        @require_hrm_permission('sales-configuration', 'view')
        @action(detail=False, methods=['GET'], url_path='fetch', ...)
        def fetch(self, request):
            return self.read_config(request)
"""
from rest_framework import serializers, status as STATUS
from rest_framework.response import Response

from system_manager.utils.document_api import CompanyScopedViewSetMixin

_NOT_LABELLED = ('company', 'last_updated_by')

# Account.account_type values per balance-sheet / P&L side. Charts use both spellings
# (REVENUE and INCOME, LIABILITY and EQUITY & LIABILITIES), so a group lists all of them.
ACCOUNT_GROUPS = {
    'asset': ('ASSET',),
    'liability': ('LIABILITY', 'EQUITY & LIABILITIES'),
    'income': ('REVENUE', 'INCOME'),
    'expense': ('EXPENSE', 'EXPENDITURE'),
}


def account_types_for(groups):
    return [t for group in groups for t in ACCOUNT_GROUPS[group]]


def _label(obj):
    code = getattr(obj, 'code', None) or getattr(obj, 'short_name', None)
    name = (getattr(obj, 'name', None) or getattr(obj, 'cost_center_name', None)
            or getattr(obj, 'item_name', None) or str(obj))
    return f'{code} — {name}' if code else name


class CompanyConfigSerializer(serializers.ModelSerializer):
    """
    Adds ``<fk>_name`` for every related field and refuses records of another company.

    ``account_groups`` maps an account field to the ACCOUNT_GROUPS it may hold, e.g.
    ``{'ar_account': ('asset',)}``; the same map filters the form's account dropdowns.
    """
    account_groups = {}

    @classmethod
    def account_rules(cls):
        return {field: account_types_for(groups) for field, groups in cls.account_groups.items()}

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for field in instance._meta.concrete_fields:
            if field.is_relation and field.name not in _NOT_LABELLED:
                related = getattr(instance, field.name)
                data[f'{field.name}_name'] = _label(related) if related is not None else None
        return data

    def validate(self, attrs):
        company = self.context.get('company') or getattr(self.instance, 'company', None)
        errors = {}
        for name, value in attrs.items():
            owner_id = getattr(value, 'company_id', None)
            if name != 'company' and owner_id and company is not None and str(owner_id) != str(company.pk):
                errors[name] = 'Must belong to the same company.'
            allowed = self.account_rules().get(name)
            if allowed and value is not None and name not in errors and value.account_type not in allowed:
                errors[name] = f'{value.code} is a {value.account_type} account; expected {" / ".join(allowed)}.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class CompanyConfigViewSetMixin(CompanyScopedViewSetMixin):
    config_model = None
    serializer_class = None

    def read_config(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            config = self.config_model.objects.filter(company=company).first()
            data = self.serializer_class(config).data if config else None
            return Response({'data': data}, status=STATUS.HTTP_200_OK)
        except Exception as exc:
            return self.error(exc)

    def config_lookups(self, company):
        """Options for the config form. Override to add module-specific lists."""
        from django.db.models import Q
        from accounting.models import Account, Journal
        from cost_center.models import CostCenter
        return {
            'accounts': list(Account.objects.filter(company=company, is_active=True, is_header=False)
                             .order_by('code').values('id', 'code', 'name', 'account_type')),
            'journals': list(Journal.objects.filter(company=company).order_by('name')
                             .values('id', 'name', 'category')),
            'cost_centers': list(CostCenter.objects.filter(Q(company=company) | Q(cost_center_type__company=company))
                                 .distinct().order_by('cost_center_name').values('id', 'cost_center_name', 'short_name')),
            'account_rules': self.serializer_class.account_rules() if self.serializer_class else {},
        }

    def read_lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': self.config_lookups(company)}, status=STATUS.HTTP_200_OK)
        except Exception as exc:
            return self.error(exc)

    def save_config(self, request):
        try:
            payload = request.data.copy()
            company = self.company_for(payload.get('company'))
            config = self.config_model.objects.filter(company=company).first()
            before = self.serializer_class(config).data if config else {}
            serializer = self.serializer_class(
                instance=config, data=payload, partial=config is not None, context={'company': company})
            serializer.is_valid(raise_exception=True)
            saved = serializer.save(company=company, last_updated_by=self.employee)
            after = self.serializer_class(saved).data
            self.audit('UPDATE' if config else 'CREATE', saved, operation='save configuration',
                       changes=self.diff(before, after))
            return Response({'message': 'Configuration saved.', 'data': after},
                            status=STATUS.HTTP_200_OK)
        except Exception as exc:
            return self.error(exc)
