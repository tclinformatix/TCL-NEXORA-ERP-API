from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hrm_bridge', '0002_alter_hrmtasksnapshot_status'),
    ]

    operations = [
        migrations.AlterField(
            model_name='hrmtasksnapshot',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('pending', 'Pending'), ('pending_approval', 'Pending Approval'), ('submitted', 'Submitted'), ('resubmitted', 'Resubmitted'), ('under_review', 'Under Review'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled'), ('calculated', 'Calculated'), ('paid', 'Paid'), ('disbursed', 'Disbursed'), ('completed', 'Completed')], default='draft', max_length=30),
        ),
    ]
