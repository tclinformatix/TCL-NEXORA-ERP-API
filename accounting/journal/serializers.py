from rest_framework import serializers
from ..models import CompanyAccountingConfig,Journal,JournalEntry,JournalLine
from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
from snapshot.models import EmployeeModelSnapshot
from system_manager.signatory_layer.models import ERPSignatoryApproval
from django.utils.timezone import localtime
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from .util_funcs.journal_entry_utils import JournalEntryUtils
from django.contrib.contenttypes.models import ContentType

################################## JournalLine Create Serializer ############################################
class JournalSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name',read_only=True)
    default_currency_name = serializers.CharField(source='default_currency.name',read_only=True)

    class Meta:
        model=Journal
        fields=['id','company','company_name','code','name','category','allow_manual','sequence_prefix','default_currency',
                'default_currency_name','required_fields','required_fields_values']
        read_only_fields = ['id', 'code', 'sequence_prefix']

    def validate(self, attrs):
        schema = attrs.get('required_fields') or (self.instance.required_fields if self.instance else {})
        values = attrs.get('required_fields_values') or (self.instance.required_fields_values if self.instance else {})

        if schema and not values:
            raise serializers.ValidationError({"For required field category, corresponding value is required"})
        if schema and values:
            for field, ftype in schema.items():
                val = values.get(field)
                if val is None:
                    raise serializers.ValidationError(
                        {"required_fields_values": f"'{field}' has no value provided."}
                    )
                if ftype == 'int' and not isinstance(val, int):
                    raise serializers.ValidationError(
                        {"required_fields_values": f"'{field}' must be an integer."}
                    )
                elif ftype == 'float' and not isinstance(val, float):
                    raise serializers.ValidationError(
                        {"required_fields_values": f"'{field}' must be of {ftype}."}
                    )
                elif isinstance(ftype, list) and val not in ftype:
                    raise serializers.ValidationError(
                        {"required_fields_values": f"'{field}' must be one of {ftype}."}
                    )
                elif ftype == 'string' and not isinstance(val, str):
                    raise serializers.ValidationError(
                        {"required_fields_values": f"'{field}' must be of {ftype}."}
                    )
        return attrs

################################## JournalLine Create Serializer ############################################
class JournalLineCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = JournalLine
        fields = [
            'entry', 'account', 'cost_center', 'description',
            'debit', 'credit', 'subsidiary_entity'
        ]
        extra_kwargs = {
            'subsidiary_entity': {'required': False, 'allow_null': True},
        }
    def validate(self, data):
        debit = data.get('debit') or 0
        credit = data.get('credit') or 0
        entry=data.get('entry')
        # TODO: Validate coa context, that account is being entried based on COA Context in journal entry.
        if entry.status != "DRAFT":
            raise serializers.ValidationError(f"Cannot add lines to this journal as it is a {entry.get_status_display()} journal. Make this journal a Draft entry to add lines into it")
        if debit < 0 or credit < 0:
            raise serializers.ValidationError("Debit/Credit cannot be negative.")
        if debit > 0 and credit > 0:
            raise serializers.ValidationError("A line cannot have both debit and credit > 0.")
        if debit == 0 and credit == 0:
            raise serializers.ValidationError("Provide a debit or a credit amount.")
        return data

