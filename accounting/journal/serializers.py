from rest_framework import serializers
from ..models import CompanyAccountingConfig,Journal,JournalEntry,JournalLine
from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils


################################## JournalLine Create Serializer ############################################
class JournalSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name',read_only=True)
    default_currency_name = serializers.CharField(source='default_currency.name',read_only=True)

    class Meta:
        model=Journal
        fields=['id','company','company_name','code','name','category','allow_manual','sequence_prefix','default_currency',
                'default_currency_name','required_fields']
        read_only_fields = ['id', 'code', 'sequence_prefix']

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
            'reference', 'narration', 'external_id',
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

################################## JournalEntry Serializer ############################################
class JournalEntrySerializer(serializers.ModelSerializer):
    journal_code = serializers.CharField(source='journal.code', read_only=True)
    journal_name = serializers.CharField(source='journal.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    period_name   = serializers.CharField(source='period.name', read_only=True)
    lines = JournalLineSerializer(many=True, read_only=True)

    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'journal_code', 'journal_name',
            'date', 'period', 'period_name',
            'doc_no', 'status', 'reference', 'narration',
            'currency', 'currency_code',
            'external_id',
            'reversal_of',
            'coa_entity_type', 'coa_entity_id', 'reference_id',
            'lines'
        ]
        read_only_fields = [
            'id', 'doc_no', 'status',
            'journal_code', 'journal_name', 'currency_code', 'period_name',
        ]