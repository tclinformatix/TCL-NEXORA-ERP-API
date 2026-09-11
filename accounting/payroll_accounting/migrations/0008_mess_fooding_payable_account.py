"""Give mess fooding a GL account of its own.

What payroll withheld for meals reached ERP as an anonymous entry in the label-keyed
``deductions`` list — HRM's payroll engine emits the charge from the mess_fooding module's
own tables, so the line item carries no ``DeductionType`` and nothing on the wire identified
it. It posted to ``other_deductions_payable_default`` alongside every other unmapped
deduction, so the canteen's collections were in the ledger but could not be read out of it.

HRM now stamps the component with the ``MESS_FOODING`` sentinel and the accrual routes it
here. Nullable and unconfigured by default: an empty account falls back to the same
catch-all it used before, so this migration changes no existing posting until somebody
chooses an account.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounting', '0027_journalentry_je_company_status_date_idx_and_more'),
        ('payroll_accounting', '0007_alter_hrmvouchersourcelink_source_type_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='payrollaccountingconfig',
            name='mess_fooding_payable',
            field=models.ForeignKey(blank=True, help_text='ROLE = MESS FOODING COLLECTED, a LIABILITY. Credited with what payroll withheld for meals, per cost centre. Optional: left empty, mess fooding falls back to OTHER PAYROLL DEDUCTIONS, which is where it went before it had an account of its own — so an unconfigured company keeps posting rather than failing.', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payroll_mess_fooding_payable_config', to='accounting.account'),
        ),
    ]
