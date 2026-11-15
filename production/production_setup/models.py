"""
Production setup: the accounting configuration (one row per company), work centers with their
conversion rates, and routings.

Accounting configuration:

Components leave stock into ``wip_account``; conversion (labour, machine, overhead) is charged to
WIP at work-center rates against the matching *absorbed* account; finished goods come out of WIP
into their own item category's inventory account. Whatever WIP is left when an order closes goes to
``production_variance_account``; the month-end gap between overhead charged and overhead actually
spent goes to ``overhead_variance_account``. "Actually spent" is what the plant cost centers booked to
each kind's spend accounts (``labour_spend_accounts`` and so on) in the period.
"""
import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_master_code
from system_manager.utils.model_utils import ModelSettings


class CoProductCostMethod(models.TextChoices):
    BOM_SHARE = 'BOM_SHARE', 'Cost share set on the BOM'
    QUANTITY = 'QUANTITY', 'In proportion to quantity'


def _account(related_name, help_text):
    return models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name=related_name, help_text=help_text,
    )


class ProductionAccountingConfig(models.Model):
    company = models.OneToOneField(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='production_accounting_config')

    production_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_config_journal', help_text='Journal for every production voucher.')
    wip_account = _account('production_config_wip', 'Production work in progress (ASSET).')
    absorbed_labour_account = _account(
        'production_config_absorbed_labour', 'Labour charged to production at standard rates (contra expense).')
    absorbed_machine_account = _account(
        'production_config_absorbed_machine', 'Machine time charged to production (contra expense).')
    absorbed_overhead_account = _account(
        'production_config_absorbed_overhead', 'Plant overhead charged to production (contra expense).')
    production_variance_account = _account(
        'production_config_variance', 'WIP left over when an order is closed (usage / yield variance).')
    overhead_variance_account = _account(
        'production_config_overhead_variance', 'Under/over absorbed overhead at the period true-up.')
    scrap_loss_account = _account(
        'production_config_scrap', 'Normal loss written off when a receipt reports unrecoverable scrap.')
    labour_spend_accounts = models.ManyToManyField(
        'accounting.Account', blank=True, related_name='production_config_labour_spend',
        help_text='Expense accounts whose plant cost-center spend is compared with absorbed labour.')
    machine_spend_accounts = models.ManyToManyField(
        'accounting.Account', blank=True, related_name='production_config_machine_spend',
        help_text='Expense accounts whose plant cost-center spend is compared with absorbed machine time.')
    overhead_spend_accounts = models.ManyToManyField(
        'accounting.Account', blank=True, related_name='production_config_overhead_spend',
        help_text='Expense accounts whose plant cost-center spend is compared with absorbed overhead.')

    default_plant_warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_config_default')
    default_cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_config_default')
    co_product_cost_method = models.CharField(
        max_length=15, choices=CoProductCostMethod.choices, default=CoProductCostMethod.BOM_SHARE)
    allow_over_production_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=10,
        help_text='How far output may exceed the order quantity before a receipt is refused.')

    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
        related_name='updated_production_configs')

    class Meta:
        verbose_name = 'Production Accounting Configuration'
        verbose_name_plural = 'Production Accounting Configurations'

    def __str__(self):
        return f'Production config — {self.company}'

    ACCOUNT_FIELDS = (
        'wip_account', 'absorbed_labour_account', 'absorbed_machine_account', 'absorbed_overhead_account',
        'production_variance_account', 'overhead_variance_account', 'scrap_loss_account',
    )


ZERO = Decimal('0')


def _money():
    return models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=ZERO,
        validators=[MinValueValidator(ZERO)])


class WorkCenterKind(models.TextChoices):
    PLANT = 'PLANT', 'Plant'
    LINE = 'LINE', 'Production line'
    MACHINE = 'MACHINE', 'Machine'
    LABOUR_POOL = 'LABOUR_POOL', 'Labour pool'


# Python weekday numbers (Monday 0 … Sunday 6). The default is the Bangladesh week: Saturday to Thursday.
WEEKDAY_LABELS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


def default_working_days():
    return [0, 1, 2, 3, 5, 6]


