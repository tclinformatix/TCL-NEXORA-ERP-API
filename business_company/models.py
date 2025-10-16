import zoneinfo
from django.db import models
from snapshot.models import CompanyModelSnapShot
from django.utils.translation import gettext_lazy as _

# Create your models here.

def get_timezone_choices():
    return [(tz, tz) for tz in sorted(zoneinfo.available_timezones())]

class Currency(models.Model):
    code=models.CharField(max_length=10,unique=True,help_text="BDT, USD, INR etc")
    name=models.CharField(max_length=50)
    symbol=models.CharField(max_length=10)
    precision=models.PositiveSmallIntegerField(default=2,help_text="Number of decimal places")
    
    def __str__(self):
        return f"{self.name} ({self.code})"

class CompanyConfiguration(models.Model):
    
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.CASCADE,related_name='company_configurations')
    currency=models.ForeignKey(Currency,on_delete=models.SET_NULL,null=True,related_name='company_configurations')
    timezone = models.CharField(
            _("Timezone"),
            max_length=50,
            choices=get_timezone_choices,
            default="Asia/Dhaka"
        )
    
    class Meta:
        verbose_name='Company Configuration'
        verbose_name_plural='Company Configurations'
        indexes = [
            models.Index(fields=['company']),
            models.Index(fields=['currency']),
        ]
    
    def __str__(self):
        return f"Config for {self.company.company_name or 'Unknown'}"

    