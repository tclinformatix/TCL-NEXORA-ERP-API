"""
Undo one migration module so it can be re-run from scratch.

Needed whenever a migrator is corrected after it has already written data — the
alternative is purging the whole database and replaying every earlier wave.

Deletes the records a module produced, plus its mappings, issues and run
history, so the next run starts clean. Self-referencing hierarchies (accounts,
categories) are deleted leaves-first because Django's PROTECT/RESTRICT would
otherwise refuse.
"""
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

#: module -> ordered list of 'app_label.ModelName', dependants FIRST.
MODULE_MODELS = {
    'accounting_foundation': [
        'accounting.JournalSequence',
        'accounting.Journal',
        'accounting.Account',          # hierarchical - handled leaves-first
    ],
    'project_cost_center': [
        'project_management.ProjectWorks',
        'project_management.Project',
        'cost_center.CostCenter',
        'cost_center.CostCenterType',
        'warehouse_management.Warehouse',
    ],
    'inventory_master': [
        'inventory_management.Item',
        'inventory_management.ItemSubCategory',
        'inventory_management.ItemCategory',
        'inventory_management.UnitOfMeasure',
    ],
    'supplier': [
        'supplier_management.VendorTypeAssignment',
        'supplier_management.VendorCapability',
        'supplier_management.Vendor',
        'supplier_management.VendorType',
        'procurement.TermsandConditions',
    ],
    'requisition': [
        'requisition_management.RequisitionLineItem',
        'requisition_management.Requisition',
    ],
    'inventory_transactions': [
        # Ledger rows first: they PROTECT the lines they point at.
        'stock_management.InventoryStockLedger',
        'stock_management.WarehouseStockBalance',
        'material_issue.MaterialIssueLineSource',
        'material_issue.MaterialIssueLineItem',
        'material_issue.MaterialIssue',
        'manage_material_recieve.GoodsReceiptNoteLineItem',
        'manage_material_recieve.GoodsReceiptNote',
    ],
    'purchase_order': [
        'procurement.PurchaseOrderLineItems',
        'procurement.PurchaseOrder',
        'procurement.RequisitionRaisedForPO',
    ],
    # No engine or layer rows are created by wave 13, so there is nothing else
    # to unwind — the M2M join rows cascade with the approvals.
    'signatory_history': [
        'signatory_layer.ERPSignatoryApproval',
    ],
    # ReconciledLine first: Reconciliation.reconciled_lines is SET_NULL, so
    # deleting the headers would orphan the ticks rather than remove them.
    'bank_reconciliation': [
        'bank_reconciliation.ReconciledLine',
        'bank_reconciliation.Reconciliation',
    ],
    'boq': [
        'budgeting_and_estimation.BOQBudgetingLine',
        'budgeting_and_estimation.BOQBudgetVersion',
        'budgeting_and_estimation.BOQBudgetingHeader',
        'boq_management.BOQHeaderLineItem',
        'boq_management.BOQHeader',
    ],
    'journal': [
        'accounting.JournalLine',
        'accounting.JournalEntry',
    ],
    'bank': [
        'cheque_management.Cheque',
        'cheque_management.ChequeLeaf',
        'cheque_management.ChequeBook',
        'bank_management.BankAccount',
        'bank_management.BankBranch',
        'bank_management.Bank',
        # The GL accounts this wave creates for bank accounts the old system
        # never tagged are NOT listed here: they live in accounting.Account
        # alongside the whole COA, so they can only be removed by provenance,
        # not by emptying a model. That is still to do.
    ],
}

#: Models whose parent FK points at themselves.
SELF_REFERENCING = {
    'accounting.Account': 'children',
    'inventory_management.ItemCategory': 'children',
}


def _migrated_subledger_policies():
    """
    The ``AccountSubLedgerPolicy`` rows wave 5 used to seed, as a queryset.

    Wave 5 no longer creates these — see ``bank_migrator/bank_foundation.py`` —
    but earlier runs did, so a reset has to take them back out. They are
    identified the way the old ``policy_accounts()`` chose them: the AP and AR
    control accounts, plus every vendor's own leaf account from wave 4's
    mappings. Policies on any other account were made by a human in Nexora and
    are left alone.
    """
    from accounting.models import Account
    from accounting.subsidiary_ledger_management.models import AccountSubLedgerPolicy

    from ...base.mapping_store import MappingStore, is_pending
    from ...config import DataMigratorConfiguration as config

    #: Old HeadGL ids: 'General Accounts Payable' and the customer-side parent.
    AP_CONTROL_OLD_ID, AR_CONTROL_OLD_ID = 50625261, 50625476

    accounts = MappingStore('accounting_foundation')
    accounts.load('accounts')

    target_pks = set()
    for old_id in (AP_CONTROL_OLD_ID, AR_CONTROL_OLD_ID):
        pk = accounts.get('accounts', old_id)
        if pk and not is_pending(pk):
            target_pks.add(pk)

    vendors = MappingStore('supplier')
    vendors.load('vendors')
    target_pks.update(
        extra['account_uuid']
        for extra in vendors.as_extra_dict('vendors').values()
        if extra.get('account_uuid')
    )

    if not target_pks:
        return AccountSubLedgerPolicy.objects.none()
    return AccountSubLedgerPolicy.objects.filter(
        company=config.COMPANY,
        account__in=Account.objects.filter(pk__in=target_pks),
    )


