# Refactor: remove duplicate Asset/AssetCategory from accounting app;
# replace with AssetCategoryGLConfig (OneToOne → asset_management.AssetCategory);
# drop and recreate all event tables so asset_id FK points to asset_management.Asset
# (asset_management.Asset uses BigInt PK; old accounting.Asset used UUID PK — cannot cast).

import django.db.models.deletion
import uuid
from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounting', '0021_asset_assetacquisition_assetcategory_asset_category_and_more'),
        ('asset_management', '0026_remove_asset_depreciation_method_and_more'),
    ]

    operations = [

        # ── Step 1: Drop all event/book tables that carry the old UUID FK ─────
        # Must drop in dependency order (leaf tables first).

        migrations.DeleteModel(name='AssetDepreciationRevision'),
        migrations.DeleteModel(name='AssetDepreciationSchedule'),
        migrations.DeleteModel(name='AssetAcquisition'),
        migrations.DeleteModel(name='AssetDisposal'),
        migrations.DeleteModel(name='AssetRevaluation'),
        migrations.DeleteModel(name='AssetImpairment'),
        migrations.DeleteModel(name='AssetTransfer'),
        migrations.DeleteModel(name='AssetDepreciationBook'),

        # ── Step 2: Drop obsolete accounting-side master tables ───────────────

        migrations.DeleteModel(name='Asset'),
        migrations.DeleteModel(name='AssetCategory'),
        migrations.DeleteModel(name='AssetSequence'),

        # ── Step 3: Re-create AssetDepreciationBook (FK → asset_management) ──

        migrations.CreateModel(
            name='AssetDepreciationBook',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('book_name', models.CharField(max_length=100)),
                ('book_type', models.CharField(
                    choices=[('ACCOUNTING', 'Accounting (IFRS/GAAP)'), ('TAX', 'Tax'), ('MANAGEMENT', 'Management')],
                    default='ACCOUNTING', max_length=15,
                )),
                ('depreciation_method', models.CharField(
                    choices=[
                        ('STRAIGHT_LINE', 'Straight Line'),
                        ('DECLINING_BALANCE', 'Declining Balance'),
                        ('DOUBLE_DECLINING', 'Double Declining Balance'),
                        ('SUM_OF_YEARS_DIGITS', 'Sum of Years Digits'),
                        ('UNITS_OF_PRODUCTION', 'Units of Production'),
                    ],
                    max_length=30,
                )),
                ('convention', models.CharField(
                    choices=[
                        ('FULL_MONTH', 'Full Month'),
                        ('HALF_MONTH', 'Half Month'),
                        ('HALF_YEAR', 'Half Year'),
                        ('FULL_YEAR', 'Full Year'),
                        ('MID_QUARTER', 'Mid-Quarter'),
                        ('ACTUAL_DAYS', 'Actual Days'),
                    ],
                    default='FULL_MONTH', max_length=15,
                )),
                ('cost_basis', models.DecimalField(decimal_places=2, max_digits=18)),
                ('salvage_value', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('useful_life_months', models.PositiveIntegerField(blank=True, null=True,
                    help_text='Required for SL, DB, DDB, SYD methods')),
                ('useful_life_units', models.DecimalField(blank=True, decimal_places=4, max_digits=18, null=True,
                    help_text='Total expected units (Units of Production method only)')),
                ('declining_balance_rate', models.DecimalField(blank=True, decimal_places=4, max_digits=6, null=True,
                    help_text='Rate multiplier: 1.5 = 150% DB, 2.0 = 200% (DDB)')),
                ('current_book_value', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('accumulated_depreciation', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('units_consumed', models.DecimalField(decimal_places=4, default=Decimal('0.0000'), max_digits=18)),
                ('is_primary', models.BooleanField(default=False)),
                ('is_active', models.BooleanField(default=True)),
                ('is_closed', models.BooleanField(default=False)),
                ('is_schedule_generated', models.BooleanField(default=False)),
                ('start_date', models.DateField(help_text='Usually the in-service / purchase date of the asset')),
                ('end_date', models.DateField(blank=True, null=True,
                    help_text='Projected end — auto-set by schedule generator')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('asset', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='depreciation_books',
                    to='asset_management.asset',
                )),
                ('asset_account', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='dep_book_asset_accts',
                    to='accounting.account',
                )),
                ('accumulated_depreciation_account', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='dep_book_accum_dep_accts',
                    to='accounting.account',
                )),
                ('depreciation_expense_account', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='dep_book_dep_exp_accts',
                    to='accounting.account',
                )),
                ('currency', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    to='accounting.currency',
                )),
            ],
            options={
                'verbose_name': 'Asset Depreciation Book',
                'verbose_name_plural': 'Asset Depreciation Books',
            },
        ),
        migrations.AddIndex(
            model_name='assetdepreciationbook',
            index=models.Index(fields=['asset', 'is_primary'], name='accounting__asset_i_e28187_idx'),
        ),
        migrations.AddIndex(
            model_name='assetdepreciationbook',
            index=models.Index(fields=['asset', 'book_type'], name='accounting__asset_i_5399bc_idx'),
        ),
        migrations.AddIndex(
            model_name='assetdepreciationbook',
            index=models.Index(fields=['asset', 'is_closed'], name='accounting__asset_i_19d9aa_idx'),
        ),

        # ── Step 4: Re-create schedule ────────────────────────────────────────

        migrations.CreateModel(
            name='AssetDepreciationSchedule',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('sequence_no', models.PositiveIntegerField()),
                ('period_start_date', models.DateField()),
                ('period_end_date', models.DateField()),
                ('opening_book_value', models.DecimalField(decimal_places=2, max_digits=18)),
                ('depreciation_amount', models.DecimalField(decimal_places=2, max_digits=18)),
                ('accumulated_depreciation', models.DecimalField(decimal_places=2, max_digits=18)),
                ('closing_book_value', models.DecimalField(decimal_places=2, max_digits=18)),
                ('units_in_period', models.DecimalField(blank=True, decimal_places=4, max_digits=18, null=True,
                    help_text='Actual units consumed — must be set before posting UOP lines')),
                ('is_posted', models.BooleanField(default=False)),
                ('posted_at', models.DateTimeField(blank=True, null=True)),
                ('posted_by_display_name', models.CharField(blank=True, default='', max_length=255)),
                ('is_revised', models.BooleanField(default=False)),
                ('revised_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ('revised_at', models.DateTimeField(blank=True, null=True)),
                ('book', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='schedule_lines',
                    to='accounting.assetdepreciationbook',
                )),
                ('journal_entry', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='depreciation_schedule_lines',
                    to='accounting.journalentry',
                )),
                ('period', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='depreciation_schedule_lines',
                    to='accounting.fiscalperiod',
                )),
            ],
            options={
                'verbose_name': 'Depreciation Schedule Line',
                'verbose_name_plural': 'Depreciation Schedule Lines',
                'ordering': ['book', 'sequence_no'],
            },
        ),
        migrations.AddConstraint(
            model_name='assetdepreciationschedule',
            constraint=models.UniqueConstraint(fields=('book', 'sequence_no'), name='uq_dep_schedule_book_seq'),
        ),
        migrations.AddIndex(
            model_name='assetdepreciationschedule',
            index=models.Index(fields=['book', 'is_posted'], name='accounting__book_id_5ee559_idx'),
        ),
        migrations.AddIndex(
            model_name='assetdepreciationschedule',
            index=models.Index(fields=['book', 'sequence_no'], name='accounting__book_id_c0b772_idx'),
        ),
        migrations.AddIndex(
            model_name='assetdepreciationschedule',
            index=models.Index(fields=['period'], name='accounting__period__27fb65_idx'),
        ),

        # ── Step 5: Re-create revision ────────────────────────────────────────

        migrations.CreateModel(
            name='AssetDepreciationRevision',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('revision_date', models.DateField()),
                ('revision_type', models.CharField(
                    choices=[
                        ('USEFUL_LIFE_CHANGE', 'Useful Life Change'),
                        ('METHOD_CHANGE', 'Method Change'),
                        ('SALVAGE_VALUE_CHANGE', 'Salvage Value Change'),
                        ('COST_ADJUSTMENT', 'Cost Adjustment'),
                    ],
                    max_length=25,
                )),
                ('previous_value', models.CharField(max_length=100)),
                ('new_value', models.CharField(max_length=100)),
                ('reason', models.TextField(blank=True, default='')),
                ('notes', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('book', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='revisions',
                    to='accounting.assetdepreciationbook',
                )),
                ('effective_from_period', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='dep_revisions',
                    to='accounting.fiscalperiod',
                )),
            ],
            options={
                'verbose_name': 'Depreciation Revision',
                'verbose_name_plural': 'Depreciation Revisions',
                'ordering': ['-revision_date'],
            },
        ),

        # ── Step 6: Re-create event tables with FK → asset_management.asset ──

        migrations.CreateModel(
            name='AssetAcquisition',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('acquisition_date', models.DateField()),
                ('purchase_price', models.DecimalField(decimal_places=2, max_digits=18)),
                ('freight_cost', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('installation_cost', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('other_cost', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('total_cost', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('vendor_name', models.CharField(blank=True, default='', max_length=300)),
                ('invoice_number', models.CharField(blank=True, default='', max_length=100)),
                ('invoice_date', models.DateField(blank=True, null=True)),
                ('notes', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('asset', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='accounting_acquisition',
                    to='asset_management.asset',
                )),
                ('journal_entry', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_acquisitions',
                    to='accounting.journalentry',
                )),
                ('vendor_subsidiary_entity', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_vendor_acquisitions',
                    to='subsidiary_ledger_management.subsidiaryentity',
                )),
            ],
            options={
                'verbose_name': 'Asset Acquisition',
                'verbose_name_plural': 'Asset Acquisitions',
            },
        ),

        migrations.CreateModel(
            name='AssetDisposal',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('disposal_date', models.DateField()),
                ('disposal_type', models.CharField(
                    choices=[
                        ('SALE', 'Sale'), ('WRITE_OFF', 'Write Off'), ('SCRAP', 'Scrap'),
                        ('DONATE', 'Donation'), ('EXCHANGE', 'Exchange / Trade-In'),
                    ],
                    max_length=15,
                )),
                ('gross_cost_at_disposal', models.DecimalField(decimal_places=2, max_digits=18)),
                ('accumulated_depreciation_at_disposal', models.DecimalField(decimal_places=2, max_digits=18)),
                ('book_value_at_disposal', models.DecimalField(decimal_places=2, max_digits=18)),
                ('proceeds', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('gain_loss', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('buyer_name', models.CharField(blank=True, default='', max_length=300)),
                ('notes', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('asset', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='accounting_disposal',
                    to='asset_management.asset',
                )),
                ('buyer_subsidiary_entity', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_purchases',
                    to='subsidiary_ledger_management.subsidiaryentity',
                )),
                ('journal_entry', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_disposals',
                    to='accounting.journalentry',
                )),
            ],
            options={
                'verbose_name': 'Asset Disposal',
                'verbose_name_plural': 'Asset Disposals',
            },
        ),

        migrations.CreateModel(
            name='AssetRevaluation',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('revaluation_date', models.DateField()),
                ('revaluation_type', models.CharField(
                    choices=[('UPWARD', 'Upward Revaluation'), ('DOWNWARD', 'Downward Revaluation')],
                    max_length=10,
                )),
                ('previous_gross_value', models.DecimalField(decimal_places=2, max_digits=18)),
                ('new_gross_value', models.DecimalField(decimal_places=2, max_digits=18)),
                ('adjustment_to_gross', models.DecimalField(decimal_places=2, max_digits=18)),
                ('previous_accumulated_depreciation', models.DecimalField(decimal_places=2, max_digits=18)),
                ('new_accumulated_depreciation', models.DecimalField(decimal_places=2, max_digits=18)),
                ('adjustment_to_accum_dep', models.DecimalField(decimal_places=2, max_digits=18)),
                ('new_book_value', models.DecimalField(decimal_places=2, max_digits=18)),
                ('reason', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('asset', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='accounting_revaluations',
                    to='asset_management.asset',
                )),
                ('book', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='revaluations',
                    to='accounting.assetdepreciationbook',
                )),
                ('journal_entry', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_revaluations',
                    to='accounting.journalentry',
                )),
            ],
            options={
                'verbose_name': 'Asset Revaluation',
                'verbose_name_plural': 'Asset Revaluations',
            },
        ),
        migrations.AddIndex(
            model_name='assetrevaluation',
            index=models.Index(fields=['asset', 'revaluation_date'], name='accounting__asset_i_741bd6_idx'),
        ),

        migrations.CreateModel(
            name='AssetImpairment',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('impairment_date', models.DateField()),
                ('carrying_amount_before', models.DecimalField(decimal_places=2, max_digits=18)),
                ('recoverable_amount', models.DecimalField(decimal_places=2, max_digits=18,
                    help_text='Higher of Value in Use and Fair Value Less Costs to Sell (IAS 36)')),
                ('impairment_loss', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=18)),
                ('reason', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('asset', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='accounting_impairments',
                    to='asset_management.asset',
                )),
                ('book', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='impairments',
                    to='accounting.assetdepreciationbook',
                )),
                ('journal_entry', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_impairments',
                    to='accounting.journalentry',
                )),
            ],
            options={
                'verbose_name': 'Asset Impairment',
                'verbose_name_plural': 'Asset Impairments',
            },
        ),

        migrations.CreateModel(
            name='AssetTransfer',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('transfer_date', models.DateField()),
                ('from_location', models.CharField(blank=True, default='', max_length=300)),
                ('to_location', models.CharField(blank=True, default='', max_length=300)),
                ('from_department', models.CharField(blank=True, default='', max_length=200)),
                ('to_department', models.CharField(blank=True, default='', max_length=200)),
                ('from_custodian_name', models.CharField(blank=True, default='', max_length=300)),
                ('to_custodian_name', models.CharField(blank=True, default='', max_length=300)),
                ('notes', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('asset', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='accounting_transfers',
                    to='asset_management.asset',
                )),
                ('journal_entry', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='asset_transfers',
                    to='accounting.journalentry',
                )),
            ],
            options={
                'verbose_name': 'Asset Transfer',
                'verbose_name_plural': 'Asset Transfers',
                'ordering': ['-transfer_date'],
            },
        ),

        # ── Step 7: Create AssetCategoryGLConfig ──────────────────────────────

        migrations.CreateModel(
            name='AssetCategoryGLConfig',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('category', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='gl_config',
                    to='asset_management.assetcategory',
                )),
                ('asset_account', models.ForeignKey(
                    help_text='PPE / Fixed Asset account (Balance Sheet)',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_asset_accts',
                    to='accounting.account',
                )),
                ('accumulated_depreciation_account', models.ForeignKey(
                    blank=True, null=True,
                    help_text='Contra-asset: Accumulated Depreciation',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_accum_dep_accts',
                    to='accounting.account',
                )),
                ('depreciation_expense_account', models.ForeignKey(
                    blank=True, null=True,
                    help_text='Depreciation Expense (Income Statement)',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_dep_exp_accts',
                    to='accounting.account',
                )),
                ('impairment_loss_account', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_impairment_accts',
                    to='accounting.account',
                )),
                ('gain_on_disposal_account', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_gain_disposal_accts',
                    to='accounting.account',
                )),
                ('loss_on_disposal_account', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_loss_disposal_accts',
                    to='accounting.account',
                )),
                ('revaluation_surplus_account', models.ForeignKey(
                    blank=True, null=True,
                    help_text='Revaluation Surplus — OCI / Equity (IAS 16)',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='gl_config_reval_surplus_accts',
                    to='accounting.account',
                )),
            ],
            options={
                'verbose_name': 'Asset Category GL Config',
                'verbose_name_plural': 'Asset Category GL Configs',
            },
        ),
    ]
