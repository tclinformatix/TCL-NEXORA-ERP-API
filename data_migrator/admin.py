import io
import json
import sys
import traceback
import uuid
from pathlib import Path

from django.contrib import admin, messages
from django.shortcuts import render, redirect
from django.urls import path, reverse

from .models import (
    BankMigrationProxy, COAMigrationProxy, JournalMigrationProxy,
    InventoryMigrationProxy, ProjectCostCenterMigrationProxy,
    BOQMigrationProxy, RequisitionMigrationProxy,
)


@admin.register(BankMigrationProxy)
class BankMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating bank data from the KGeCom (old MSSQL) database
    into the NEXORA ERP (new PostgreSQL/MySQL) database.
    """

    # Disable standard CRUD actions – this is a tool page, not a data list.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_bank_migration',
            ),
            path(
                'delete/',
                self.admin_site.admin_view(self._delete_view),
                name='data_migrator_bank_delete',
            ),
            path(
                'delete/run/',
                self.admin_site.admin_view(self._run_delete_view),
                name='data_migrator_run_bank_delete',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form instead of a record list
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate Bank Data from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
            'default_max_retries': 3,
            'delete_url': reverse('admin:data_migrator_bank_delete'),
        }
        return render(request, 'admin/data_migrator/bank_migration_form.html', context)

    # ------------------------------------------------------------------
    # Delete confirmation view
    # ------------------------------------------------------------------
    def _delete_view(self, request):
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.BANK_MAPPING_FILE
        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass
        steps = [
            {'key': 'cheques',       'label': 'Cheques',           'count': len(mapping.get('cheques', {}))},
            {'key': 'cheque_books',  'label': 'Cheque Books & Leaves', 'count': len(mapping.get('cheque_books', {}))},
            {'key': 'bank_accounts', 'label': 'Bank Accounts',     'count': len(mapping.get('bank_accounts', {}))},
            {'key': 'banks',         'label': 'Banks',              'count': len(mapping.get('banks', {}))},
        ]
        context = {
            **self.admin_site.each_context(request),
            'title': 'Delete Bank Migration Data',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'steps': steps,
            'mapping_exists': map_path.exists(),
            'confirm_url': reverse('admin:data_migrator_run_bank_delete'),
            'back_url': reverse('admin:data_migrator_bankmigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_confirm.html', context)

    # ------------------------------------------------------------------
    # Delete execution view (POST only)
    # ------------------------------------------------------------------
    def _run_delete_view(self, request):
        if request.method != 'POST':
            return redirect(reverse('admin:data_migrator_bank_delete'))

        selected = request.POST.getlist('steps')
        deleted = {}
        error_msg = None

        try:
            from .config import DataMigratorConfiguration
            config = DataMigratorConfiguration()
            map_path = Path(config.MAPPING_FOLDER_PATH) / config.BANK_MAPPING_FILE
            mapping = json.loads(map_path.read_text()) if map_path.exists() else {}

            if 'cheques' in selected:
                from accounting.cheque_management.models import Cheque
                uuids = [uuid.UUID(v) for v in mapping.get('cheques', {}).values()]
                count, _ = Cheque.objects.filter(pk__in=uuids).delete()
                deleted['cheques'] = count
                mapping['cheques'] = {}

            if 'cheque_books' in selected:
                from accounting.cheque_management.models import ChequeBook
                uuids = [uuid.UUID(v) for v in mapping.get('cheque_books', {}).values()]
                count, _ = ChequeBook.objects.filter(pk__in=uuids).delete()
                deleted['cheque_books'] = count
                mapping['cheque_books'] = {}

            if 'bank_accounts' in selected:
                from accounting.bank_management.models import BankAccount
                uuids = [uuid.UUID(v) for v in mapping.get('bank_accounts', {}).values()]
                count, _ = BankAccount.objects.filter(pk__in=uuids).delete()
                deleted['bank_accounts'] = count
                mapping['bank_accounts'] = {}

            if 'banks' in selected:
                from accounting.bank_management.models import Bank
                uuids = [uuid.UUID(v) for v in mapping.get('banks', {}).values()]
                count, _ = Bank.objects.filter(pk__in=uuids).delete()
                deleted['banks'] = count
                mapping['banks'] = {}

            map_path.write_text(json.dumps(mapping, indent=2))

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Bank Delete Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'deleted': deleted,
            'error_msg': error_msg,
            'back_url': reverse('admin:data_migrator_bankmigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_results.html', context)

    # ------------------------------------------------------------------
    # Migration execution view  (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_bankmigrationproxy_changelist')
            )

        # ---- collect form values ----
        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_banks = request.POST.get('migrate_banks') == 'on'
        migrate_bank_accounts = request.POST.get('migrate_bank_accounts') == 'on'
        migrate_cheque_books = request.POST.get('migrate_cheque_books') == 'on'
        migrate_cheques = request.POST.get('migrate_cheques') == 'on'

        if not any([migrate_banks, migrate_bank_accounts, migrate_cheque_books, migrate_cheques]):
            messages.error(request, 'Please tick at least one migration target.')
            return redirect(
                reverse('admin:data_migrator_bankmigrationproxy_changelist')
            )

        # ---- capture stdout so we can display it in the results page ----
        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .connection import MSSM
            from .bank_migrator.bank_migration_orchestrator import BankMigrationOrchestrator

            old_conn = MSSM().get_old_db_connection()
            orchestrator = BankMigrationOrchestrator(old_conn)

            # Apply user-supplied options to all migrators
            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.bank_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.bank_account_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.cheque_book_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.cheque_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            # Run selected migrations in dependency order
            if migrate_banks:
                orchestrator.bank_migrator.migrate_all(batch_size=batch_size)
            if migrate_bank_accounts:
                orchestrator.bank_account_migrator.migrate_all(batch_size=batch_size)
            if migrate_cheque_books:
                orchestrator.cheque_book_migrator.migrate_all(batch_size=batch_size)
            if migrate_cheques:
                orchestrator.cheque_migrator.migrate_all(batch_size=batch_size)

            orchestrator.mapper.save()
            stats = orchestrator.get_stats()
            old_conn.close()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Bank Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/data_migrator/bank_migration_results.html', context)


# ===========================================================================
# COA Migration
# ===========================================================================

@admin.register(COAMigrationProxy)
class COAMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating the Chart of Accounts from KGeCom (old MSSQL)
    into Nexora ERP.  No DB table is involved – this is a pure migration tool.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_coa_migration',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate Chart of Accounts from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
        }
        return render(request, 'admin/data_migrator/coa_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view  (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_coamigrationproxy_changelist')
            )

        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_coa = request.POST.get('migrate_coa') == 'on'

        if not migrate_coa:
            messages.error(request, 'Please tick the COA migration checkbox to proceed.')
            return redirect(
                reverse('admin:data_migrator_coamigrationproxy_changelist')
            )

        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None

        try:
            from .connection import MSSM
            from .accounting_migrator.account_migration_orchestrator import (
                AccountMigrationOrchestrator,
            )

            old_conn = MSSM().get_old_db_connection()

            orchestrator = AccountMigrationOrchestrator(old_conn)
            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.coa_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            orchestrator.run_migration(batch_size=batch_size)
            stats = orchestrator.get_stats()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            try:
                orchestrator.cleanup()
            except Exception:
                pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'COA Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/data_migrator/coa_migration_results.html', context)


# ===========================================================================
# Journal Migration
# ===========================================================================

@admin.register(JournalMigrationProxy)
class JournalMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating Journals (VoucherType) and Vouchers from
    KGeCom (old MSSQL) into Nexora ERP via Django ORM.
    No DB table is involved – this is a pure migration tool.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_journal_migration',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate Journals & Vouchers from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
        }
        return render(request, 'admin/data_migrator/journal_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view  (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_journalmigrationproxy_changelist')
            )

        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_journals = request.POST.get('migrate_journals') == 'on'
        migrate_vouchers = request.POST.get('migrate_vouchers') == 'on'
        journals_only = request.POST.get('journals_only') == 'on'
        vouchers_only = request.POST.get('vouchers_only') == 'on'

        if not any([migrate_journals, migrate_vouchers, journals_only, vouchers_only]):
            messages.error(request, 'Please select at least one migration option.')
            return redirect(
                reverse('admin:data_migrator_journalmigrationproxy_changelist')
            )

        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .connection import MSSM
            from .accounting_migrator.journal_migrator.journal_migration_orchestrator import (
                JournalMigrationOrchestrator,
            )

            old_conn = MSSM().get_old_db_connection()
            orchestrator = JournalMigrationOrchestrator(old_conn)
            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.journal_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.voucher_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            if journals_only:
                orchestrator.run_journals_only(batch_size=batch_size)
            elif vouchers_only:
                orchestrator.run_vouchers_only(batch_size=batch_size)
            else:
                # Full migration (journals + vouchers) or selective
                orchestrator.run_migration(batch_size=batch_size)

            stats = orchestrator.get_stats()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Journal Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/data_migrator/journal_migration_results.html', context)


# ===========================================================================
# Inventory Migration
# ===========================================================================

@admin.register(InventoryMigrationProxy)
class InventoryMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating inventory data from KGeCom (old MSSQL)
    into Nexora ERP via Django ORM.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_inventory_migration',
            ),
            path(
                'delete/',
                self.admin_site.admin_view(self._delete_view),
                name='data_migrator_inventory_delete',
            ),
            path(
                'delete/run/',
                self.admin_site.admin_view(self._run_delete_view),
                name='data_migrator_run_inventory_delete',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate Inventory Data from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
            'delete_url': reverse('admin:data_migrator_inventory_delete'),
        }
        return render(request, 'admin/data_migrator/inventory_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view  (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_inventorymigrationproxy_changelist')
            )

        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_units = request.POST.get('migrate_units') == 'on'
        migrate_categories = request.POST.get('migrate_categories') == 'on'
        migrate_subcategories = request.POST.get('migrate_subcategories') == 'on'
        migrate_items = request.POST.get('migrate_items') == 'on'
        migrate_warehouses = request.POST.get('migrate_warehouses') == 'on'

        if not any([migrate_units, migrate_categories, migrate_subcategories, migrate_items, migrate_warehouses]):
            messages.error(request, 'Please tick at least one migration target.')
            return redirect(
                reverse('admin:data_migrator_inventorymigrationproxy_changelist')
            )

        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .connection import MSSM
            from .inventory_migrator.inventory_migration_orchestrator import InventoryMigrationOrchestrator

            old_conn = MSSM().get_old_db_connection()
            orchestrator = InventoryMigrationOrchestrator(old_conn)

            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.unit_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.category_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.subcategory_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.item_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.warehouse_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            if migrate_units:
                orchestrator.unit_migrator.migrate_all(batch_size=batch_size)
            if migrate_categories:
                orchestrator.category_migrator.migrate_all(batch_size=batch_size)
            if migrate_subcategories:
                orchestrator.subcategory_migrator.migrate_all(batch_size=batch_size)
            if migrate_items:
                orchestrator.item_migrator.migrate_all(batch_size=batch_size)
            if migrate_warehouses:
                orchestrator.warehouse_migrator.migrate_all(batch_size=batch_size)

            orchestrator.mapper.save()
            stats = orchestrator.get_stats()
            old_conn.close()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Inventory Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/data_migrator/inventory_migration_results.html', context)

    # ------------------------------------------------------------------
    # Delete confirmation view
    # ------------------------------------------------------------------
    def _delete_view(self, request):
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.INVENTORY_MAPPING_FILE
        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass
        steps = [
            {'key': 'warehouses',    'label': 'Warehouses',        'count': len(mapping.get('warehouses', {}))},
            {'key': 'items',         'label': 'Items',             'count': len(mapping.get('items', {}))},
            {'key': 'subcategories', 'label': 'Item Sub-Categories','count': len(mapping.get('subcategories', {}))},
            {'key': 'categories',    'label': 'Item Categories',   'count': len(mapping.get('categories', {}))},
            {'key': 'units',         'label': 'Units of Measure',  'count': len(mapping.get('units', {}))},
        ]
        context = {
            **self.admin_site.each_context(request),
            'title': 'Delete Inventory Migration Data',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'steps': steps,
            'mapping_exists': map_path.exists(),
            'confirm_url': reverse('admin:data_migrator_run_inventory_delete'),
            'back_url': reverse('admin:data_migrator_inventorymigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_confirm.html', context)

    # ------------------------------------------------------------------
    # Delete execution view (POST only)
    # ------------------------------------------------------------------
    def _run_delete_view(self, request):
        if request.method != 'POST':
            return redirect(reverse('admin:data_migrator_inventory_delete'))

        selected = request.POST.getlist('steps')
        deleted = {}
        error_msg = None

        try:
            from .config import DataMigratorConfiguration
            config = DataMigratorConfiguration()
            map_path = Path(config.MAPPING_FOLDER_PATH) / config.INVENTORY_MAPPING_FILE
            mapping = json.loads(map_path.read_text()) if map_path.exists() else {}

            # Delete in reverse dependency order
            if 'warehouses' in selected:
                from inventory_management.warehouse_management.models import Warehouse
                uuids = [uuid.UUID(v) for v in mapping.get('warehouses', {}).values()]
                count, _ = Warehouse.objects.filter(pk__in=uuids).delete()
                deleted['warehouses'] = count
                mapping['warehouses'] = {}

            if 'items' in selected:
                from inventory_management.models import Item
                uuids = [uuid.UUID(v) for v in mapping.get('items', {}).values()]
                count, _ = Item.objects.filter(pk__in=uuids).delete()
                deleted['items'] = count
                mapping['items'] = {}

            if 'subcategories' in selected:
                from inventory_management.models import ItemSubCategory
                uuids = [uuid.UUID(v) for v in mapping.get('subcategories', {}).values()]
                count, _ = ItemSubCategory.objects.filter(pk__in=uuids).delete()
                deleted['subcategories'] = count
                mapping['subcategories'] = {}

            if 'categories' in selected:
                from inventory_management.models import ItemCategory
                uuids = [uuid.UUID(v) for v in mapping.get('categories', {}).values()]
                count, _ = ItemCategory.objects.filter(pk__in=uuids).delete()
                deleted['categories'] = count
                mapping['categories'] = {}

            if 'units' in selected:
                from inventory_management.models import UnitOfMeasure
                uuids = [uuid.UUID(v) for v in mapping.get('units', {}).values()]
                count, _ = UnitOfMeasure.objects.filter(pk__in=uuids).delete()
                deleted['units'] = count
                mapping['units'] = {}

            map_path.write_text(json.dumps(mapping, indent=2))

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Inventory Delete Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'deleted': deleted,
            'error_msg': error_msg,
            'back_url': reverse('admin:data_migrator_inventorymigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_results.html', context)


# ===========================================================================
# Project & Cost-Center Migration
# ===========================================================================

@admin.register(ProjectCostCenterMigrationProxy)
class ProjectCostCenterMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating Projects and Cost Centers from KGeCom
    (Accounting_CostCenterType / Accounting_CostCenter) into Nexora ERP.
    Each old CostCenterType row creates both a ProjectType and a CostCenterType.
    Each old CostCenter row creates both a Project and a CostCenter.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_project_migration',
            ),
            path(
                'delete/',
                self.admin_site.admin_view(self._delete_view),
                name='data_migrator_project_delete',
            ),
            path(
                'delete/run/',
                self.admin_site.admin_view(self._run_delete_view),
                name='data_migrator_run_project_delete',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate Projects & Cost Centers from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
            'delete_url': reverse('admin:data_migrator_project_delete'),
        }
        return render(request, 'admin/data_migrator/project_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_projectcostcentermigrationproxy_changelist')
            )

        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_types = request.POST.get('migrate_types') == 'on'
        migrate_centers = request.POST.get('migrate_centers') == 'on'

        if not any([migrate_types, migrate_centers]):
            messages.error(request, 'Please tick at least one migration target.')
            return redirect(
                reverse('admin:data_migrator_projectcostcentermigrationproxy_changelist')
            )

        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .connection import MSSM
            from .project_migrator.project_migrator.project_migration_orchestrator import ProjectMigrationOrchestrator

            old_conn = MSSM().get_old_db_connection()
            orchestrator = ProjectMigrationOrchestrator(old_conn)

            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.type_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.center_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            if migrate_types:
                orchestrator.type_migrator.migrate_all(batch_size=batch_size)
            if migrate_centers:
                orchestrator.center_migrator.migrate_all(batch_size=batch_size)

            orchestrator.mapper.save()
            stats = orchestrator.get_stats()
            old_conn.close()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Project & Cost-Center Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/data_migrator/project_migration_results.html', context)

    # ------------------------------------------------------------------
    # Delete confirmation view
    # ------------------------------------------------------------------
    def _delete_view(self, request):
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.PROJECT_MAPPING_FILE
        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass
        steps = [
            {
                'key': 'cost_centers',
                'label': 'Projects & Cost Centers',
                'count': len(mapping.get('cost_centers', {})),
            },
            {
                'key': 'cc_types',
                'label': 'Project Types & Cost Center Types',
                'count': len(mapping.get('cc_types', {})),
            },
        ]
        context = {
            **self.admin_site.each_context(request),
            'title': 'Delete Project & Cost-Center Migration Data',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'steps': steps,
            'mapping_exists': map_path.exists(),
            'confirm_url': reverse('admin:data_migrator_run_project_delete'),
            'back_url': reverse('admin:data_migrator_projectcostcentermigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_confirm.html', context)

    # ------------------------------------------------------------------
    # Delete execution view (POST only)
    # ------------------------------------------------------------------
    def _run_delete_view(self, request):
        if request.method != 'POST':
            return redirect(reverse('admin:data_migrator_project_delete'))

        selected = request.POST.getlist('steps')
        deleted = {}
        error_msg = None

        try:
            from .config import DataMigratorConfiguration
            config = DataMigratorConfiguration()
            map_path = Path(config.MAPPING_FOLDER_PATH) / config.PROJECT_MAPPING_FILE
            mapping = json.loads(map_path.read_text()) if map_path.exists() else {}

            # Delete cost_centers first (Projects + CostCenters reference cc_types)
            if 'cost_centers' in selected:
                from project_management.models import Project
                from cost_center.models import CostCenter
                cost_centers_map = mapping.get('cost_centers', {})
                project_codes = [v['project_code'] for v in cost_centers_map.values() if v.get('project_code')]
                cc_uuids = [uuid.UUID(v['cost_center_uuid']) for v in cost_centers_map.values() if v.get('cost_center_uuid')]
                cc_count, _ = CostCenter.objects.filter(pk__in=cc_uuids).delete()
                proj_count, _ = Project.objects.filter(project_code__in=project_codes).delete()
                deleted['cost_centers'] = cc_count + proj_count
                mapping['cost_centers'] = {}

            if 'cc_types' in selected:
                from project_management.models import ProjectType
                from cost_center.models import CostCenterType
                cc_types_map = mapping.get('cc_types', {})
                pt_uuids = [uuid.UUID(v['project_type_uuid']) for v in cc_types_map.values() if v.get('project_type_uuid')]
                cct_uuids = [uuid.UUID(v['cost_center_type_uuid']) for v in cc_types_map.values() if v.get('cost_center_type_uuid')]
                cct_count, _ = CostCenterType.objects.filter(pk__in=cct_uuids).delete()
                pt_count, _ = ProjectType.objects.filter(pk__in=pt_uuids).delete()
                deleted['cc_types'] = cct_count + pt_count
                mapping['cc_types'] = {}

            map_path.write_text(json.dumps(mapping, indent=2))

            # Also clear flat compat files if cost_centers were cleared
            if 'cost_centers' in selected:
                cc_compat = Path(config.MAPPING_FOLDER_PATH) / config.COST_CENTER_MAPPING_FILE
                proj_compat = Path(config.MAPPING_FOLDER_PATH) / config.PROJECT_CODE_COMPAT_FILE
                if cc_compat.exists():
                    cc_compat.write_text(json.dumps({}, indent=2))
                if proj_compat.exists():
                    proj_compat.write_text(json.dumps({}, indent=2))

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Project & Cost-Center Delete Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'deleted': deleted,
            'error_msg': error_msg,
            'back_url': reverse('admin:data_migrator_projectcostcentermigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_results.html', context)


# ===========================================================================
# BOQ & Budget Migration
# ===========================================================================

@admin.register(BOQMigrationProxy)
class BOQMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating BOQ data from KGeCom (old MSSQL) into Nexora ERP.
    Pipeline (3 steps):
      Step 1 – ProjectWorks  (Erp.OrderMaster → ProjectWorks)
      Step 2 – BOQ Headers   (Erp.OrderMaster → BOQHeader)
               Line Items    (Erp.OrderDetail → BOQHeaderLineItem)
      Step 3 – Budget        (Erp.FinishProductBOM → BOQBudgetingHeader
                                                    + BOQBudgetVersion
                                                    + BOQBudgetingLine)
    Requires: Project/CostCenter migration and Inventory migration completed first.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_boq_migration',
            ),
            path(
                'delete/',
                self.admin_site.admin_view(self._delete_view),
                name='data_migrator_boq_delete',
            ),
            path(
                'delete/run/',
                self.admin_site.admin_view(self._run_delete_view),
                name='data_migrator_run_boq_delete',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate BOQ & Budget Data from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
            'delete_url': reverse('admin:data_migrator_boq_delete'),
        }
        return render(request, 'admin/data_migrator/boq_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_boqmigrationproxy_changelist')
            )

        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_project_works = request.POST.get('migrate_project_works') == 'on'
        migrate_boq = request.POST.get('migrate_boq') == 'on'
        migrate_budget = request.POST.get('migrate_budget') == 'on'

        if not any([migrate_project_works, migrate_boq, migrate_budget]):
            messages.error(request, 'Please tick at least one migration target.')
            return redirect(
                reverse('admin:data_migrator_boqmigrationproxy_changelist')
            )

        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .connection import MSSM
            from data_migrator.project_migrator.boq_migrator.boq_migration_orchestrator import BOQMigrationOrchestrator

            old_conn = MSSM().get_old_db_connection()
            orchestrator = BOQMigrationOrchestrator(old_conn)

            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.project_works_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.boq_header_migrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.budget_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            if migrate_project_works:
                orchestrator.project_works_migrator.migrate_all(batch_size=batch_size)
            if migrate_boq:
                orchestrator.boq_header_migrator.migrate_all(batch_size=batch_size)
            if migrate_budget:
                orchestrator.budget_migrator.migrate_all(batch_size=batch_size)

            orchestrator.mapper.save()
            stats = orchestrator.get_stats()
            old_conn.close()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'BOQ & Budget Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/data_migrator/boq_migration_results.html', context)

    # ------------------------------------------------------------------
    # Delete confirmation view
    # ------------------------------------------------------------------
    def _delete_view(self, request):
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.BOQ_MAPPING_FILE
        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass
        steps = [
            {'key': 'budget_lines',   'label': 'Budget Lines (BOQBudgetingLine)',            'count': len(mapping.get('budget_lines', {}))},
            {'key': 'budget_headers', 'label': 'Budget Headers + Versions (BOQBudgetingHeader)', 'count': len(mapping.get('budget_headers', {}))},
            {'key': 'boq_line_items', 'label': 'BOQ Line Items (BOQHeaderLineItem)',           'count': len(mapping.get('boq_line_items', {}))},
            {'key': 'boq_headers',    'label': 'BOQ Headers (BOQHeader)',                      'count': len(mapping.get('boq_headers', {}))},
            {'key': 'project_works',  'label': 'Project Works (ProjectWorks)',                 'count': len(mapping.get('project_works', {}))},
        ]
        context = {
            **self.admin_site.each_context(request),
            'title': 'Delete BOQ & Budget Migration Data',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'steps': steps,
            'mapping_exists': map_path.exists(),
            'confirm_url': reverse('admin:data_migrator_run_boq_delete'),
            'back_url': reverse('admin:data_migrator_boqmigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_confirm.html', context)

    # ------------------------------------------------------------------
    # Delete execution view (POST only)
    # ------------------------------------------------------------------
    def _run_delete_view(self, request):
        if request.method != 'POST':
            return redirect(reverse('admin:data_migrator_boq_delete'))

        selected = request.POST.getlist('steps')
        deleted = {}
        error_msg = None

        try:
            from .config import DataMigratorConfiguration
            config = DataMigratorConfiguration()
            map_path = Path(config.MAPPING_FOLDER_PATH) / config.BOQ_MAPPING_FILE
            mapping = json.loads(map_path.read_text()) if map_path.exists() else {}

            # Delete in strict reverse-dependency order:
            # budget_lines → budget_headers (cascades versions) → boq_line_items → boq_headers → project_works

            if 'budget_lines' in selected:
                from project_management.budgeting_and_estimation.models import BOQBudgetingLine
                uuids = [uuid.UUID(v) for v in mapping.get('budget_lines', {}).values()]
                count, _ = BOQBudgetingLine.objects.filter(pk__in=uuids).delete()
                deleted['budget_lines'] = count
                mapping['budget_lines'] = {}

            if 'budget_headers' in selected:
                from project_management.budgeting_and_estimation.models import BOQBudgetingHeader
                uuids = [uuid.UUID(v) for v in mapping.get('budget_headers', {}).values()]
                # CASCADE from BOQBudgetingHeader → BOQBudgetVersion
                count, _ = BOQBudgetingHeader.objects.filter(pk__in=uuids).delete()
                deleted['budget_headers'] = count
                mapping['budget_headers'] = {}

            if 'boq_line_items' in selected:
                from project_management.boq_management.models import BOQHeaderLineItem
                pks = [int(v) for v in mapping.get('boq_line_items', {}).values()]
                count, _ = BOQHeaderLineItem.objects.filter(pk__in=pks).delete()
                deleted['boq_line_items'] = count
                mapping['boq_line_items'] = {}

            if 'boq_headers' in selected:
                from project_management.boq_management.models import BOQHeader
                pks = [int(v) for v in mapping.get('boq_headers', {}).values()]
                count, _ = BOQHeader.objects.filter(pk__in=pks).delete()
                deleted['boq_headers'] = count
                mapping['boq_headers'] = {}

            if 'project_works' in selected:
                from project_management.models import ProjectWorks
                work_ids = list(mapping.get('project_works', {}).values())
                count, _ = ProjectWorks.objects.filter(project_work_id__in=work_ids).delete()
                deleted['project_works'] = count
                mapping['project_works'] = {}

            map_path.write_text(json.dumps(mapping, indent=2))

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()

        context = {
            **self.admin_site.each_context(request),
            'title': 'BOQ & Budget Delete Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'deleted': deleted,
            'error_msg': error_msg,
            'back_url': reverse('admin:data_migrator_boqmigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_results.html', context)


# =============================================================================
# Requisition Migration
# =============================================================================

@admin.register(RequisitionMigrationProxy)
class RequisitionMigrationAdmin(admin.ModelAdmin):
    """Admin tool for migrating KGeCom Requisitions into NEXORA ERP."""

    def has_add_permission(self, request):        return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False
    def has_view_permission(self, request, obj=None):   return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='data_migrator_run_requisition_migration',
            ),
            path(
                'delete/',
                self.admin_site.admin_view(self._delete_view),
                name='data_migrator_requisition_delete',
            ),
            path(
                'delete/run/',
                self.admin_site.admin_view(self._run_delete_view),
                name='data_migrator_run_requisition_delete',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Changelist — renders the migration form instead of a record list
    # ------------------------------------------------------------------

    def changelist_view(self, request, extra_context=None):
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.REQUISITION_MAPPING_FILE

        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass

        context = {
            **self.admin_site.each_context(request),
            'title': 'KGeCom Requisition Migration',
            'app_label': self.model._meta.app_label,
            'opts': self.model._meta,
            'run_url': reverse('admin:data_migrator_run_requisition_migration'),
            'delete_url': reverse('admin:data_migrator_requisition_delete'),
            'mapping_stats': {
                'requisitions': len(mapping.get('requisitions', {})),
                'line_items': len(mapping.get('requisition_line_items', {})),
                'consumption_updates': len(mapping.get('consumption_updates', {})),
            },
        }
        return render(request, 'admin/data_migrator/requisition_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view (POST only)
    # ------------------------------------------------------------------

    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_requisitionmigrationproxy_changelist')
            )

        migrate_boq = 'migrate_boq' in request.POST
        migrate_general = 'migrate_general' in request.POST

        if not migrate_boq and not migrate_general:
            messages.error(request, 'Please tick at least one migration target.')
            return redirect(
                reverse('admin:data_migrator_requisitionmigrationproxy_changelist')
            )

        batch_size = int(request.POST.get('batch_size') or 100)
        continue_on_error = 'continue_on_error' in request.POST

        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .config import DataMigratorConfiguration
            from .connection import MSSM
            from .project_migrator.requisition_migrator import RequisitionMigrationOrchestrator

            config = DataMigratorConfiguration()
            config.CONTINUE_ON_ERROR = continue_on_error

            old_conn = MSSM().get_old_db_connection()
            orchestrator = RequisitionMigrationOrchestrator(old_conn)
            orchestrator.migrator.config.CONTINUE_ON_ERROR = continue_on_error

            orchestrator.migrator.migrate_all(
                migrate_boq=migrate_boq,
                migrate_general=migrate_general,
                batch_size=batch_size,
            )
            orchestrator.mapper.save()
            stats = orchestrator.get_stats()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Requisition Migration Results',
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
            'migrated_boq': migrate_boq,
            'migrated_general': migrate_general,
        }
        return render(request, 'admin/data_migrator/requisition_migration_results.html', context)

    # ------------------------------------------------------------------
    # Delete confirmation view
    # ------------------------------------------------------------------

    def _delete_view(self, request):
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.REQUISITION_MAPPING_FILE

        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass

        steps = [
            {
                'key': 'consumption_revert',
                'label': 'Revert BOQBudgetingLine consumption',
                'description': 'Subtract requisition quantities from BOQBudgetingLine.consumption',
                'count': len(mapping.get('consumption_updates', {})),
            },
            {
                'key': 'requisitions',
                'label': 'Requisitions (cascades line items)',
                'description': 'Delete Requisition records; RequisitionLineItem cascades automatically',
                'count': len(mapping.get('requisitions', {})),
            },
        ]

        context = {
            **self.admin_site.each_context(request),
            'title': 'Delete Requisition Migration Data',
            'app_label': self.model._meta.app_label,
            'steps': steps,
            'mapping_exists': map_path.exists(),
            'confirm_url': reverse('admin:data_migrator_run_requisition_delete'),
            'back_url': reverse('admin:data_migrator_requisitionmigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_confirm.html', context)

    # ------------------------------------------------------------------
    # Delete execution view (POST only)
    # ------------------------------------------------------------------

    def _run_delete_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:data_migrator_requisitionmigrationproxy_changelist')
            )

        selected = set(request.POST.getlist('steps'))
        from .config import DataMigratorConfiguration
        config = DataMigratorConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.REQUISITION_MAPPING_FILE

        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass

        deleted = {}
        error_msg = None

        try:
            # Step 1: Revert consumption on BOQBudgetingLine
            if 'consumption_revert' in selected:
                from project_management.budgeting_and_estimation.models import BOQBudgetingLine
                from django.db.models import F
                from decimal import Decimal as _Dec
                consumption_map = mapping.get('consumption_updates', {})
                reverted = 0
                for bl_uuid_str, entry in consumption_map.items():
                    try:
                        qty = _Dec(entry.get('total_added', '0'))
                        BOQBudgetingLine.objects.filter(
                            pk=uuid.UUID(bl_uuid_str)
                        ).update(consumption=F('consumption') - qty)
                        reverted += 1
                    except Exception:
                        pass
                deleted['consumption_revert'] = reverted
                mapping['consumption_updates'] = {}

            # Step 2: Delete Requisitions (RequisitionLineItem cascades)
            if 'requisitions' in selected:
                from requisition_management.models import Requisition
                req_uuids = [
                    uuid.UUID(v) for v in mapping.get('requisitions', {}).values()
                ]
                count, _ = Requisition.objects.filter(pk__in=req_uuids).delete()
                deleted['requisitions'] = count
                mapping['requisitions'] = {}
                mapping['requisition_line_items'] = {}

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            if map_path.exists() or deleted:
                map_path.write_text(json.dumps(mapping, indent=2))

        context = {
            **self.admin_site.each_context(request),
            'title': 'Requisition Migration Delete Results',
            'app_label': self.model._meta.app_label,
            'deleted': deleted,
            'error_msg': error_msg,
            'back_url': reverse('admin:data_migrator_requisitionmigrationproxy_changelist'),
        }
        return render(request, 'admin/data_migrator/migration_delete_results.html', context)