#: module -> extra cleanup that cannot be expressed as "empty this model".
#: Each entry is a callable returning the queryset to delete.
MODULE_EXTRA_CLEANUP = {
    'bank': [('sub-ledger policies seeded by wave 5', _migrated_subledger_policies)],
}


class Command(BaseCommand):
    help = "Delete everything one migration module produced, so it can be re-run"

    def add_arguments(self, parser):
        parser.add_argument('module', help="Module name from the registry")
        parser.add_argument('--confirm', action='store_true',
                            help="Actually delete (default is a preview)")
        parser.add_argument('--keep-mappings', action='store_true',
                            help="Leave MigrationMap rows in place")
        parser.add_argument('--extras-only', action='store_true',
                            help="Run ONLY this module's extra cleanup, leaving its "
                                 "migrated records and mappings untouched. Use when a "
                                 "step was withdrawn from a wave and its output has to "
                                 "go without re-migrating the wave.")

    def handle(self, *args, **options):
        module = options['module']
        models = MODULE_MODELS.get(module)
        if models is None:
            raise CommandError(
                f"No reset recipe for '{module}'. Known: {', '.join(sorted(MODULE_MODELS))}"
            )

        extras = MODULE_EXTRA_CLEANUP.get(module, [])
        extras_only = options['extras_only']
        if extras_only and not extras:
            raise CommandError(f"'{module}' has no extra cleanup to run on its own.")
        if extras_only:
            models = []

        counts = {}
        for label in models:
            model = self._model(label)
            counts[label] = model.objects.count()

        from ...models import MigrationIssue, MigrationMap, MigrationRun
        map_count = 0 if extras_only else MigrationMap.objects.filter(module=module).count()

        # ASCII only: this lands on a Windows console whose stdout is cp1252.
        heading = f"\nReset '{module}'" + (" - extra cleanup only" if extras_only else "")
        self.stdout.write(self.style.MIGRATE_HEADING(heading))
        for label, count in counts.items():
            self.stdout.write(f"  {label:<44} {count}")
        for description, build_queryset in extras:
            self.stdout.write(f"  {description:<44} {build_queryset().count()}")
        if not extras_only:
            self.stdout.write(f"  {'MigrationMap rows':<44} {map_count}")

        if not options['confirm']:
            self.stdout.write(self.style.WARNING(
                f"\nPreview only. Re-run with --confirm to delete."
            ))
            return

        deleted = 0
        for label in models:
            deleted += self._delete(label)

        # Records this module produced that no model can be emptied to remove.
        for description, build_queryset in extras:
            with transaction.atomic():
                count = build_queryset().delete()[0]
            deleted += count
            self.stdout.write(f"  deleted {count:>6} {description}")

        if not extras_only and not options['keep_mappings']:
            MigrationIssue.objects.filter(module=module).delete()
            MigrationMap.objects.filter(module=module).delete()
            MigrationRun.objects.filter(module=module).delete()
            self.stdout.write(f"  cleared {map_count} mapping(s) and run history")

        self.stdout.write(self.style.SUCCESS(f"\nDeleted {deleted} record(s)."))

    # -------------------------------------------------------------- internals

    @staticmethod
    def _model(label):
        app_label, model_name = label.split('.')
        return apps.get_model(app_label, model_name)

    def _delete(self, label):
        model = self._model(label)
        related = SELF_REFERENCING.get(label)

        if not related:
            with transaction.atomic():
                count = model.objects.all().delete()[0]
            self.stdout.write(f"  deleted {count:>6} from {label}")
            return count

        # Hierarchical: strip leaves repeatedly until the tree is gone. A single
        # bulk delete would hit the self-FK's on_delete guard.
        total = 0
        while model.objects.exists():
            leaves = model.objects.filter(**{f'{related}__isnull': True})
            if not leaves.exists():
                raise CommandError(
                    f"{label}: {model.objects.count()} rows remain but none are "
                    "leaves — the hierarchy has a cycle."
                )
            with transaction.atomic():
                total += leaves.delete()[0]
        self.stdout.write(f"  deleted {total:>6} from {label} (leaves-first)")
        return total
