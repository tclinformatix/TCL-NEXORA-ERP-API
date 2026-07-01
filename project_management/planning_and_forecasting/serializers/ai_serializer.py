"""
Phase 10 — AI Forecast Engine serializers.

Split List / Detail / Write per resource (house pattern). Config resources
(FeatureSet, ForecastModelRegistry, AIAlertRule) are writable; Prediction,
FeatureVector, Insight and PredictionAccuracy are read-mostly (immutable records or
status-only transitions) and ship in later chunks but their read serializers live
here from the start.
"""

from rest_framework import serializers

from ..models import (
    FeatureSet, FeatureVector, ForecastModelRegistry,
    Prediction, Insight, PredictionAccuracy, AIAlertRule,
)


# ----------------- FeatureSet -----------------
class FeatureSetListSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeatureSet
        fields = ['id', 'code', 'name', 'target', 'scope_level', 'is_active', 'refresh_cron']


class FeatureSetDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeatureSet
        fields = [
            'id', 'code', 'name', 'target', 'scope_level', 'feature_schema',
            'refresh_cron', 'is_active', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']


class FeatureSetWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeatureSet
        fields = ['code', 'name', 'target', 'scope_level', 'feature_schema', 'refresh_cron', 'is_active']


# ----------------- FeatureVector -----------------
class FeatureVectorListSerializer(serializers.ModelSerializer):
    feature_set_code = serializers.CharField(source='feature_set.code', read_only=True)
    target = serializers.CharField(source='feature_set.target', read_only=True)

    class Meta:
        model = FeatureVector
        fields = ['id', 'feature_set', 'feature_set_code', 'target', 'scope_ref',
                  'as_of_date', 'computed_at']


class FeatureVectorDetailSerializer(serializers.ModelSerializer):
    feature_set_code = serializers.CharField(source='feature_set.code', read_only=True)
    target = serializers.CharField(source='feature_set.target', read_only=True)

    class Meta:
        model = FeatureVector
        fields = ['id', 'feature_set', 'feature_set_code', 'target', 'scope_ref',
                  'as_of_date', 'features', 'label', 'computed_at']
        read_only_fields = fields


# ----------------- ForecastModelRegistry -----------------
class ForecastModelRegistryListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = ForecastModelRegistry
        fields = ['id', 'target', 'company', 'company_name', 'strategy_code',
                  'strategy_kind', 'version', 'is_active', 'activated_at']


class ForecastModelRegistryDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = ForecastModelRegistry
        fields = [
            'id', 'target', 'company', 'company_name', 'strategy_code', 'strategy_kind',
            'params', 'version', 'is_active', 'activated_at', 'activated_by', 'metrics',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'is_active', 'activated_at', 'activated_by', 'metrics',
                            'created_at', 'updated_at']


class ForecastModelRegistryWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ForecastModelRegistry
        fields = ['target', 'company', 'strategy_code', 'strategy_kind', 'params', 'version']


# ----------------- Prediction -----------------
class PredictionListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Prediction
        fields = ['id', 'target', 'scope_level', 'scope_ref', 'predicted_value',
                  'confidence', 'as_of_date', 'horizon_date', 'status', 'created_at']


class PredictionDetailSerializer(serializers.ModelSerializer):
    strategy_code = serializers.CharField(source='model_registry.strategy_code', read_only=True)

    class Meta:
        model = Prediction
        fields = [
            'id', 'target', 'scope_level', 'scope_ref', 'company', 'model_registry',
            'strategy_code', 'predicted_value', 'confidence', 'lower_bound', 'upper_bound',
            'as_of_date', 'horizon_date', 'inputs_ref', 'explanation', 'status', 'created_at',
        ]
        read_only_fields = fields


# ----------------- Insight -----------------
class InsightListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Insight
        fields = ['id', 'scope_level', 'scope_ref', 'insight_type', 'category', 'severity',
                  'title', 'status', 'confidence', 'created_at', 'expires_at']


class InsightDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = Insight
        fields = [
            'id', 'scope_level', 'scope_ref', 'company', 'insight_type', 'category', 'severity',
            'title', 'narrative', 'drivers', 'recommended_actions', 'linked_prediction',
            'content_type', 'object_id', 'status', 'confidence', 'generated_by',
            'handled_by', 'handled_at', 'created_at', 'updated_at', 'expires_at',
        ]
        read_only_fields = fields


# ----------------- PredictionAccuracy -----------------
class PredictionAccuracySerializer(serializers.ModelSerializer):
    class Meta:
        model = PredictionAccuracy
        fields = ['id', 'target', 'model_registry', 'prediction', 'scope_ref',
                  'predicted_value', 'actual_value', 'error_metric', 'evaluated_at']
        read_only_fields = fields


# ----------------- AIAlertRule -----------------
class AIAlertRuleListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = AIAlertRule
        fields = ['id', 'name', 'company', 'company_name', 'target', 'severity',
                  'channel', 'is_active']


class AIAlertRuleDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = AIAlertRule
        fields = [
            'id', 'name', 'company', 'company_name', 'target', 'condition', 'severity',
            'recipients', 'channel', 'is_active', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_by', 'created_at', 'updated_at']


class AIAlertRuleWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIAlertRule
        fields = ['name', 'target', 'condition', 'severity', 'recipients', 'channel', 'is_active']
