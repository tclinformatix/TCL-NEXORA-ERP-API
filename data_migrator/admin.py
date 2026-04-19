import io
import sys
import traceback

from django.contrib import admin, messages
from django.shortcuts import render, redirect
from django.urls import path, reverse

from .models import BankMigrationProxy, COAMigrationProxy, JournalMigrationProxy, InventoryMigrationProxy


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
        }
        return render(request, 'admin/data_migrator/bank_migration_form.html', context)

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