class WorkCenter(models.Model):
    """
    Where conversion happens: a plant, a line or a machine. Its cost center is where the plant's actual
    spend lands, so the period true-up can compare spend against what the rates charged to WIP.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='work_centers')
    code = models.CharField(max_length=50, blank=True)
    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=15, choices=WorkCenterKind.choices, default=WorkCenterKind.MACHINE)
    parent = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='children',
        help_text='The plant a line or machine sits in.')
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT,
        related_name='work_centers', help_text='Store components are issued from and output is received into.')
    cost_center = models.ForeignKey('cost_center.CostCenter', on_delete=models.PROTECT, related_name='work_centers')
    capacity_per_hour = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True,
        blank=True, validators=[MinValueValidator(ZERO)], help_text='Output per hour, in capacity_uom.')
    capacity_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True, on_delete=models.PROTECT,
        related_name='work_center_capacities')
    hours_per_day = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal('8'),
        validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal('24'))])
    working_days = models.JSONField(
        default=default_working_days,
        help_text='Weekdays the work center runs (0 = Monday … 6 = Sunday); available hours = hours_per_day × these.')
    is_active = models.BooleanField(default=True)
    remarks = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_work_centers')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='updated_work_centers')

    class Meta:
        verbose_name = 'Work Center'
        verbose_name_plural = 'Work Centers'
        ordering = ['code']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='uq_work_center_code')]

    def __str__(self):
        return f'{self.code} — {self.name}'

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_master_code(self.company, 'WKC')
        super().save(*args, **kwargs)


class RateBasis(models.TextChoices):
    PER_HOUR = 'PER_HOUR', 'Per hour'
    PER_UNIT = 'PER_UNIT', 'Per unit of output'


class WorkCenterRate(models.Model):
    """Predetermined conversion rates, effective from ``valid_from`` until the next rate starts."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    work_center = models.ForeignKey(WorkCenter, on_delete=models.CASCADE, related_name='rates')
    valid_from = models.DateField()
    rate_basis = models.CharField(max_length=10, choices=RateBasis.choices, default=RateBasis.PER_HOUR)
    labour_rate = _money()
    machine_rate = _money()
    overhead_rate = _money()
    remarks = models.CharField(max_length=255, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
        related_name='created_work_center_rates')

    class Meta:
        verbose_name = 'Work Center Rate'
        verbose_name_plural = 'Work Center Rates'
        ordering = ['work_center', '-valid_from']
        constraints = [models.UniqueConstraint(fields=['work_center', 'valid_from'], name='uq_work_center_rate_date')]

    def __str__(self):
        return f'{self.work_center.code} from {self.valid_from}'

    @property
    def total_rate(self):
        return self.labour_rate + self.machine_rate + self.overhead_rate


class Routing(models.Model):
    """The operations that make an item, in order. Once an approved BOM uses it, it is copied, not edited."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='routings')
    code = models.CharField(max_length=50, blank=True)
    name = models.CharField(max_length=150)
    item = models.ForeignKey(
        'inventory_management.Item', null=True, blank=True, on_delete=models.PROTECT, related_name='routings',
        help_text='Blank = a generic routing any item may use.')
    is_active = models.BooleanField(default=True)
    remarks = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_routings')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='updated_routings')

    class Meta:
        verbose_name = 'Routing'
        verbose_name_plural = 'Routings'
        ordering = ['code']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='uq_routing_code')]

    def __str__(self):
        return f'{self.code} — {self.name}'

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_master_code(self.company, 'RTG')
        super().save(*args, **kwargs)


class RoutingOperation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    routing = models.ForeignKey(Routing, on_delete=models.CASCADE, related_name='operations')
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=150)
    work_center = models.ForeignKey(WorkCenter, on_delete=models.PROTECT, related_name='operations')
    setup_hours = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=ZERO,
        validators=[MinValueValidator(ZERO)], help_text='Once per production order.')
    run_hours_per_unit = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=6, default=ZERO,
        validators=[MinValueValidator(ZERO)], help_text="Hours per unit of output, in the item's base unit.")
    is_milestone = models.BooleanField(
        default=False, help_text='Output is reported at this operation (later operations follow from it).')
    description = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['routing', 'sequence']
        constraints = [models.UniqueConstraint(fields=['routing', 'sequence'], name='uq_routing_operation_seq')]

    def __str__(self):
        return f'{self.sequence} {self.name}'
