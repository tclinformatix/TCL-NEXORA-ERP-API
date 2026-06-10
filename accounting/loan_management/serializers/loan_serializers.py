from rest_framework import serializers

from accounting.loan_management.models import LoanAccount, LoanRepaymentSchedule, LoanInterestAccrual


class LoanScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = LoanRepaymentSchedule
        fields = ['id', 'seq', 'due_date', 'principal_due', 'interest_due', 'paid', 'paid_date']


class LoanAccrualSerializer(serializers.ModelSerializer):
    class Meta:
        model = LoanInterestAccrual
        fields = ['id', 'accrual_date', 'amount', 'journal_entry']


class LoanListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = LoanAccount
        fields = ['id', 'reference_no', 'company', 'lender_name', 'principal', 'rate', 'rate_type',
                  'disbursement_date', 'tenor_months', 'outstanding_principal', 'accrued_interest',
                  'status', 'status_display', 'created_at']


class LoanDetailSerializer(serializers.ModelSerializer):
    schedule = LoanScheduleSerializer(many=True, read_only=True)
    accruals = LoanAccrualSerializer(many=True, read_only=True)

    class Meta:
        model = LoanAccount
        fields = ['id', 'reference_no', 'company', 'lender_subsidiary_entity', 'lender_name',
                  'principal', 'rate', 'rate_type', 'disbursement_date', 'tenor_months', 'bank_account',
                  'currency', 'gl_loan_liability_account', 'gl_interest_expense_account', 'cost_center',
                  'outstanding_principal', 'accrued_interest', 'status', 'disbursement_journal_entry',
                  'created_at', 'schedule', 'accruals']
