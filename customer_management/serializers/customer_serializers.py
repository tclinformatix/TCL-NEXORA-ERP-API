from rest_framework import serializers

from accounting.tax_management.models import TaxType
from customer_management.models import (
    Customer, CustomerAddress, CustomerContact, CustomerGroup, CustomerType, PaymentTerm, PaymentTermInstallment,
)


def _name(obj, *attrs):
    if obj is None:
        return None
    for attr in attrs:
        value = getattr(obj, attr, None)
        if value:
            return value
    return str(obj)


class PaymentTermInstallmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTermInstallment
        fields = ['sequence', 'percent', 'due_days']


class PaymentTermSerializer(serializers.ModelSerializer):
    installments = PaymentTermInstallmentSerializer(many=True, read_only=True)

    class Meta:
        model = PaymentTerm
        fields = ['id', 'company', 'code', 'name', 'description', 'due_days', 'discount_percent', 'discount_days',
                  'is_active', 'installments', 'created_at', 'last_updated_at']
        read_only_fields = ['id', 'company', 'created_at', 'last_updated_at']


class CustomerGroupSerializer(serializers.ModelSerializer):
    default_payment_term_name = serializers.SerializerMethodField()
    ar_account_name = serializers.SerializerMethodField()
    customer_count = serializers.SerializerMethodField()

    class Meta:
        model = CustomerGroup
        fields = ['id', 'company', 'code', 'name', 'description', 'default_payment_term', 'default_payment_term_name',
                  'ar_account', 'ar_account_name', 'default_credit_limit', 'is_active', 'customer_count',
                  'created_at', 'last_updated_at']
        read_only_fields = ['id', 'company', 'created_at', 'last_updated_at']

    def get_default_payment_term_name(self, obj):
        return _name(obj.default_payment_term, 'name')

    def get_ar_account_name(self, obj):
        return f'{obj.ar_account.code} — {obj.ar_account.name}' if obj.ar_account else None

    def get_customer_count(self, obj):
        return obj.customers.count()

    def validate(self, attrs):
        company = self.context['company']
        for field in ('default_payment_term', 'ar_account'):
            value = attrs.get(field)
            if value is not None and value.company_id != company.pk:
                raise serializers.ValidationError({field: 'Must belong to the same company.'})
        return attrs


class CustomerContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerContact
        fields = ['id', 'name', 'designation', 'phone', 'email', 'is_primary']


class CustomerAddressSerializer(serializers.ModelSerializer):
    project_name = serializers.SerializerMethodField()

    class Meta:
        model = CustomerAddress
        fields = ['id', 'address_type', 'label', 'address_line', 'city', 'district', 'country', 'project',
                  'project_name', 'contact_person', 'contact_phone', 'is_default']

    def get_project_name(self, obj):
        return _name(obj.project, 'project_name')


class CustomerListSerializer(serializers.ModelSerializer):
    customer_group_name = serializers.SerializerMethodField()
    salesperson_name = serializers.SerializerMethodField()
    payment_term_name = serializers.SerializerMethodField()
    customer_type_display = serializers.CharField(source='get_customer_type_display', read_only=True)
    balance = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = ['id', 'company', 'customer_code', 'customer_name', 'trade_name', 'customer_type',
                  'customer_type_display', 'customer_group', 'customer_group_name', 'contact_no', 'email', 'bin_no',
                  'salesperson', 'salesperson_name', 'payment_term', 'payment_term_name', 'credit_limit',
                  'credit_hold', 'balance', 'is_active', 'created_at']

    def get_customer_group_name(self, obj):
        return _name(obj.customer_group, 'name')

    def get_salesperson_name(self, obj):
        return _name(obj.salesperson, 'employee_full_name')

    def get_payment_term_name(self, obj):
        return _name(obj.effective_payment_term, 'name')

    def get_balance(self, obj):
        balances = self.context.get('balances')
        if balances is None:
            return None
        return balances.get(str(obj.pk), 0)


class CustomerDetailSerializer(CustomerListSerializer):
    contacts = CustomerContactSerializer(many=True, read_only=True)
    addresses = CustomerAddressSerializer(many=True, read_only=True)
    default_tax_code_name = serializers.SerializerMethodField()
    ar_account_name = serializers.SerializerMethodField()
    currency_code = serializers.SerializerMethodField()
    intercompany_company_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()

    class Meta(CustomerListSerializer.Meta):
        fields = CustomerListSerializer.Meta.fields + [
            'website', 'tin_no', 'trade_license_no', 'currency', 'currency_code', 'default_tax_code',
            'default_tax_code_name', 'vds_applicable', 'ait_applicable', 'credit_hold_reason', 'ar_account',
            'ar_account_name', 'intercompany_company', 'intercompany_company_name', 'notes', 'contacts',
            'addresses', 'created_by_name', 'last_updated_at',
        ]

    def get_default_tax_code_name(self, obj):
        return _name(obj.default_tax_code, 'code')

    def get_ar_account_name(self, obj):
        return f'{obj.ar_account.code} — {obj.ar_account.name}' if obj.ar_account else None

    def get_currency_code(self, obj):
        return _name(obj.currency, 'code')

    def get_intercompany_company_name(self, obj):
        return _name(obj.intercompany_company, 'company_name')

    def get_created_by_name(self, obj):
        return _name(obj.created_by, 'employee_full_name')


