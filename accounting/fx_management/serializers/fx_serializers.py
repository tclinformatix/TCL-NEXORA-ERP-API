from rest_framework import serializers

from accounting.fx_management.models import RevaluationRun, RevaluationLine


class RevaluationLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = RevaluationLine
        fields = ['id', 'account', 'currency', 'foreign_balance', 'old_rate', 'new_rate',
                  'gain_loss', 'journal_entry']


class RevaluationRunSerializer(serializers.ModelSerializer):
    lines = RevaluationLineSerializer(many=True, read_only=True)

    class Meta:
        model = RevaluationRun
        fields = ['id', 'company', 'period', 'run_date', 'kind', 'status', 'total_gain_loss',
                  'created_at', 'lines']
