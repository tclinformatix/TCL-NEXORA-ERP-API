"""
X-06: every Sales / Production / Inter-company menu key declares the actions its pages need.

The registry is filled by the view decorators, so an action enforced in a view is always in it.
What can drift is the other direction: a page (or HRM grant) expecting an action that no view
declares, or a feature losing its history actions in a refactor. This pins the expected set per
menu key (``Nexora Frontend/src/assets/data/menu-items.js``); HRM's ``reconcile_permissions --check``
then compares the registry with the HRM rows.
"""
from django.test import SimpleTestCase

from permission_manager.registry import PERMISSION_REGISTRY, load_all_permission_modules

HISTORY = {'audit-view', 'audit-view-model'}

EXPECTED = {
    # --- sales
    'sales-configuration': {'view', 'update', 'audit-view-model'},
    'customer-groups': {'view', 'create', 'update', 'delete'} | HISTORY,
    'payment-terms': {'view', 'create', 'update', 'delete'} | HISTORY,
    'customers': {'view', 'create', 'update', 'delete', 'credit-hold'} | HISTORY,
    'price-lists': {'view', 'create', 'update', 'delete', 'submit'} | HISTORY,
    'quotations': {'view', 'create', 'update', 'delete', 'submit', 'revise', 'mark-lost', 'cancel',
                   'override-discount', 'export'} | HISTORY,
    'sales-orders': {'view', 'create', 'update', 'delete', 'submit', 'hold', 'close', 'cancel',
                     'override-credit', 'override-discount', 'export'} | HISTORY,
    'deliveries': {'view', 'create', 'update', 'dispatch', 'reverse', 'cancel', 'override-credit', 'export'} | HISTORY,
    'sales-invoices': {'view', 'create', 'update', 'delete', 'submit', 'reverse', 'cancel',
                       'override-credit', 'override-discount', 'export'} | HISTORY,
    'collections': {'view', 'allocate', 'certificate', 'post-certificate', 'reverse-certificate',
                    'cancel-certificate'} | HISTORY,
    'receivables': {'view', 'create', 'export'} | HISTORY,
    'revenue': {'view', 'approve', 'reverse'} | HISTORY,
    'sales-returns': {'view', 'create', 'update', 'delete', 'approve', 'reverse', 'cancel'} | HISTORY,
    'credit-notes': {'view', 'create', 'update', 'delete', 'submit', 'reverse', 'cancel',
                     'override-discount', 'export'} | HISTORY,
    'debit-notes': {'view', 'create', 'update', 'delete', 'submit', 'reverse', 'cancel',
                    'override-discount'} | HISTORY,
    'write-offs': {'view', 'create', 'update', 'approve', 'reverse', 'cancel'} | HISTORY,
    'intercompany': {'view', 'create', 'update'} | HISTORY,
    'sales-reports': {'view', 'export'},
    # --- production
    'production-configuration': {'view', 'update', 'audit-view-model'},
    'work-centers': {'view', 'create', 'update', 'delete'} | HISTORY,
    'routings': {'view', 'create', 'update', 'delete'} | HISTORY,
    'bom': {'view', 'create', 'update', 'delete', 'submit'} | HISTORY,
    'production-orders': {'view', 'create', 'update', 'delete', 'submit', 'release', 'complete',
                          'cancel', 'export'} | HISTORY,
    'production-execution': {'view', 'create', 'update', 'delete', 'post', 'submit', 'qc', 'cancel'} | HISTORY,
    'production-costing': {'view', 'close', 'reopen'} | HISTORY,
    'production-overhead': {'view', 'create', 'update', 'submit', 'cancel'} | HISTORY,
    'production-mrp': {'view', 'create', 'update'} | HISTORY,
    'production-reports': {'view', 'export'},
}

# Menu-only features: the page is a dashboard gated by HRM's menu 'view'; its data API is gated
# on the report hub's 'view' (sales-reports / production-reports), by design (Phase 4c).
MENU_ONLY = {'sales-analytics', 'production-analytics'}


class SalesProductionRegistryTest(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        load_all_permission_modules()
        cls.registry = {feature: {action for action, _ in entries}
                        for feature, entries in PERMISSION_REGISTRY.items()}

    def test_every_menu_key_declares_its_actions(self):
        for feature, actions in EXPECTED.items():
            with self.subTest(feature=feature):
                missing = actions - self.registry.get(feature, set())
                self.assertEqual(missing, set(), f'{feature} is missing {sorted(missing)}')

    def test_no_undeclared_actions_crept_in(self):
        """A new action is a new HRM grant; adding one should be a decision, recorded here."""
        for feature, actions in EXPECTED.items():
            with self.subTest(feature=feature):
                extra = self.registry.get(feature, set()) - actions - {'bulk-upload-csv', 'bulk-upload-excel',
                                                                       'bulk-upload-json'}
                self.assertEqual(extra, set(), f'{feature} declares {sorted(extra)} not listed in EXPECTED')

    def test_menu_only_dashboards_have_no_erp_gate(self):
        for feature in MENU_ONLY:
            self.assertNotIn(feature, self.registry)

    def test_certificate_transitions_have_their_own_actions(self):
        from sales.receivables.views import WithholdingCertificateViewSet as View
        sources = {source for action, source in PERMISSION_REGISTRY['collections'] if action == 'certificate'}
        self.assertFalse(any(name in source for source in sources
                             for name in ('post_certificate', 'reverse_certificate', 'cancel_certificate')))
        self.assertTrue(hasattr(View, 'post_certificate'))
