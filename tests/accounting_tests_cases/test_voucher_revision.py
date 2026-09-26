"""
A signatory revising a submitted voucher before approving it.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from accounting.journal.serializers import (
    JournalEntryDetailSerializer, JournalEntrySerializer, JournalLineUpdateSerializer,
)
from accounting.journal.util_funcs.voucher_revision import VoucherRevisionService
from accounting.models import Account, CompanyAccountingConfig, Currency, Journal, JournalEntry, JournalLine
from cost_center.models import CostCenter
from snapshot.models import EmployeeModelSnapshot
from system_manager.signatory_layer.models import (
    ERPSignatoryApproval, ERPSignatoryEngine, ERPSignatoryLayer,
)
from tests.db.base import TestBaseDatabase

D = Decimal


class VoucherRevisionTests(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        currency = Currency.objects.create(company=self.company_01, code='BDT', name='Taka', symbol='৳', precision=2)
        CompanyAccountingConfig.objects.create(company=self.company_01, currency=currency, coa_type='SINGLE')
        self.journal = Journal.objects.create(
            company=self.company_01, code='GEN', name='General Journal', category='GENERAL',
            sequence_prefix='GEN', default_currency=currency,
        )
        self.cost_center = CostCenter.objects.create(cost_center_name='Head Office', short_name='HO')
        self.cash, self.revenue, self.expense = (
            Account.objects.create(
                company=self.company_01, code=code, name=name, account_type=kind, normal_balance=side,
                is_header=False, created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )
            for code, name, kind, side in (
                ('1000', 'Cash', 'ASSET', 'DEBIT'),
                ('4000', 'Revenue', 'REVENUE', 'CREDIT'),
                ('5000', 'Expense', 'EXPENSE', 'DEBIT'),
            )
        )
        self.entry = JournalEntry.objects.create(
            company=self.company_01, journal=self.journal, date=date(2024, 2, 10),
            period=self.fiscal_period_01, doc_no='GEN-2024-000001', status='SUBMITTED',
            currency=currency, narration='Office rent',
        )
        self.debit = self._line(1, self.expense, debit='1000')
        self.credit = self._line(2, self.cash, credit='1000')

        self.first = self._signatory('VR-E1', 'First Signatory')
        self.last = self._signatory('VR-E2', 'Last Signatory')
        self.outsider = self._signatory('VR-E3', 'Not A Signatory')
        engine = ERPSignatoryEngine.objects.create(
            company=self.company_01, task_content_type=ContentType.objects.get_for_model(JournalEntry),
        )
        for number, employee in ((1, self.first), (2, self.last)):
            layer = ERPSignatoryLayer.objects.create(engine=engine, layer_number=number, name=f'L{number}')
            layer.signatories.set([employee])

        notify = mock.patch.object(ERPSignatoryApproval, 'notify_current_layer')
        self.notify = notify.start()
        self.addCleanup(notify.stop)
        companies = mock.patch.object(VoucherRevisionService, '_user_companies', return_value=[self.company_01])
        companies.start()
        self.addCleanup(companies.stop)
        ERPSignatoryApproval.create_approvals_for_task(self.entry, engine, {})

    # ── helpers ───────────────────────────────────────────────────────────────
    def _line(self, number, account, debit='0', credit='0', description=''):
        return JournalLine.objects.create(
            entry=self.entry, line_no=number, account=account, cost_center=self.cost_center,
            description=description, debit=D(debit), credit=D(credit),
        )

    def _signatory(self, employee_id, name):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name, employee_status='Active',
            company_reference_id='1', company_name='Tanvir Constructions Ltd',
        )

    def _request(self, employee):
        return SimpleNamespace(
            user=SimpleNamespace(employee_id=employee.employee_id, is_superuser=False, username=employee.employee_id),
            META={},
        )

    def as_(self, employee):
        return VoucherRevisionService(self._request(employee))

    def revise(self, employee, header=None, lines=None, reason='Wrong expense head'):
        with mock.patch('audit.mixins.AuditLogMixin.log_action'):
            return self.as_(employee).revise(self.entry, header=header, lines=lines, reason=reason)

    def approve_layer_one(self):
        rows = ERPSignatoryApproval.objects.filter(
            task_content_type=ContentType.objects.get_for_model(JournalEntry),
            task_object_id=str(self.entry.pk),
        ).exclude(role_type='submitter')
        rows.filter(sequence=rows.order_by('sequence').first().sequence).update(status='Approved')

    def lines(self):
        return list(JournalLine.objects.filter(entry=self.entry).order_by('line_no')
                    .values_list('line_no', 'account_id', 'debit', 'credit'))

    # ── who may revise ────────────────────────────────────────────────────────
    def test_only_the_signatory_whose_turn_it_is(self):
        self.assertTrue(self.as_(self.first).revision_rights(self.entry)[0])
        # The last layer reviews later; it does not get to rewrite the voucher at any time.
        self.assertFalse(self.as_(self.last).revision_rights(self.entry)[0])
        self.assertFalse(self.as_(self.outsider).revision_rights(self.entry)[0])
        with self.assertRaisesMessage(ValidationError, 'signatory whose approval is pending'):
            self.revise(self.outsider, header={'narration': 'Hijacked'})

        self.approve_layer_one()
        self.assertFalse(self.as_(self.first).revision_rights(self.entry)[0])
        self.assertTrue(self.as_(self.last).revision_rights(self.entry)[0])

    def test_only_while_awaiting_approval(self):
        for status in ('DRAFT', 'POSTED', 'REVERSED', 'ARCHIVED'):
            JournalEntry.objects.filter(pk=self.entry.pk).update(status=status)
            self.entry.refresh_from_db()
            with self.assertRaisesMessage(ValidationError, 'awaits approval'):
                self.revise(self.first, header={'narration': 'Too late'})

    def test_guards(self):
        with self.assertRaisesMessage(ValidationError, 'reason'):
            self.revise(self.first, header={'narration': 'x'}, reason='  ')
        with self.assertRaisesMessage(ValidationError, 'Nothing to revise'):
            self.revise(self.first)
        with self.assertRaisesMessage(ValidationError, 'Nothing was changed'):
            self.revise(self.first, header={'narration': 'Office rent'})
        with self.assertRaisesMessage(ValidationError, 'cannot be revised'):
            self.revise(self.first, header={'status': 'POSTED'})
        with self.assertRaisesMessage(ValidationError, 'not a line of this voucher'):
            self.revise(self.first, lines=[{'id': '00000000-0000-0000-0000-000000000000', 'debit': '5'}])

    # ── what a revision does ──────────────────────────────────────────────────
    def test_header_and_lines_are_revised(self):
        result = self.revise(self.first, header={'narration': 'Office rent, February', 'reference': 'INV-7'}, lines=[
            {'id': str(self.debit.pk), 'account_id': str(self.revenue.pk), 'debit': '1200'},
            {'id': str(self.credit.pk), 'credit': '1200'},
        ])
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.narration, self.entry.reference), ('Office rent, February', 'INV-7'))
        self.assertEqual(self.entry.status, 'SUBMITTED')
        self.assertEqual(self.lines(), [
            (1, self.revenue.pk, D('1200.00'), D('0.00')),
            (2, self.cash.pk, D('0.00'), D('1200.00')),
        ])
        self.assertFalse(result['chain_restarted'])
        fields = {(c.get('field'), c.get('line')) for c in result['changes']}
        self.assertTrue({('narration', None), ('account', 1), ('debit', 1), ('credit', 2)} <= fields)

    def test_an_unbalanced_revision_changes_nothing(self):
        with self.assertRaises(ValidationError):
            self.revise(self.first, header={'narration': 'Half done'}, lines=[
                {'id': str(self.debit.pk), 'debit': '1500'},
            ])
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.narration, 'Office rent')
        self.assertEqual(self.lines()[0][2], D('1000.00'))

    def test_lines_are_added_and_removed_and_renumbered(self):
        extra = self._line(3, self.expense, debit='200')
        self._line(4, self.cash, credit='200')
        self.revise(self.first, lines=[
            {'id': str(self.debit.pk), 'delete': True},
            {'id': str(extra.pk), 'debit': '1000'},
            {'account_id': str(self.revenue.pk), 'cost_center_id': self.cost_center.pk, 'debit': '200'},
        ])
        self.assertEqual(self.lines(), [
            (1, self.cash.pk, D('0.00'), D('1000.00')),
            (2, self.expense.pk, D('1000.00'), D('0.00')),
            (3, self.cash.pk, D('0.00'), D('200.00')),
            (4, self.revenue.pk, D('200.00'), D('0.00')),
        ])

    # ── approvals ─────────────────────────────────────────────────────────────
    def _current_rows(self):
        return ERPSignatoryApproval.objects.filter(
            task_content_type=ContentType.objects.get_for_model(JournalEntry),
            task_object_id=str(self.entry.pk),
        )

    def test_a_revision_after_an_approval_restarts_the_chain(self):
        self.approve_layer_one()
        result = self.revise(self.last, header={'narration': 'Corrected by the CFO'})

        self.assertTrue(result['chain_restarted'])
        rows = self._current_rows().exclude(role_type='submitter')
        self.assertEqual(set(rows.values_list('status', flat=True)), {'Pending'})
        self.assertEqual(rows.values('submission_round').distinct().count(), 1)
        self.assertGreater(rows.first().submission_round, 1)
        # Layer 1 signs again before the reviser does.
        self.assertTrue(self.as_(self.first).revision_rights(self.entry)[0])
        self.assertFalse(self.as_(self.last).revision_rights(self.entry)[0])
        self.notify.assert_called()
        self.assertTrue(ERPSignatoryApproval.all_objects.filter(
            task_object_id=str(self.entry.pk), is_current_round=False,
            comments__startswith='Revised by Last Signatory').exists())

    def test_a_revision_before_any_approval_keeps_the_round(self):
        before = set(self._current_rows().values_list('pk', flat=True))
        result = self.revise(self.first, header={'narration': 'Typo fixed'})
        self.assertFalse(result['chain_restarted'])
        self.assertEqual(set(self._current_rows().values_list('pk', flat=True)), before)
        own = self._current_rows().get(role_approvers__employee_id=self.first.employee_id)
        self.assertTrue(any(v.get('revision') for v in (own.meta_data or {}).values()))

    # ── amounts of system vouchers ────────────────────────────────────────────
    def test_amounts_of_hrm_and_inventory_vouchers_are_locked(self):
        for source in ('PAYROLL_DISB', 'GRN'):
            JournalEntry.objects.filter(pk=self.entry.pk).update(is_system_generated=True, system_source=source)
            self.entry.refresh_from_db()
            with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
                self.revise(self.first, lines=[
                    {'id': str(self.debit.pk), 'debit': '900'}, {'id': str(self.credit.pk), 'credit': '900'},
                ])
            with self.assertRaisesMessage(ValidationError, 'cannot be added to or removed'):
                self.revise(self.first, lines=[{'id': str(self.debit.pk), 'delete': True}])
            with self.assertRaisesMessage(ValidationError, 'cannot be added to or removed'):
                self.revise(self.first, lines=[{'account_id': str(self.revenue.pk), 'credit': '1'}])

        # Accounts and descriptions are still correctable; unchanged amounts pass through.
        self.revise(self.first, lines=[
            {'id': str(self.debit.pk), 'account_id': str(self.revenue.pk), 'debit': '1000',
             'description': 'Right head'},
        ])
        self.debit.refresh_from_db()
        self.assertEqual((self.debit.account_id, self.debit.description), (self.revenue.pk, 'Right head'))

    # ── the rest of the voucher API ───────────────────────────────────────────
    def test_the_plain_line_edit_no_longer_changes_a_submitted_voucher(self):
        serializer = JournalLineUpdateSerializer(
            self.debit, data={'debit': '5'}, partial=True, context={'request': self._request(self.first)})
        self.assertFalse(serializer.is_valid())
        self.assertIn('Revise', str(serializer.errors))

    def test_the_details_page_learns_who_can_revise(self):
        # The voucher page reads JournalEntrySerializer (fetch-journal-entry); the detail
        # endpoint reads JournalEntryDetailSerializer. Both carry the revision fields.
        for serializer_class in (JournalEntrySerializer, JournalEntryDetailSerializer):
            self.assertTrue({'can_revise', 'amounts_locked', 'revision_restarts_chain'}
                            <= set(serializer_class.Meta.fields), serializer_class.__name__)
        for employee, expected in ((self.first, True), (self.last, False), (self.outsider, False)):
            serializer = JournalEntrySerializer(self.entry, context={'request': self._request(employee)})
            self.assertEqual(serializer.get_can_revise(self.entry), expected, employee.employee_id)
            self.assertFalse(serializer.get_amounts_locked(self.entry))

        # Warns the reviser only once a revision would send it back to layer 1.
        serializer = JournalEntryDetailSerializer(self.entry, context={'request': self._request(self.last)})
        self.assertFalse(serializer.get_revision_restarts_chain(self.entry))
        self.approve_layer_one()
        self.assertTrue(serializer.get_revision_restarts_chain(self.entry))

    # ── deleting a draft line ─────────────────────────────────────────────────
    def test_deleting_a_draft_line_renumbers_whatever_order_the_rows_are_stored_in(self):
        from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils

        JournalEntry.objects.filter(pk=self.entry.pk).update(status='DRAFT')
        self._line(3, self.expense, debit='200')
        self._line(4, self.cash, credit='200')
        # Postgres writes an updated row to the end of the table, so line 2 is now stored
        # after 3 and 4. A bulk `line_no - 1` then moves 3 onto 2 before 2 has moved.
        self.credit.description = 'Touched'
        self.credit.save()

        utils = JournalEntryUtils.__new__(JournalEntryUtils)
        utils.user_companies, utils.request = [], self._request(self.first)
        with mock.patch('accounting.journal.util_funcs.journal_entry_utils.SystemManager._check_user_company_permission'), \
             mock.patch('audit.mixins.AuditLogMixin.log_action'):
            utils.audit_logger = mock.Mock()
            ok, _ = utils.delete_journal_line(JournalLine.objects.get(pk=self.debit.pk))
        self.assertTrue(ok)
        self.assertEqual([number for number, *_ in self.lines()], [1, 2, 3])
        self.assertEqual(JournalLine.objects.get(pk=self.credit.pk).line_no, 1)