################################## JournalLine Update Serializer ############################################
class JournalLineUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating journal lines."""
    
    class Meta:
        model = JournalLine
        fields = ['account', 'cost_center', 'description', 'debit', 'credit', 'subsidiary_entity']
        extra_kwargs = {
            'subsidiary_entity': {'required': False, 'allow_null': True},
        }

    def validate(self, data):
        """Validate debit/credit amounts."""
        # Get current or new values
        debit = data.get('debit', self.instance.debit if self.instance else 0) or 0
        credit = data.get('credit', self.instance.credit if self.instance else 0) or 0
        
        # Validate amounts
        if debit < 0 or credit < 0:
            raise serializers.ValidationError("Debit and credit amounts cannot be negative.")
        
        if debit > 0 and credit > 0:
            raise serializers.ValidationError("A line cannot have both debit and credit amounts.")
        
        if debit == 0 and credit == 0:
            raise serializers.ValidationError("Either debit or credit amount must be provided.")
        
        return data
    
    def validate(self, attrs):
        from django.contrib.contenttypes.models import ContentType

        status = self.instance.entry.status.lower()
        if status == 'draft':
            return attrs
        elif status in ['posted','reversed','archived']:
            raise serializers.ValidationError(f"Journal Entry cannot be eddited as status is in {status}.")
        else:
            #submitted status
            request = self.context.get('request')
            employee = EmployeeModelSnapshot.objects.filter(employee_id=request.user.employee_id).first()
            content_type = ContentType.objects.get_for_model(self.instance.entry)
            if ERPSignatoryApproval.can_employee_action_now(employee,self.instance.entry,allow_time=False)[0] or ERPSignatoryApproval._is_last_layer_signatory(employee,content_type,self.instance.entry.pk):
                return attrs
            raise serializers.ValidationError(f"You are now allowed to edit now.")

################################## JournalLine Serializer ############################################
class JournalLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source='account.code', read_only=True)
    account_name = serializers.CharField(source='account.name', read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)

    class Meta:
        model = JournalLine
        fields = [
            'id', 'line_no', 'account', 'account_code', 'account_name',
            'cost_center', 'cost_center_name', 'description', 'debit', 'credit',
            # Subsidiary (sub-ledger / party) tag
            'subsidiary_entity', 'subsidiary_entity_type', 'subsidiary_code', 'subsidiary_name',
        ]
        read_only_fields = [
            'id', 'account_code', 'account_name', 'cost_center_name',
            'subsidiary_entity_type', 'subsidiary_code', 'subsidiary_name',
        ]

################################## JournalDetailSerializer ############################################

class JournalEntryDetailSerializer(serializers.ModelSerializer):
    journal_code = serializers.CharField(source='journal.code', read_only=True)
    journal_name = serializers.CharField(source='journal.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    period_name = serializers.CharField(source='period.name', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    lines = JournalLineSerializer(many=True, read_only=True)
    total_debit = serializers.SerializerMethodField()
    total_credit = serializers.SerializerMethodField()
    external_model_name = serializers.SerializerMethodField()
    source_document = serializers.SerializerMethodField()
    related_documents = serializers.SerializerMethodField()
    hrm_documents = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()

    class Meta:
        model = JournalEntry
        fields = [
            'id','company','company_name','journal','journal_code','journal_name','date',
            'period','period_name','doc_no','status','reference','narration','currency',
            'currency_code','external_model_content_type',
            'external_id','external_object_display','external_model_name','reversal_of','coa_entity_type',
            'coa_entity_id','coa_entity_name','reference_id',
            'is_system_generated','system_source','source_document','related_documents',
            'hrm_documents',
            'total_debit','total_credit','can_resubmit',
            'lines','signatory_details','signatory_history',
        ]

    def get_source_document(self, obj):
        from accounting.utility_funcs.source_link_resolver import resolve_source_document
        return resolve_source_document(obj)

    def get_related_documents(self, obj):
        from accounting.utility_funcs.source_link_resolver import resolve_related_documents
        return resolve_related_documents(obj)

    def get_hrm_documents(self, obj):
        """
        The HRM documents a payroll voucher covers — the first page of them, and the total.

        A consolidated backfill voucher can cover five hundred loans. Serialising all of
        them into every detail response would make the page slower for the ninety-nine
        percent of vouchers that cover one thing, so the panel gets a preview and
        ``journal-entry/{id}/hrm-documents/`` pages through the rest.
        """
        from accounting.utility_funcs.source_link_resolver import (
            HRM_DOCUMENT_PREVIEW_LIMIT, hrm_document_count, hrm_document_descriptors,
        )
        total = hrm_document_count(obj)
        if not total:
            return {'count': 0, 'preview_limit': HRM_DOCUMENT_PREVIEW_LIMIT, 'results': []}
        return {
            'count': total,
            'preview_limit': HRM_DOCUMENT_PREVIEW_LIMIT,
            'results': hrm_document_descriptors(obj),
        }

    def get_can_resubmit(self,obj):
        try:
            if obj.status.lower() in ['submitted','resubmitted','posted','reversed','archived']: 
                return False
            elif obj.can_resubmit:
                return True
            else:
                return False
        except ContentType.DoesNotExist:
            return False

    def get_total_debit(self, obj):
        return sum(line.debit for line in obj.lines.all())

    def get_total_credit(self, obj):
        return sum(line.credit for line in obj.lines.all())

    def get_external_model_name(self, obj):
        if obj.external_model_content_type:
            return obj.external_model_content_type.model
        return None

    def get_signatory_details(self, obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self, obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)

################################## JournalEntry Create Serializer ############################################
class JournalEntryCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'date', 'period', 'currency',
            'reference', 'narration', 
            'external_model_content_type', 'external_id', 'external_object_display',  # Updated
            'coa_entity_type', 'coa_entity_id', 'coa_entity_name','reference_id',
        ]
        read_only_fields = ['id']

    def validate(self, data):
        # company scope sanity
        company = data['company']
        journal = data['journal']
        if journal.company_id != company.id:
            raise serializers.ValidationError("Journal must belong to the same company.")

        # period status check (simple)
        period = data['period']
        if getattr(period, 'status', 'OPEN') != 'OPEN':
            raise serializers.ValidationError("Fiscal period is not OPEN.")

        # COA type policy (simple rule: SINGLE -> no entity fields)
        cfg = CompanyAccountingConfig.objects.filter(company=company).first()
        if cfg and cfg.coa_type == 'SINGLE':
            data['coa_entity_type'] = ''
            data['coa_entity_id'] = ''
            data['reference_id'] = ''
        # In multiple COA policy, Must include COA Context
        elif cfg and cfg.coa_type=='MULTIPLE':
            if data['coa_entity_type'] == '' or data['coa_entity_id'] == '' or data['reference_id'] == '':
                raise serializers.ValidationError("COA context is necessary as company follows multiple COA configuration.")

        # Validate external integration fields  # NEW
        external_ct = data.get('external_model_content_type')
        external_id = data.get('external_id')
        
        if external_ct and not external_id:
            raise serializers.ValidationError(
                "external_id is required when external_model_content_type is provided"
            )
        if external_id and not external_ct:
            raise serializers.ValidationError(
                "external_model_content_type is required when external_id is provided"
            )

        return data

    def create(self, validated):
        entry = JournalEntry.objects.create(**validated, status='DRAFT')
        return entry

################################## JournalEntry Update Serializer ############################################
class JournalEntryUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = JournalEntry
        fields = [
            'journal', 'date', 'period', 'currency',
            'reference', 'narration','coa_entity_type',
            'coa_entity_id','reference_id','external_id'
        ]
    
    def validate(self, attrs):
        from django.contrib.contenttypes.models import ContentType
        instance = self.instance
        if instance.status != 'DRAFT':
            raise serializers.ValidationError(
                f"Cannot update journal entry. "
                f"Status is {instance.get_status_display()}. "
                "Only DRAFT entries can be updated."
            )
        
        journal = attrs.get('journal', instance.journal)
        if journal.company.id != instance.company.id:
            raise serializers.ValidationError(
                "Journal must belong to the same company."
            )
        
        period = attrs.get('period', instance.period)
        if getattr(period, 'status', 'OPEN') != 'OPEN':
            raise serializers.ValidationError(
                "Fiscal period is not OPEN."
            )

        # COA type policy (simple rule: SINGLE -> no entity fields)
        cfg = CompanyAccountingConfig.objects.filter(company=instance.company).first()
        if cfg and cfg.coa_type == 'SINGLE':
            attrs['coa_entity_type'] = ''
            attrs['coa_entity_id'] = ''
            attrs['reference_id'] = ''
        # In multiple COA policy, Must include COA Context
        elif cfg and cfg.coa_type=='MULTIPLE':
            if attrs['coa_entity_type'] == '' or attrs['coa_entity_id'] == '' or attrs['reference_id'] == '':
                raise serializers.ValidationError("COA context is necessary as company follows multiple COA configuration.")

        status = instance.status.lower()
        if status == 'draft':
            return attrs
        elif status in ['posted','reversed','archived']:
            raise serializers.ValidationError(f"Journal Entry cannot be eddited as status is in {status}.")
        else:
            #submitted status
            request = self.context.get('request')
            employee = EmployeeModelSnapshot.objects.filter(
                employee_id=request.user.employee_id
                ).first()
            content_type = ContentType.objects.get_for_model(instance)
            if ERPSignatoryApproval.can_employee_action_now(employee,self.instance,allow_time=False)[0] or ERPSignatoryApproval._is_last_layer_signatory(employee,content_type,self.instance.pk):
                return attrs
            raise serializers.ValidationError(f"You are now allowed to edit now.")

################################## JournalEntry Serializer ############################################
class JournalEntryListSerializer(serializers.ModelSerializer):
    journal_code = serializers.CharField(source='journal.code', read_only=True)
    journal_name = serializers.CharField(source='journal.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    period_name   = serializers.CharField(source='period.name', read_only=True)
    line_count = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    can_be_resubmitted = serializers.SerializerMethodField()
    total_debit = serializers.SerializerMethodField()
    total_credit = serializers.SerializerMethodField()

    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'journal_code', 'journal_name',
            'date', 'period', 'period_name','doc_no', 'status',
            'status_display','currency_code',
            'line_count','total_debit','total_credit','can_be_resubmitted',
            'is_system_generated','system_source','created_at',
        ]
    def get_status_display(self,obj):
        return obj.get_status_display()

    def get_line_count(self, obj):
        return obj.lines.count()

    def get_can_be_resubmitted(self,obj):
        # Reads the flag the entry already carries rather than rebuilding a JournalEntryUtils
        # per row. That constructor resolves the user's companies over the network, so a page
        # of twenty vouchers made twenty of those calls to answer a question the row itself
        # already holds. `can_resubmit_journal` is the same two conditions.
        if obj.status.lower() in ('submitted', 'resubmitted', 'posted', 'reversed', 'archived'):
            return False
        return bool(obj.can_resubmit)

    def get_total_debit(self, obj):
        return sum(line.debit for line in obj.lines.all())

    def get_total_credit(self, obj):
        return sum(line.credit for line in obj.lines.all())
    

class JournalEntrySerializer(serializers.ModelSerializer):
    journal_code = serializers.CharField(source='journal.code', read_only=True)
    journal_name = serializers.CharField(source='journal.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    period_name   = serializers.CharField(source='period.name', read_only=True)
    lines = JournalLineSerializer(many=True, read_only=True)
    can_submit = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    # Add display field for external model  # NEW
    external_model_name = serializers.SerializerMethodField(read_only=True)
    source_document = serializers.SerializerMethodField(read_only=True)
    related_documents = serializers.SerializerMethodField(read_only=True)
    hrm_documents = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'journal_code', 'journal_name',
            'date', 'period', 'period_name',
            'doc_no', 'status', 'reference', 'narration',
            'currency', 'currency_code',
            'external_model_content_type', 'external_id', 'external_object_display', 'external_model_name',  # Updated
            'is_system_generated', 'system_source', 'source_document', 'related_documents',
            'hrm_documents',
            'reversal_of',
            'coa_entity_type', 'coa_entity_id','coa_entity_name', 'reference_id',
            'can_submit','can_resubmit','can_reverse',
            'created_at',
            'lines','signatory_details','signatory_history'
        ]
        read_only_fields = [
            'id', 'doc_no', 'status',
            'journal_code', 'journal_name', 'currency_code', 'period_name',
            'external_model_name', 'is_system_generated', 'system_source',
        ]

    def get_source_document(self, obj):
        from accounting.utility_funcs.source_link_resolver import resolve_source_document
        return resolve_source_document(obj)

    def get_related_documents(self, obj):
        from accounting.utility_funcs.source_link_resolver import resolve_related_documents
        return resolve_related_documents(obj)

    def get_hrm_documents(self, obj):
        """See ``JournalEntryDetailSerializer.get_hrm_documents`` — a preview and a count,
        because a consolidated payroll voucher can cover hundreds of HRM documents."""
        from accounting.utility_funcs.source_link_resolver import (
            HRM_DOCUMENT_PREVIEW_LIMIT, hrm_document_count, hrm_document_descriptors,
        )
        total = hrm_document_count(obj)
        if not total:
            return {'count': 0, 'preview_limit': HRM_DOCUMENT_PREVIEW_LIMIT, 'results': []}
        return {
            'count': total,
            'preview_limit': HRM_DOCUMENT_PREVIEW_LIMIT,
            'results': hrm_document_descriptors(obj),
        }

    def get_can_submit(self,obj):
        if obj.status.lower() == 'draft' and not obj.can_resubmit:
            return True
        return False
    
    def get_external_model_name(self, obj):
        """Get human-readable name of external model"""
        if obj.external_model_content_type:
            return obj.external_model_content_type.model
        return None

    def get_signatory_details(self, obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self, obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
    
    def get_can_resubmit(self,obj):
        if obj.can_resubmit:
            return True
        return False

    def get_can_reverse(self,obj):
        if obj.status == 'POSTED':
            return True
        return False