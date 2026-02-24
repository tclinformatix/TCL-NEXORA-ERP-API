from rest_framework import serializers
from ..models import CompanyAccountingConfig,Journal,JournalEntry,JournalLine
from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
from snapshot.models import EmployeeModelSnapshot
from system_manager.signatory_layer.models import ERPSignatoryApproval
from django.utils.timezone import localtime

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
            'debit', 'credit'
        ]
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
        fields = ['account', 'cost_center', 'description', 'debit', 'credit']
    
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
            'cost_center', 'cost_center_name', 'description', 'debit', 'credit'
        ]
        read_only_fields = ['id', 'account_code', 'account_name', 'cost_center_name']


################################## JournalEntry Create Serializer ############################################
class JournalEntryCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'date', 'period', 'currency',
            'reference', 'narration', 
            'external_model_content_type', 'external_id', 'external_object_display',  # Updated
            'coa_entity_type', 'coa_entity_id', 'reference_id',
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
            'reference', 'narration'
        ]
    
    def validate(self, data):
        """Validate update data - only for DRAFT entries."""
        instance = self.instance
        
        # Only DRAFT entries can be updated
        if instance.status != 'DRAFT':
            raise serializers.ValidationError(
                f"Cannot update journal entry. "
                f"Status is {instance.get_status_display()}. "
                "Only DRAFT entries can be updated."
            )
        
        # If journal is being changed, validate it belongs to same company
        journal = data.get('journal', instance.journal)
        if journal.company.id != instance.company.id:
            raise serializers.ValidationError(
                "Journal must belong to the same company."
            )
        
        # If period is being changed, validate it's OPEN
        period = data.get('period', instance.period)
        if getattr(period, 'status', 'OPEN') != 'OPEN':
            raise serializers.ValidationError(
                "Fiscal period is not OPEN."
            )
        
        return data
    
    def validate(self, attrs):
        from django.contrib.contenttypes.models import ContentType

        status = self.instance.status.lower()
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
            content_type = ContentType.objects.get_for_model(self.instance)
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
    signatory_details = serializers.SerializerMethodField()

    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'journal_code', 'journal_name',
            'date', 'period', 'period_name','doc_no', 'status','currency_code',
            'line_count','signatory_details'
        ]

    def get_line_count(self, obj):
        return obj.lines.count()

    def get_signatory_details(self, obj):
        from django.contrib.contenttypes.models import ContentType
        try:
            signatory_details = {}
            content_type = ContentType.objects.get_for_model(obj)

            approvals = ERPSignatoryApproval.objects.select_related('layer','action_by').prefetch_related('role_approvers').filter(task_content_type=content_type,task_object_id=obj.pk).order_by('-sequence')
            for approval in approvals:
                approver = approval.role_approvers.first()
                signatory_details[approval.sequence] = {
                    'sequence_no':approval.sequence,
                    'status':approval.status,
                    'role':approval.role_type,
                    'sequence_approver_informtion':
                    {
                        'id':approver.employee_id,
                        'full_name':approver.employee_full_name,
                        'department_name':approver.employee_department_name,
                        'designation_title':approver.employee_designation_title,
                    },
                    'action_by_information':
                    {
                        'full_name':approval.action_by.employee_full_name,
                        'id':approval.action_by.employee_id,
                        'department_name':approval.action_by.employee_department_name,
                        'designation_title':approval.action_by.employee_designation_title
                    } if approval.action_by else {},
                    'action_at':localtime(approval.action_at).strftime("%d-%m-%Y %I-%M-%S %p"),
                    'extra_informations':
                    {
                        'original_approver_employee_id':approval.approver_employee_id,
                        'original_approver_name':approval.approver_name,
                        'original_approver_company':approval.approver_company,
                        'original_action_by_employee_id':approval.action_by_employee_id,
                        'original_action_by_name':approval.action_by_name
                    }
                    
                    
                }
            return signatory_details

        except Exception as e:
            raise serializers.ValidationError(f"Error Retrieving signatory details: {str(e)}")
    

class JournalEntrySerializer(serializers.ModelSerializer):
    journal_code = serializers.CharField(source='journal.code', read_only=True)
    journal_name = serializers.CharField(source='journal.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    period_name   = serializers.CharField(source='period.name', read_only=True)
    lines = JournalLineSerializer(many=True, read_only=True)
    signatory_details = serializers.SerializerMethodField()
    
    # Add display field for external model  # NEW
    external_model_name = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'journal_code', 'journal_name',
            'date', 'period', 'period_name',
            'doc_no', 'status', 'reference', 'narration',
            'currency', 'currency_code',
            'external_model_content_type', 'external_id', 'external_object_display', 'external_model_name',  # Updated
            'reversal_of',
            'coa_entity_type', 'coa_entity_id', 'reference_id',
            'lines','signatory_details'
        ]
        read_only_fields = [
            'id', 'doc_no', 'status',
            'journal_code', 'journal_name', 'currency_code', 'period_name',
            'external_model_name',  
        ]
    
    def get_external_model_name(self, obj): 
        """Get human-readable name of external model"""
        if obj.external_model_content_type:
            return obj.external_model_content_type.model
        return None

    def get_signatory_details(self, obj):
        from django.contrib.contenttypes.models import ContentType
        try:
            signatory_details = {}
            content_type = ContentType.objects.get_for_model(obj)
            approvals = ERPSignatoryApproval.objects.select_related('layer','action_by').prefetch_related('role_approvers').filter(task_content_type=content_type,task_object_id=obj.pk).order_by('-sequence')
            for approval in approvals:
                approver = approval.role_approvers.first() if approval.role_approvers else None
                signatory_details[approval.sequence] = {
                    'sequence_no':approval.sequence,
                    'status':approval.status,
                    'role':approval.role_type,
                    'sequence_approver_informtion':
                    {
                        'id':approver.employee_id,
                        'full_name':approver.employee_full_name,
                        'department_name':approver.employee_department_name,
                        'designation_title':approver.employee_designation_title,
                    },
                    'action_by_information':
                    {
                        'full_name':approval.action_by.employee_full_name,
                        'id':approval.action_by.employee_id,
                        'department_name':approval.action_by.employee_department_name,
                        'designation_title':approval.action_by.employee_designation_title
                    } if approval.action_by else {},
                    'action_at':localtime(approval.action_at).strftime("%d-%m-%Y %I-%M-%S %p"),
                    'extra_informations':
                    {
                        'original_approver_employee_id':approval.approver_employee_id,
                        'original_approver_name':approval.approver_name,
                        'original_approver_company':approval.approver_company,
                        'original_action_by_employee_id':approval.action_by_employee_id,
                        'original_action_by_name':approval.action_by_name
                    }
                    
                    
                }
            return signatory_details

        except Exception as e:
            raise serializers.ValidationError(f"Error Retrieving signatory details: {str(e)}")