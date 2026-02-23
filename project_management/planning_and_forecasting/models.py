import uuid
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot
from project_management.models import Project, ProjectWorks


class ProjectSchedule(models.Model):

    SCHEDULE_STATUS_CHOICES = (
        ('draft','Draft'),
        ('baseline','Baseline'),        # locked as the original plan
        ('active','Active'),            # currently being tracked against
        ('revised','Revised'),          # updated mid-project
        ('archived','Archived')
    )

    id -= models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    project = models.ForeignKey(Project,on_delete=models.PROTECT,related_name='schedules')
    title = models.CharField(max_length=200,null=False,blank=False)
    description = models.TextField(null=True,blank=True)
    version = models.PositiveIntegerField(default=1)

    status = models.CharField(choices=SCHEDULE_STATUS_CHOICES,max_length=15,default='draft')

    planning_start_date = models.DateField()
    planning_end_date = models.DateField()