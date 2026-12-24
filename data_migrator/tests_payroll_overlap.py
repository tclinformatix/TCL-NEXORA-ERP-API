"""
The payroll-overlap matcher and decisions (22_PAYROLL_OVERLAP_2026_12.md).

Pure: no database is touched, so these run as SimpleTestCase.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from .accounting_migrator.voucher_migrator.payroll_overlap import matcher
from .accounting_migrator.voucher_migrator.payroll_overlap.decisions import (
    HASH_VERSION, DecisionError, DecisionSet, StaleDecision, canonical_hash,
)

D = Decimal
CASH = '1301001001001'
BANK = '1301002001001'
_ids = iter(range(1000, 100000))


def line(head, debit=0, credit=0, particular='', name=''):
    return {'detail_id': next(_ids), 'head_code': head, 'head_name': name or head,
            'debit': D(debit).quantize(D('0.001')), 'credit': D(credit).quantize(D('0.001')),
            'particular': particular}


def voucher(vid, day, lines, code='CPV', narration=''):
    return {'voucher_id': vid, 'voucher_no': f'{code}-{vid}', 'type_code': code,
            'date': day, 'narration': narration, 'lines': lines}


def nexora(ext, source, day, lines, run_month=None):
    return {'external_id': ext, 'doc_no': ext.split(':')[-1], 'source': source, 'date': day,
            'run_month': run_month, 'lines': [
                {'account_code': 'x', 'is_payable': l.get('payable', False),
                 'debit': D(l.get('debit', 0)).quantize(D('0.001')),
                 'credit': D(l.get('credit', 0)).quantize(D('0.001')),
                 'emp_code': l.get('code'), 'emp_name': l.get('name', '')} for l in lines]}


def pay(ext, day, *employees, run_month=(2026, 8)):
    lines = [{'debit': amt, 'code': code, 'name': name} for code, name, amt in employees]
    lines.append({'credit': sum(a for *_, a in employees)})
    return nexora(ext, 'PAYROLL_DISB', day, lines, run_month)


SEP10 = date(2026, 9, 10)


class TextTests(SimpleTestCase):
    def test_months(self):
        self.assertEqual(matcher.stated_months('Salary - Auguest-26', 'for June 2026'),
                         [(2026, 6), (2026, 8)])
        self.assertEqual(matcher.stated_months('Head office cash payment dt.10.09.26'), [])

    def test_names(self):
        self.assertTrue(matcher.name_matches('Md. Tarik Alam', 'Salary of Tarik Alom, Driver'))
        self.assertTrue(matcher.name_matches('Syed Rumel Anwar Prottoy', 'Salary of Prottoy of IT'))
        self.assertTrue(matcher.name_matches('Shovon Hasan', 'Salary paid Shoven Hasan, Site Engineer'))
        # A common name part alone names nobody.
        self.assertFalse(matcher.name_matches('Md. Jewel Hasan', 'Salary paid to Hasan, Driver'))
        self.assertFalse(matcher.name_matches('Kazi Abu Rayhan', 'Cook salary for July at DNCC'))


class AccrualTests(SimpleTestCase):
    def _jv(self, payable):
        return voucher(1, date(2026, 8, 31), [
            line(matcher.SALARY_EXPENSE, debit=payable + 100),
            line(matcher.PAYABLE, credit=payable), line('2405001002001', credit=100)], code='JV')

    def _accrual(self, payable):
        return nexora('PAYROLL_ACCRUAL:301', 'PAYROLL_ACCRUAL', date(2026, 8, 31),
                      [{'debit': payable}, {'credit': payable, 'payable': True, 'code': 'TCL1'}])

    def test_exact_month_total_excludes_the_jv(self):
        doc = matcher.match([self._jv(9325609)], [self._accrual(9325609)])
        [d] = doc['decisions']
        self.assertEqual((d['kind'], d['action']), ('accrual', 'EXCLUDE_VOUCHER'))
        self.assertEqual(len(d['lines']), 3)

    def test_off_by_one_taka_is_review(self):
        doc = matcher.match([self._jv(9325609)], [self._accrual(9325610)])
        self.assertEqual(doc['decisions'], [])
        self.assertEqual(doc['review'][0]['kind'], 'accrual')

    def test_june_is_never_touched(self):
        jv = self._jv(9325609)
        jv['date'] = date(2026, 6, 30)
        self.assertEqual(matcher.match([jv], [self._accrual(9325609)])['decisions'], [])


class PaymentTests(SimpleTestCase):
    def test_named_line_removed_and_single_cash_line_reduced(self):
        kg = voucher(10, SEP10, [
            line(matcher.PAYABLE, debit=107200, particular='Salary Paid to Mohammad Ruhul Ali - August 26'),
            line(matcher.PAYABLE, debit=8000, particular='Cook salary for July-26 at DNCC'),
            line(CASH, credit=115200)])
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:a', SEP10, ('TCL90123', 'Mohammad Ruhul Ali', 107200),
                                       run_month=(2026, 7))])
        [d] = doc['decisions']
        self.assertEqual(d['action'], 'EDIT_LINES')
        ops = {(l['side'], l['op'], l['amount']) for l in d['lines']}
        self.assertEqual(ops, {('debit', 'remove', '107200.000'), ('credit', 'reduce', '107200.000')})
        self.assertEqual([r['particular'][:4] for r in doc['review']], ['Cook'])

    def test_paired_cash_lines_are_removed_with_their_debit(self):
        a = line(matcher.PAYABLE, debit=30000, particular='Salary paid to Kazi Abu Rayhan')
        b = line(matcher.PAYABLE, debit=5000, particular='Salary paid to Someone Else')
        kg = voucher(11, SEP10, [a, line(CASH, credit=30000), b, line(CASH, credit=5000)])
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:b', SEP10, ('TCL90072', 'Kazi Abu Rayhan', 30000))])
        [d] = doc['decisions']
        removed = sorted(l['amount'] for l in d['lines'] if l['op'] == 'remove')
        self.assertEqual(removed, ['30000.000', '30000.000'])

    def test_amount_alone_never_matches(self):
        kg = voucher(12, SEP10, [line(matcher.PAYABLE, debit=8000, particular='Cook salary at Jalshiri'),
                                 line(CASH, credit=8000)])
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:c', SEP10, ('TCL90055', 'Abu Sayem Siddik', 8000))])
        self.assertEqual(doc['decisions'], [])

    def test_pre_july_salary_is_kept_even_on_a_matching_day(self):
        kg = voucher(13, SEP10, [line(matcher.PAYABLE, debit=50000, particular='Final salary of X for June 26'),
                                 line(CASH, credit=50000)])
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:d', SEP10, ('TCL1', 'X Person', 50000))])
        self.assertEqual(doc['decisions'], [])
        self.assertEqual(len(doc['kept']), 1)

    def test_whole_nexora_voucher_as_one_line(self):
        kg = voucher(14, SEP10, [line(matcher.PAYABLE, debit=301743, particular='Jr. Employee salary'),
                                 line(CASH, credit=301743)])
        nx = pay('PAYROLL_DISB:2233:e', SEP10, ('TCL1', 'A One', 200000), ('TCL2', 'B Two', 101743))
        [d] = matcher.match([kg], [nx])['decisions']
        self.assertEqual(d['action'], 'EXCLUDE_VOUCHER')

    def test_group_of_site_lines_equal_to_one_nexora_voucher(self):
        lines = [line(matcher.PAYABLE, debit=a, particular=f'Partial Salary Aug 26 - site {i}')
                 for i, a in enumerate((110000, 23736, 227594))]
        kg = voucher(15, SEP10, lines + [line(BANK, credit=361330)], code='BPV')
        nx = pay('PAYROLL_DISB:301:f', SEP10, ('TCL1', 'A One', 300000), ('TCL2', 'B Two', 61330))
        [d] = matcher.match([kg], [nx])['decisions']
        self.assertEqual(d['action'], 'EXCLUDE_VOUCHER')
        self.assertEqual({l.get('tier') for l in d['lines'] if l['side'] == 'debit'}, {'group'})

    def test_one_nexora_line_is_claimed_once(self):
        kg = [voucher(16, SEP10, [line(matcher.PAYABLE, debit=40000, particular='Salary to Sohel Uddin'),
                                  line(CASH, credit=40000)]),
              voucher(17, SEP10, [line(matcher.PAYABLE, debit=40000, particular='Salary to Sohel Uddin again'),
                                  line(CASH, credit=40000)])]
        doc = matcher.match(kg, [pay('PAYROLL_DISB:301:g', SEP10, ('TCL90011', 'Md. Sohel Uddin', 40000))])
        self.assertEqual(len(doc['decisions']), 1)
        self.assertEqual(len(doc['review']), 1)

    def test_window_match_needs_the_name_and_picks_the_nearest(self):
        kg = voucher(18, date(2026, 8, 25), [
            line(matcher.PAYABLE, debit=40000, particular='Salary of Prottoy of IT for Jul 26'),
            line(CASH, credit=40000)])
        nx = pay('PAYROLL_DISB:300:h', date(2026, 7, 25), ('TCL90126', 'Syed Rumel Anwar Prottoy', 40000),
                 run_month=(2026, 7))
        [d] = matcher.match([kg], [nx])['decisions']
        self.assertEqual(d['lines'][0]['tier'], 'window')

    def test_several_funding_lines_without_a_pairing_is_review(self):
        kg = voucher(19, SEP10, [line(matcher.PAYABLE, debit=30000, particular='Salary paid to Kazi Abu Rayhan'),
                                 line(CASH, credit=20000), line(BANK, credit=10000)])
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:i', SEP10, ('TCL90072', 'Kazi Abu Rayhan', 30000))])
        self.assertEqual(doc['decisions'], [])
        self.assertIn('cash/bank', doc['review'][0]['reason'])
        self.assertEqual(len(doc['nexora_unclaimed']), 1)   # the claim was released

    def test_bank_ticked_voucher_is_review(self):
        cash = line(BANK, credit=30000)
        kg = voucher(20, SEP10, [line(matcher.PAYABLE, debit=30000, particular='Salary paid to Kazi Abu Rayhan'),
                                 cash], code='BPV')
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:j', SEP10, ('TCL90072', 'Kazi Abu Rayhan', 30000))],
                            bank_ticked={cash['detail_id']})
        self.assertEqual(doc['decisions'], [])
        self.assertIn('bank statement', doc['review'][0]['reason'])

    def test_bank_cleared_duplicate_removed_when_decided(self):
        cash = line(BANK, credit=30000)
        kg = voucher(22, SEP10, [line(matcher.PAYABLE, debit=30000, particular='Salary paid to Kazi Abu Rayhan'),
                                 cash], code='BPV')
        nx = [pay('PAYROLL_DISB:300:l', SEP10, ('TCL90072', 'Kazi Abu Rayhan', 30000))]
        doc = matcher.match([kg], nx, bank_ticked={cash['detail_id']}, remove_bank_cleared=True)
        self.assertEqual(len(doc['decisions']), 1)
        self.assertEqual(doc['bank_cleared_removed'], [cash['detail_id']])
        # A tick a person made in Nexora still holds it back.
        doc = matcher.match([kg], nx, nexora_ticked={22}, remove_bank_cleared=True)
        self.assertEqual(doc['decisions'], [])

    def test_keep_override(self):
        debit = line(matcher.PAYABLE, debit=30000, particular='Salary paid to Kazi Abu Rayhan')
        kg = voucher(21, SEP10, [debit, line(CASH, credit=30000)])
        doc = matcher.match([kg], [pay('PAYROLL_DISB:300:k', SEP10, ('TCL90072', 'Kazi Abu Rayhan', 30000))],
                            overrides={str(debit['detail_id']): 'keep'})
        self.assertEqual(doc['decisions'], [])


class AdvanceTests(SimpleTestCase):
    def test_advance_by_employee_code_in_the_head(self):
        adv = line(matcher.ADVANCE_PREFIX + '026', debit=30000,
                   name='Adv. Salary- Dewan Tahsin Hakim (TCL90079) , Executive')
        kg = voucher(30, date(2026, 8, 6), [adv, line(CASH, credit=30000)])
        nx = nexora('EMP_ADV_DISB:13', 'EMP_ADV_DISB', date(2026, 8, 6),
                    [{'debit': 30000, 'code': 'TCL90079', 'name': 'Dewan Tahsin Hakim'}, {'credit': 30000}])
        [d] = matcher.match([kg], [nx])['decisions']
        self.assertEqual((d['kind'], d['action']), ('advance', 'EXCLUDE_VOUCHER'))

    def test_other_employee_same_amount_is_not_a_match(self):
        adv = line(matcher.ADVANCE_PREFIX + '009', debit=30000, name='Adv. Salary- Mahfuzur Islam (TCL90014)')
        kg = voucher(31, date(2026, 8, 6), [adv, line(CASH, credit=30000)])
        nx = nexora('EMP_ADV_DISB:14', 'EMP_ADV_DISB', date(2026, 8, 6),
                    [{'debit': 30000, 'code': 'TCL90079', 'name': 'Dewan Tahsin Hakim'}, {'credit': 30000}])
        self.assertEqual(matcher.match([kg], [nx])['decisions'], [])


def _doc(decisions, approved_by=None, version=HASH_VERSION):
    doc = {'decisions': decisions, 'hash_version': version}
    if approved_by:
        doc['approval'] = {'approved_by': approved_by, 'sha256': canonical_hash(decisions, version)}
    return doc


def _src(*pairs):
    return [{'VoucherDetailId': did, 'DebitAmount': dr, 'CreditAmount': cr} for did, dr, cr in pairs]


EDIT = {'voucher_id': 7, 'voucher_no': 'CPV-7', 'action': 'EDIT_LINES', 'lines': [
    {'detail_id': 1, 'side': 'debit', 'op': 'remove', 'source_amount': '100.000', 'amount': '100.000'},
    {'detail_id': 3, 'side': 'credit', 'op': 'reduce', 'source_amount': '150.000', 'amount': '100.000'}]}


class DecisionSetTests(SimpleTestCase):
    def test_edit_keeps_order_and_balance(self):
        out = DecisionSet(_doc([EDIT])).apply(7, _src((1, 100, 0), (2, 50, 0), (3, 0, 150)))
        self.assertEqual([l['VoucherDetailId'] for l in out], [2, 3])
        self.assertEqual(out[1]['CreditAmount'], D('50.000'))

    def test_untouched_voucher_passes_through(self):
        src = _src((1, 5, 0), (2, 0, 5))
        self.assertEqual(DecisionSet(_doc([EDIT])).apply(8, src), src)

    def test_source_that_moved_is_stale(self):
        with self.assertRaises(StaleDecision):
            DecisionSet(_doc([EDIT])).apply(7, _src((1, 101, 0), (2, 50, 0), (3, 0, 151)))

    def test_exclude_refuses_a_line_added_later(self):
        exclude = {'voucher_id': 9, 'action': 'EXCLUDE_VOUCHER', 'lines': [
            {'detail_id': 1, 'side': 'debit', 'op': 'remove', 'source_amount': '10.000', 'amount': '10.000'},
            {'detail_id': 2, 'side': 'credit', 'op': 'remove', 'source_amount': '10.000', 'amount': '10.000'}]}
        decisions = DecisionSet(_doc([exclude]))
        self.assertEqual(decisions.apply(9, _src((1, 10, 0), (2, 0, 10))), [])
        with self.assertRaises(StaleDecision):
            decisions.apply(9, _src((1, 10, 0), (2, 0, 10), (5, 1, 0)))

    def test_unbalanced_edit_is_refused(self):
        bad = dict(EDIT, lines=[EDIT['lines'][0]])
        with self.assertRaises(DecisionError):
            DecisionSet(_doc([bad])).apply(7, _src((1, 100, 0), (2, 50, 0), (3, 0, 150)))

    def test_live_run_needs_approval_of_exactly_this_content(self):
        DecisionSet(_doc([EDIT])).require_usable(live=False)
        with self.assertRaises(DecisionError):
            DecisionSet(_doc([EDIT])).require_usable(live=True)
        DecisionSet(_doc([EDIT], approved_by='Farhan')).require_usable(live=True)
        tampered = _doc([EDIT], approved_by='Farhan')
        tampered['decisions'] = [dict(EDIT, voucher_no='CPV-8')]
        with self.assertRaises(DecisionError):
            DecisionSet(tampered).require_usable(live=True)


class EffectiveDebitTests(SimpleTestCase):
    """ledger_checks nets a line exactly as wave 6 does, and only then."""

    def debit(self, *pairs):
        from .base.ledger_checks import _effective_debit
        return _effective_debit([{'DebitAmount': d, 'CreditAmount': c} for d, c in pairs])

    def test_line_with_both_sides_is_netted(self):
        self.assertEqual(self.debit((1, 5000), (4999, 0)), D('4999'))    # CPV-2602-0010
        self.assertEqual(self.debit((1660, 1660), (1600, 0)), D('1600'))  # CPV-2512-0279

    def test_lone_negative_credit_is_left_alone(self):
        self.assertEqual(self.debit((0, -1), (5, 0)), D('5'))              # MRV-1515


class HoldWithinRequestTests(SimpleTestCase):
    """A request KGeCom cut below what was already ordered still saves (2026-12-23)."""

    def hold(self, item_type, requested, ordered, received):
        from types import SimpleNamespace
        from .project_migrator.requisition_migrator.requisition_upsert_migrator import (
            RequisitionUpsertMigrator,
        )
        migrator = RequisitionUpsertMigrator.__new__(RequisitionUpsertMigrator)
        migrator.module, migrator._issues = 'requisition', []
        line = SimpleNamespace(requisition_item_type=item_type, requisition_quantity=D(requested),
                               ordered_quantity=D(ordered), received_quantity=D(received))
        held = migrator._hold_within_request(96883, line)
        return line, held, migrator._issues

    def test_budgeted_line_holds_ordered_and_received(self):
        line, held, issues = self.hold('BUDGETED_BOQ_ITEMS', '2.000', '2.070', '2.070')
        self.assertEqual((line.ordered_quantity, line.received_quantity), (D('2.000'), D('2.000')))
        self.assertEqual(held, ['ordered_quantity', 'received_quantity'])
        self.assertEqual(len(issues), 2)

    def test_general_line_holds_received_at_the_request(self):
        line, held, _ = self.hold('GENERAL_ITEMS', '5.000', '0.000', '7.000')
        self.assertEqual((line.ordered_quantity, line.received_quantity), (D('0.000'), D('5.000')))
        self.assertEqual(held, ['received_quantity'])

    def test_line_within_its_request_is_untouched(self):
        line, held, issues = self.hold('BUDGETED_BOQ_ITEMS', '10.000', '4.000', '3.000')
        self.assertEqual((line.ordered_quantity, line.received_quantity), (D('4.000'), D('3.000')))
        self.assertEqual((held, issues), ([], []))


class HashVersionTests(SimpleTestCase):
    """Renumbering Nexora vouchers must not invalidate an approval (2026-12-24)."""

    MATCHED = dict(EDIT, nexora=[{'external_id': 'PAYROLL_DISB:300:aa', 'doc_no': 'CPV-2609-0228'}],
                   lines=[dict(EDIT['lines'][0], matched=[{'external_id': 'PAYROLL_DISB:300:aa',
                                                           'doc_no': 'CPV-2609-0228', 'amount': '100.000'}]),
                          EDIT['lines'][1]])

    def renumbered(self):
        import copy
        d = copy.deepcopy(self.MATCHED)
        d['nexora'][0]['doc_no'] = 'CPV-2609-0310'
        d['lines'][0]['matched'][0]['doc_no'] = 'CPV-2609-0310'
        return d

    def test_renumbering_keeps_the_hash(self):
        self.assertEqual(canonical_hash([self.MATCHED]), canonical_hash([self.renumbered()]))
        self.assertTrue(DecisionSet(dict(_doc([self.MATCHED], approved_by='Farhan'),
                                         decisions=[self.renumbered()])).approved)

    def test_another_nexora_voucher_still_changes_it(self):
        other = self.renumbered()
        other['lines'][0]['matched'][0]['external_id'] = 'PAYROLL_DISB:300:bb'
        self.assertNotEqual(canonical_hash([self.MATCHED]), canonical_hash([other]))

    def test_version_1_files_stay_approved(self):
        old = _doc([self.MATCHED], approved_by='Farhan', version=1)
        del old['hash_version']
        self.assertTrue(DecisionSet(old).approved)
        old['decisions'] = [self.renumbered()]
        self.assertFalse(DecisionSet(old).approved)
