import zoneinfo
from django.db import models
from snapshot.models import CompanyModelSnapShot
from django.utils.translation import gettext_lazy as _
from accounting.models import Currency

# Create your models here.

def get_timezone_choices():
    return [(tz, tz) for tz in sorted(zoneinfo.available_timezones())]
class CompanyConfiguration(models.Model):
    
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.CASCADE,related_name='company_configurations')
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
        ]
    
    def __str__(self):
        return f"Config for {self.company.company_name or 'Unknown'}"

    