class CustomerWriteSerializer(serializers.ModelSerializer):
    contacts = CustomerContactSerializer(many=True, required=False)
    addresses = CustomerAddressSerializer(many=True, required=False)

    class Meta:
        model = Customer
        fields = ['customer_name', 'trade_name', 'customer_type', 'customer_group', 'contact_no', 'email', 'website',
                  'tin_no', 'bin_no', 'trade_license_no', 'currency', 'salesperson', 'payment_term',
                  'default_tax_code', 'vds_applicable', 'ait_applicable', 'credit_limit', 'ar_account',
                  'intercompany_company', 'notes', 'is_active', 'contacts', 'addresses']

    def validate_customer_name(self, value):
        value = value.strip()
        company = self.context['company']
        clash = Customer.objects.filter(company=company, customer_name__iexact=value)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f'A customer named "{value}" already exists.')
        return value

    def validate_credit_limit(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError('Credit limit cannot be negative.')
        return value

    def validate(self, attrs):
        company = self.context['company']
        errors = {}
        for field in ('customer_group', 'payment_term', 'ar_account', 'default_tax_code', 'currency'):
            value = attrs.get(field)
            if value is not None and value.company_id != company.pk:
                errors[field] = 'Must belong to the same company.'
        tax = attrs.get('default_tax_code')
        if tax is not None and tax.tax_type != TaxType.VAT_OUTPUT:
            errors['default_tax_code'] = 'Choose an output VAT tax code.'
        salesperson = attrs.get('salesperson')
        if salesperson is not None and salesperson.company_reference_id != company.reference_id:
            errors['salesperson'] = 'The salesperson belongs to another company.'

        customer_type = attrs.get('customer_type', getattr(self.instance, 'customer_type', CustomerType.COMPANY))
        sister = attrs.get('intercompany_company', getattr(self.instance, 'intercompany_company', None))
        if customer_type == CustomerType.INTERCOMPANY:
            if sister is None:
                errors['intercompany_company'] = 'Pick the sister company this customer represents.'
            elif sister.pk == company.pk:
                errors['intercompany_company'] = 'A company cannot be its own inter-company customer.'
        elif sister is not None:
            errors['intercompany_company'] = 'Only an inter-company customer represents a sister company.'

        contacts = attrs.get('contacts')
        if contacts and sum(1 for c in contacts if c.get('is_primary')) > 1:
            errors['contacts'] = 'Only one contact can be primary.'
        addresses = attrs.get('addresses') or []
        for address in addresses:
            project = address.get('project')
            if project is not None and getattr(project.project_type, 'company_id', None) != company.pk:
                errors['addresses'] = 'A delivery site can only link to a project of this company.'
        for kind in ('BILLING', 'SHIPPING', 'SITE'):
            if sum(1 for a in addresses if a.get('address_type') == kind and a.get('is_default')) > 1:
                errors['addresses'] = f'Only one {kind.lower()} address can be the default.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def _replace_children(self, customer, contacts, addresses):
        if contacts is not None:
            customer.contacts.all().delete()
            CustomerContact.objects.bulk_create(
                [CustomerContact(customer=customer, **{k: v for k, v in c.items() if k != 'id'}) for c in contacts])
        if addresses is not None:
            customer.addresses.all().delete()
            CustomerAddress.objects.bulk_create(
                [CustomerAddress(customer=customer, **{k: v for k, v in a.items() if k != 'id'}) for a in addresses])

    def create(self, validated_data):
        contacts = validated_data.pop('contacts', None)
        addresses = validated_data.pop('addresses', None)
        customer = Customer.objects.create(**validated_data)
        self._replace_children(customer, contacts, addresses)
        return customer

    def update(self, instance, validated_data):
        contacts = validated_data.pop('contacts', None)
        addresses = validated_data.pop('addresses', None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        instance.save()
        self._replace_children(instance, contacts, addresses)
        return instance


class PaymentTermWriteSerializer(serializers.ModelSerializer):
    installments = PaymentTermInstallmentSerializer(many=True, required=False)

    class Meta:
        model = PaymentTerm
        fields = ['code', 'name', 'description', 'due_days', 'discount_percent', 'discount_days', 'is_active',
                  'installments']

    def validate_code(self, value):
        value = value.strip().upper()
        clash = PaymentTerm.objects.filter(company=self.context['company'], code__iexact=value)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f'Payment term {value} already exists.')
        return value

    def validate(self, attrs):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from customer_management.utils.payment_terms import validate_installments
        try:
            validate_installments(attrs.get('installments'))
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'installments': exc.messages})
        if attrs.get('discount_percent') and attrs.get('discount_days', 0) > attrs.get(
                'due_days', getattr(self.instance, 'due_days', 0)):
            raise serializers.ValidationError({'discount_days': 'The discount window cannot outlast the term.'})
        return attrs

    def _save_installments(self, term, installments):
        if installments is None:
            return
        term.installments.all().delete()
        PaymentTermInstallment.objects.bulk_create([
            PaymentTermInstallment(term=term, sequence=i, percent=row['percent'], due_days=row['due_days'])
            for i, row in enumerate(installments, start=1)])

    def create(self, validated_data):
        installments = validated_data.pop('installments', None)
        term = PaymentTerm.objects.create(**validated_data)
        self._save_installments(term, installments)
        return term

    def update(self, instance, validated_data):
        installments = validated_data.pop('installments', None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        instance.save()
        self._save_installments(instance, installments)
        return instance
