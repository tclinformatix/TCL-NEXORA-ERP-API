from django.db import models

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
