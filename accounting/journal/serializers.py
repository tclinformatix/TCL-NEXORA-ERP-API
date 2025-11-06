from django.contrib.contenttypes.models import ContentType
from rest_framework import serializers
from ..models import FiscalPeriod,CompanyAccountingConfig,Journal,JournalSequence,JournalEntry,JournalLine

class JournalSerializer(serializers.ModelSerializer):
    class Meta:
        model=Journal
        fields=['id','company','code','name','category','allow_manual','sequence_prefix','default_currency']
        read_only_fields = ['id', 'code', 'sequence_prefix']

class JournalLineCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = JournalLine
        fields = [
            'line_no', 'account', 'cost_center', 'description',
            'debit', 'credit'
        ]
    def validate(self, data):
        debit = data.get('debit') or 0
        credit = data.get('credit') or 0
        if debit < 0 or credit < 0:
            raise serializers.ValidationError("Debit/Credit cannot be negative.")
        if debit > 0 and credit > 0:
            raise serializers.ValidationError("A line cannot have both debit and credit > 0.")
        if debit == 0 and credit == 0:
            raise serializers.ValidationError("Provide a debit or a credit amount.")
        return data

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

class JournalEntryCreateSerializer(serializers.ModelSerializer):
    # nested lines input
    lines = JournalLineCreateSerializer(many=True, write_only=True)

    class Meta:
        model = JournalEntry
        fields = [
            'id', 'company', 'journal', 'date', 'period', 'currency',
            'reference', 'narration', 'external_id',
            'coa_entity_type', 'coa_entity_id', 'reference_id',
            'lines'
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

        return data

    def create(self, validated):
        lines_payload = validated.pop('lines', [])
        entry = JournalEntry.objects.create(**validated, status='DRAFT')

        # assign line_nos if not provided or duplicated
        next_no = 1
        for ln in lines_payload:
            ln_no = ln.get('line_no') or next_no
            JournalLine.objects.create(entry=entry, line_no=ln_no, **ln)
            next_no = max(next_no, ln_no + 1)

        return entry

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
            'lines',
        ]
        read_only_fields = [
            'id', 'doc_no', 'status',
            'journal_code', 'journal_name', 'currency_code', 'period_name',
        ]