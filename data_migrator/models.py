from django.db import models


# ==============================================================================
# MIGRATION TRACKING
#
# These three are real tables, unlike the admin proxies below.
#
# MigrationMap is the source of truth for old_pk → new_pk. It used to live only
# in JSON files under a CWD-relative path that did not exist, so every mapper
# silently loaded nothing and a re-run duplicated everything. JSON is still
# exported per module (user instruction 7) but is now an artifact, not the
# record.
# ==============================================================================


class MigrationRun(models.Model):
    """One execution of one module, live or dry-run."""

    MODE_CHOICES = [('dry_run', 'Dry run'), ('live', 'Live')]
    STATUS_CHOICES = [
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('aborted', 'Aborted'),
    ]

    module = models.CharField(max_length=100, db_index=True)
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default='live')
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='running')

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # created / updated / unchanged / skipped / failed, plus module-specific keys
    stats = models.JSONField(default=dict, blank=True)
    triggered_by = models.CharField(max_length=150, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Migration Run'
        verbose_name_plural = 'Migration Runs'
        ordering = ['-started_at']
        indexes = [models.Index(fields=['module', '-started_at'])]

    def __str__(self):
        return f"{self.module} [{self.mode}] {self.status} @ {self.started_at:%Y-%m-%d %H:%M}"

    @property
    def duration_seconds(self):
        if not self.finished_at:
            return None
        return (self.finished_at - self.started_at).total_seconds()


class MigrationIssue(models.Model):
    """
    Every row the migration did not migrate cleanly, with the reason.

    Existing migrators only ``print()`` their skips, so a run that dropped 4000
    requisitions looked identical to one that dropped none. Nothing may be
    skipped silently any more.
    """

    SEVERITY_CHOICES = [
        ('skip', 'Skipped'),
        ('warn', 'Warning'),
        ('error', 'Error'),
    ]

    run = models.ForeignKey(
        MigrationRun, on_delete=models.CASCADE, related_name='issues'
    )
    module = models.CharField(max_length=100, db_index=True)
    entity = models.CharField(max_length=100, db_index=True)
    old_pk = models.CharField(max_length=255, blank=True)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='skip')
    reason = models.CharField(max_length=255)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Migration Issue'
        verbose_name_plural = 'Migration Issues'
        ordering = ['module', 'entity', 'old_pk']
        indexes = [
            models.Index(fields=['module', 'entity', 'severity']),
            models.Index(fields=['run', 'severity']),
        ]

    def __str__(self):
        return f"[{self.severity}] {self.module}.{self.entity} {self.old_pk}: {self.reason}"


class MigrationMap(models.Model):
    """
    old_pk → new_pk, plus the hash of the source row that produced it.

    ``source_hash`` is what makes upsert possible: on a re-run an unchanged hash
    means skip without touching the database, a changed hash means diff the
    fields and update only what moved.
    """

    STATUS_CHOICES = [
        ('migrated', 'Migrated'),
        ('updated', 'Updated'),
        ('skipped', 'Skipped'),
        ('failed', 'Failed'),
    ]

    module = models.CharField(max_length=100, db_index=True)
    entity = models.CharField(max_length=100, db_index=True)
    old_pk = models.CharField(max_length=255)
    new_pk = models.CharField(max_length=255, blank=True)

    source_hash = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='migrated')

    # Free-form extras a module needs to carry alongside the PK — e.g. a
    # project_code next to a cost_center uuid — so downstream modules do not
    # have to re-derive them.
    extra = models.JSONField(default=dict, blank=True)

    first_migrated_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Migration Map'
        verbose_name_plural = 'Migration Maps'
        constraints = [
            models.UniqueConstraint(
                fields=['module', 'entity', 'old_pk'],
                name='uniq_migration_map_module_entity_oldpk',
            )
        ]
        indexes = [
            models.Index(fields=['module', 'entity']),
            models.Index(fields=['entity', 'old_pk']),
        ]

    def __str__(self):
        return f"{self.module}.{self.entity}: {self.old_pk} → {self.new_pk}"


class COAMigrationProxy(models.Model):
    
    class Meta:
        managed=False
        verbose_name = 'KGeCom COA Migration'
        verbose_name_plural = 'KGeCom COA Migrations'
        app_label = 'data_migrator'


class BankMigrationProxy(models.Model):
    """
    Proxy model (no DB table) used solely to surface the
    Bank Migration tool inside the Django admin panel.
    """

    class Meta:
        managed = False
        verbose_name = 'KGeCom Bank Migration'
        verbose_name_plural = 'KGeCom Bank Migrations'
        app_label = 'data_migrator'


class JournalMigrationProxy(models.Model):
    """
    Proxy model (no DB table) used to surface the
    Journal Migration tool inside the Django admin panel.
    """

    class Meta:
        managed = False
        verbose_name = 'KGeCom Journal Migration'
        verbose_name_plural = 'KGeCom Journal Migrations'
        app_label = 'data_migrator'


class InventoryMigrationProxy(models.Model):
    """
    Proxy model (no DB table) used to surface the
    Inventory Migration tool inside the Django admin panel.
    """

    class Meta:
        managed = False
        verbose_name = 'KGeCom Inventory Migration'
        verbose_name_plural = 'KGeCom Inventory Migrations'
        app_label = 'data_migrator'


class ProjectCostCenterMigrationProxy(models.Model):
    """
    Proxy model (no DB table) used to surface the
    Project / Cost-Center Migration tool inside the Django admin panel.
    """

    class Meta:
        managed = False
        verbose_name = 'KGeCom Project & Cost-Center Migration'
        verbose_name_plural = 'KGeCom Project & Cost-Center Migrations'
        app_label = 'data_migrator'


class BOQMigrationProxy(models.Model):
    """
    Proxy model (no DB table) used to surface the
    BOQ & Budget Migration tool inside the Django admin panel.
    """

    class Meta:
        managed = False
        verbose_name = 'KGeCom BOQ & Budget Migration'
        verbose_name_plural = 'KGeCom BOQ & Budget Migrations'
        app_label = 'data_migrator'


class RequisitionMigrationProxy(models.Model):
    """
    Proxy model (no DB table) used to surface the
    Requisition Migration tool inside the Django admin panel.
    """

    class Meta:
        managed = False
        verbose_name = 'KGeCom Requisition Migration'
        verbose_name_plural = 'KGeCom Requisition Migrations'
        app_label = 'data_migrator'
