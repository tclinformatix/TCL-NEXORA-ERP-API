from rest_framework import serializers
from .models import TermsandConditions

class TermsandConditionsListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name',read_only=True)
    class Meta:
        model = TermsandConditions
        fields = ['id','company_name','title']

class TermsandConditionsDetailSerializer(serializers.ModelSerializer):
    pass