"""
Bulk upload spec: Customer.

Validation and commit both go through CustomerWriteSerializer, the same rules the customer form
uses. Group and payment term are given by code; the customer code is allocated on save.
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_BOOL, KIND_CHOICE, KIND_DECIMAL, KIND_LOOKUP, KIND_TEXT, BulkUploadSpec, ColumnSpec, ReferenceSpec, RowErrors,
)

from customer_management.models import CustomerGroup, CustomerType, PaymentTerm
from customer_management.serializers.customer_serializers import CustomerListSerializer, CustomerWriteSerializer


def _map(ctx, key, queryset):
    cache = ctx.cache.setdefault('_code_maps', {})
    if key not in cache:
        cache[key] = {str(obj.code).strip().lower(): obj for obj in queryset}
    return cache[key]


def load_groups(ctx):
    return [{'code': c, 'name': n} for c, n in CustomerGroup.objects.filter(
        company_id=ctx.company_id, is_active=True).order_by('code').values_list('code', 'name')]


def load_terms(ctx):
    return [{'code': c, 'name': n} for c, n in PaymentTerm.objects.filter(
        company_id=ctx.company_id, is_active=True).order_by('code').values_list('code', 'name')]


class CustomerBulkUploadSpec(BulkUploadSpec):
    key = 'customer'
    feature = 'customers'
    label = 'Customer'
    description = 'Create customers — one row per customer.'

    instructions = (
        'One row per customer. The customer code is generated automatically.',
        'Customer names must be unique within the company.',
        'Group and Payment Term are codes from the reference sheets; leave blank for none.',
    )

    columns = (
        ColumnSpec('customer_name', 'Customer Name', KIND_TEXT, required=True, width=32),
        ColumnSpec('customer_type', 'Type', KIND_CHOICE,
                   choices=tuple(v for v, _ in CustomerType.choices if v != CustomerType.INTERCOMPANY),
                   default=CustomerType.COMPANY, width=16, help_text='Inter-company customers are set up by hand.'),
        ColumnSpec('group_code', 'Group Code', KIND_LOOKUP, reference='groups', width=16),
        ColumnSpec('payment_term_code', 'Payment Term Code', KIND_LOOKUP, reference='terms', width=18),
        ColumnSpec('contact_no', 'Phone', KIND_TEXT, width=16),
        ColumnSpec('email', 'Email', KIND_TEXT, width=24),
        ColumnSpec('tin_no', 'TIN', KIND_TEXT, width=16),
        ColumnSpec('bin_no', 'BIN', KIND_TEXT, width=16),
        ColumnSpec('credit_limit', 'Credit Limit', KIND_DECIMAL, default=0, width=16),
        ColumnSpec('billing_address', 'Billing Address', KIND_TEXT, width=36),
        ColumnSpec('is_active', 'Active', KIND_BOOL, default=True, width=10),
    )

    references = (
        ReferenceSpec('groups', 'Ref - Customer Groups', load_groups),
        ReferenceSpec('terms', 'Ref - Payment Terms', load_terms),
    )

    unique_within_file = (('customer_name',),)

    def sample_row(self, ctx):
        return {'customer_name': 'Rupayan Developers Ltd', 'customer_type': CustomerType.COMPANY,
                'contact_no': '01700000000', 'credit_limit': 500000, 'billing_address': 'Gulshan, Dhaka',
                'is_active': True}

    def _serializer(self, ctx, row, errors):
        group = term = None
        if row.get('group_code'):
            group = _map(ctx, 'groups', CustomerGroup.objects.filter(company_id=ctx.company_id)).get(
                str(row['group_code']).strip().lower())
            if group is None:
                errors.add(f'Group "{row["group_code"]}" was not found for this company.', 'group_code')
        if row.get('payment_term_code'):
            term = _map(ctx, 'terms', PaymentTerm.objects.filter(company_id=ctx.company_id)).get(
                str(row['payment_term_code']).strip().lower())
            if term is None:
                errors.add(f'Payment term "{row["payment_term_code"]}" was not found.', 'payment_term_code')
        payload = {
            'customer_name': row.get('customer_name'),
            'customer_type': row.get('customer_type') or CustomerType.COMPANY,
            'customer_group': str(group.pk) if group else None,
            'payment_term': str(term.pk) if term else None,
            'contact_no': row.get('contact_no') or '', 'email': row.get('email') or '',
            'tin_no': row.get('tin_no') or '', 'bin_no': row.get('bin_no') or '',
            'credit_limit': row.get('credit_limit') or 0,
            'is_active': True if row.get('is_active') is None else row.get('is_active'),
        }
        if row.get('billing_address'):
            payload['addresses'] = [{'address_type': 'BILLING', 'address_line': row['billing_address'],
                                     'is_default': True}]
        return CustomerWriteSerializer(data=payload, context={'company': ctx.company})

    def validate_row(self, ctx, row, errors):
        serializer = self._serializer(ctx, row, errors)
        if not errors and not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        serializer = self._serializer(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=ctx.company, created_by=ctx.employee, last_updated_by=ctx.employee)

        from bulk_operations.utils.audit import log_bulk_action
        log_bulk_action(ctx.job, 'CREATE', instance, changes={'created': CustomerListSerializer(instance).data},
                        operation='Customer created via bulk upload')
        return instance, f'{instance.customer_code} — {instance.customer_name}'


customer_bulk_spec = register_spec(CustomerBulkUploadSpec())
