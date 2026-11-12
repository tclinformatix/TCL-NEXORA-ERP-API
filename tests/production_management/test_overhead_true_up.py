"""
Phase 6b: period overhead true-up (M-10), worked by hand.

One batching log on the plant (2 h labour, 1 h machine @ 100 / 50 / 30) absorbs labour 200, machine 50,
overhead 30 (overhead rides machine hours) on the plant cost center. Spend booked to the plant in the
period: salaries 260 (labour), machine hire 40 (machine), power 30 (overhead). So:

    labour   260 − 200 = +60  under-absorbed:  Dr overhead variance 60 / Cr absorbed labour 60
    machine   40 −  50 = −10  over-absorbed:   Dr absorbed machine 10  / Cr overhead variance 10
    overhead  30 −  30 =   0  nothing to post
"""
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.models import Account, FiscalPeriod, JournalEntry, JournalLine
from production.costing.models import AbsorptionKind, OverheadTrueUpRun, TrueUpStatus
from production.costing.utils import overhead_true_up_service as service
from production.production_setup.serializers import ProductionAccountingConfigSerializer

from tests.production_management.base import ExecutionTestBase
from tests.production_management.test_execution import ExecutionHelpers
from tests.sales_management.base import TODAY, D, APIMixin, voucher_lines

SUBMIT = 'production.costing.utils.overhead_true_up_service.submit_for_signatory'
APPROVER = 'production.costing.utils.overhead_true_up_service.final_approver'
REJECTION = 'production.costing.utils.overhead_true_up_service.rejection_of'


def book(w, account, amount, cost_center=None, status='POSTED', source=None, on=TODAY):
    """A two-line voucher: Dr ``account`` (credit when ``amount`` < 0) / Cr bank, on the plant by default."""
    number = JournalEntry.objects.filter(company=w.company).count() + 1
    entry = JournalEntry.objects.create(
        company=w.company, journal=w.production_journal, date=on, period=w.period, currency=w.currency,
        doc_no=f'TU-{number:05d}', status=status, narration='spend', system_source=source,
        is_system_generated=bool(source))
    value = abs(D(str(amount)))
    debit_side = D(str(amount)) > 0
    JournalLine.objects.create(entry=entry, line_no=1, account=account,
                               cost_center=cost_center or w.plant_cost_center,
                               debit=value if debit_side else D('0'), credit=D('0') if debit_side else value)
    JournalLine.objects.create(entry=entry, line_no=2, account=w.bank, cost_center=w.cost_center,
                               debit=D('0') if debit_side else value, credit=value if debit_side else D('0'))
    return entry


class TrueUpBase(ExecutionHelpers, ExecutionTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        w = cls.w

        def expense(code, name):
            return Account.objects.create(
                company=w.company, code=f'SL01{code}', name=name, account_type='EXPENSE', normal_balance='DEBIT',
                created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')

        w.salary = expense('6100', 'Plant Salaries')
        w.machine_hire = expense('6200', 'Machine Hire')
        w.power = expense('6300', 'Power')
        w.production_config.labour_spend_accounts.set([w.salary])
        w.production_config.machine_spend_accounts.set([w.machine_hire])
        w.production_config.overhead_spend_accounts.set([w.power])

    def absorb(self):
        order = self.released_order()
        return self.log(order, 10, labour_hours='2', machine_hours='1')

    def spend(self):
        w = self.w
        book(w, w.salary, 200)
        book(w, w.salary, 60, status='SUBMITTED')          # payroll accrual still in the voucher queue
        book(w, w.machine_hire, 40)
        book(w, w.power, 30)

    def lines(self, result):
        return {r['kind']: (r['actual_amount'], r['absorbed_amount'], r['variance']) for r in result['lines']}

    def new_run(self):
        return service.create_run(self.w.company, self.w.period, self.w.employee)

    def submitted(self):
        with patch(SUBMIT):
            return service.submit(self.new_run(), self.w.employee)

    def posted(self):
        run = self.submitted()
        with patch(APPROVER, return_value=self.w.approver):
            service.TrueUpApprovalHandler.post_approval_logic(run.pk)
        return OverheadTrueUpRun.objects.get(pk=run.pk)


class ComputeTests(TrueUpBase):

    def test_per_kind_actual_against_absorbed(self):
        w = self.w
        log = self.absorb()
        self.assertEqual((log.labour_amount, log.machine_amount, log.overhead_amount), (D('200'), D('50'), D('30')))
        self.spend()
        book(w, w.salary, 999, cost_center=w.cost_center)                       # head office: not plant spend
        book(w, w.power, 500, source='PRODUCTION_VARIANCE')                    # production's own voucher
        book(w, w.power, 70, status='DRAFT')                                   # never counted
        book(w, w.power, 11, on=TODAY.replace(year=TODAY.year - 1))            # outside the window
        result = service.compute(w.company, w.period.start_date, w.period.end_date)
        self.assertEqual(self.lines(result), {
            AbsorptionKind.LABOUR: (D('260'), D('200'), D('60')),
            AbsorptionKind.MACHINE: (D('40'), D('50'), D('-10')),
            AbsorptionKind.OVERHEAD: (D('30'), D('30'), D('0')),
        })
        labour = next(r for r in result['lines'] if r['kind'] == AbsorptionKind.LABOUR)
        # 60 salary accrual + 200 absorbed labour (the log's voucher) are both still awaiting posting.
        self.assertEqual(labour['pending_amount'], D('260'))
        self.assertEqual(labour['spend_detail'], [
            {'account': str(w.salary.pk), 'code': w.salary.code, 'name': 'Plant Salaries', 'amount': D('260')}])
        self.assertEqual(result['totals']['variance'], D('50'))
        self.assertEqual(result['not_configured'], [])

    def test_unconfigured_kind_is_reported_not_trued_up(self):
        w = self.w
        w.production_config.overhead_spend_accounts.clear()
        self.absorb()
        self.spend()
        result = service.compute(w.company, w.period.start_date, w.period.end_date)
        self.assertNotIn(AbsorptionKind.OVERHEAD, self.lines(result))
        self.assertEqual(result['not_configured'], [AbsorptionKind.OVERHEAD])

    def test_cancelled_log_drops_out(self):
        from production.execution.utils import log_service
        w = self.w
        log = self.absorb()
        log_service.cancel_log(log, w.employee, 'Wrong order')
        book(w, w.salary, 100)
        result = service.compute(w.company, w.period.start_date, w.period.end_date)
        self.assertEqual(self.lines(result), {AbsorptionKind.LABOUR: (D('100'), D('0'), D('100'))})

    def test_no_plant(self):
        from tests.sales_management.base import build_inventory, build_world, configure_production
        other = build_inventory(build_world('SL09', 'OTH', 'Other Co'))
        configure_production(other)
        with self.assertRaisesMessage(ValidationError, 'No work center has a cost center'):
            service.compute(other.company, TODAY, TODAY)
        with self.assertRaisesMessage(ValidationError, 'not configured'):
            service.compute(build_world('SL08', 'NOC', 'No Config Co').company, TODAY, TODAY)


class RunTests(TrueUpBase):

    def test_post_nets_the_plant_to_nil(self):
        w = self.w
        self.absorb()
        self.spend()
        run = self.posted()
        self.assertEqual((run.status, run.approved_by, run.total_variance), (TrueUpStatus.POSTED, w.approver, D('50')))
        self.assertTrue(run.run_no.startswith('SLS-OTU-'))
        entry = run.journal_entry
        self.assertEqual((entry.system_source, entry.date), ('OVERHEAD_TRUE_UP', w.period.end_date))
        self.assertBalanced(entry)
        lines = voucher_lines(entry)
        self.assertEqual(lines[w.oh_variance.code], (D('60'), D('10')))
        self.assertEqual(lines[w.absorbed_labour.code], (D('0'), D('60')))
        self.assertEqual(lines[w.absorbed_machine.code], (D('10'), D('0')))
        self.assertNotIn(w.absorbed_overhead.code, lines)
        self.assertEqual(set(entry.lines.values_list('cost_center', flat=True)), {w.plant_cost_center.pk})
        for spend, absorbed in ((w.salary, w.absorbed_labour), (w.machine_hire, w.absorbed_machine)):
            net = sum((l.debit - l.credit for l in JournalLine.objects.filter(
                entry__status__in=service.COUNTED_STATUSES, cost_center=w.plant_cost_center,
                account__in=[spend, absorbed])), D('0'))
            self.assertEqual(net, D('0'), spend.name)
        # The true-up never counts itself: a rerun would show the same gap, not zero.
        again = service.compute(w.company, w.period.start_date, w.period.end_date)
        self.assertEqual(again['totals']['variance'], D('50'))
        self.assertIsNone(service.drift(run))

    def test_one_live_run_per_period_and_open_periods_only(self):
        w = self.w
        self.absorb()
        run = self.new_run()
        self.assertEqual((run.status, run.total_absorbed, run.date_from), (TrueUpStatus.DRAFT, D('280'),
                                                                          w.period.start_date))
        with self.assertRaisesMessage(ValidationError, 'already has a true-up'):
            self.new_run()
        service.cancel_run(run, w.employee, 'Started too early')
        self.assertEqual(self.new_run().status, TrueUpStatus.DRAFT)
        from accounting.models import FiscalYear
        last_year = FiscalYear.objects.create(
            company=w.company, start_date=w.fiscal_year.start_date.replace(year=TODAY.year - 1),
            end_date=w.fiscal_year.end_date.replace(year=TODAY.year - 1), is_active=False, is_closed=True)
        closed = FiscalPeriod.objects.create(fiscal_year=last_year, name='Closed', start_date=last_year.start_date,
                                             end_date=last_year.end_date, status='CLOSED')
        with self.assertRaisesMessage(ValidationError, 'is closed'):
            service.create_run(w.company, closed, w.employee)
        with self.assertRaisesMessage(ValidationError, 'not found for this company'):
            service.create_run(w.company, None, w.employee)

    def test_recompute_drift_and_nothing_to_post(self):
        w = self.w
        self.absorb()
        book(w, w.salary, 200)
        book(w, w.machine_hire, 50)
        book(w, w.power, 30)
        run = self.new_run()
        self.assertEqual(run.total_variance, D('0'))
        with patch(SUBMIT), self.assertRaisesMessage(ValidationError, 'nothing to true-up'):
            service.submit(run, w.employee)
        book(w, w.power, 5)
        self.assertEqual(service.drift(run), D('5'))
        run = service.recompute(run, w.employee)
        self.assertEqual((run.total_variance, service.drift(run)), (D('5'), D('0')))

    def test_reject_resubmit_and_cancel(self):
        w = self.w
        self.absorb()
        self.spend()
        run = self.submitted()
        self.assertEqual(run.status, TrueUpStatus.PENDING_APPROVAL)
        with self.assertRaisesMessage(ValidationError, 'only a draft is recomputed'):
            service.recompute(run, w.employee)
        with self.assertRaisesMessage(ValidationError, 'reject it in the approval chain'):
            service.cancel_run(run, w.employee, 'x')
        with patch(REJECTION, return_value=(w.approver, 'Wait for the power bill')):
            service.TrueUpApprovalHandler.post_rejection_logic(run.pk)
        run.refresh_from_db()
        self.assertEqual((run.status, run.rejection_reason), (TrueUpStatus.REJECTED, 'Wait for the power bill'))
        self.assertEqual(service.TrueUpApprovalHandler.get_main_status(run.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            service.TrueUpApprovalHandler.post_rejection_logic(run.pk)
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            service.post_run(run, w.approver)
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            service.cancel_run(run, w.employee, ' ')
        run = service.cancel_run(run, w.employee, 'Redo')
        with self.assertRaisesMessage(ValidationError, 'already cancelled'):
            service.cancel_run(run, w.employee, 'again')

    def test_cancel_posted_reverses_its_voucher(self):
        w = self.w
        self.absorb()
        self.spend()
        run = self.posted()
        entry = run.journal_entry
        entry.status = 'POSTED'
        entry.save(update_fields=['status'])
        run = service.cancel_run(run, w.employee, 'Payroll re-run')
        self.assertEqual(run.status, TrueUpStatus.CANCELLED)
        mirror = JournalEntry.objects.get(reversal_of=entry)
        self.assertEqual(voucher_lines(mirror)[w.absorbed_labour.code], (D('60'), D('0')))
        self.assertEqual(self.new_run().status, TrueUpStatus.DRAFT)


class ConfigTests(TrueUpBase):

    def validate(self, **data):
        w = self.w
        serializer = ProductionAccountingConfigSerializer(
            instance=w.production_config, data=data, partial=True, context={'company': w.company})
        return serializer.is_valid(), serializer.errors

    def test_spend_lists_are_checked(self):
        w = self.w
        ok, _ = self.validate(labour_spend_accounts=[w.salary.pk], overhead_spend_accounts=[w.power.pk])
        self.assertTrue(ok)
        ok, errors = self.validate(overhead_spend_accounts=[w.absorbed_overhead.pk])
        self.assertIn('production posting account', str(errors['overhead_spend_accounts']))
        ok, errors = self.validate(machine_spend_accounts=[w.salary.pk])
        self.assertIn('already labour spend', str(errors['machine_spend_accounts']))
        ok, errors = self.validate(labour_spend_accounts=[w.bank.pk])
        self.assertIn('expected an expense account', str(errors['labour_spend_accounts']))
        ok, errors = self.validate(scrap_loss_account=w.bank.pk)
        self.assertIn('scrap_loss_account', errors)
        data = ProductionAccountingConfigSerializer(w.production_config).data
        self.assertEqual(data['labour_spend_accounts_names'], [f'{w.salary.code} — Plant Salaries'])
        self.assertEqual(ProductionAccountingConfigSerializer.account_rules()['overhead_spend_accounts'],
                         ['EXPENSE', 'EXPENDITURE'])

    def test_other_company_account(self):
        from tests.sales_management.base import build_world
        other = build_world('SL07', 'OTC', 'Other Accounts Co')
        ok, errors = self.validate(labour_spend_accounts=[other.cogs.pk])
        self.assertIn('same company', str(errors['labour_spend_accounts']))


NOWHERE = '00000000-0000-0000-0000-000000000000'
GATES = [
    ('get', 'fetch/', 'view'), ('get', 'lookups/', 'view'), ('get', 'preview/', 'view'),
    ('post', 'create/', 'create'), ('get', '{id}/detail/', 'view'), ('post', '{id}/recompute/', 'update'),
    ('post', '{id}/submit-approval/', 'submit'), ('post', '{id}/cancel/', 'cancel'),
    ('get', '{id}/get-history/', 'audit-view'), ('get', 'get-model-history/', 'audit-view-model'),
]
BASE = '/api/production/production-overhead/'


class TrueUpAPITests(APIMixin, TrueUpBase):

    def test_gates(self):
        self.check_permission.return_value = False
        for method, url, action in GATES:
            with self.subTest(url=url):
                self.check_permission.reset_mock()
                response = getattr(self.client, method)(BASE + url.format(id=NOWHERE), {}, format='json')
                self.assertEqual(response.status_code, 403)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in self.check_permission.call_args_list}
                self.assertEqual(checked, {('production-overhead', action)})

    def test_flow(self):
        w = self.w
        self.absorb()
        self.spend()
        company = str(w.company.pk)
        periods = self.client.get(BASE + 'lookups/', {'company': company}).json()['data']['periods']
        self.assertEqual([(p['name'], p['run_no']) for p in periods], [('Current', None)])
        preview = self.client.get(BASE + 'preview/', {'company': company, 'period': w.period.pk}).json()['data']
        self.assertEqual([(l['kind'], D(str(l['variance']))) for l in preview['lines']],
                         [('LABOUR', D('60')), ('MACHINE', D('-10')), ('OVERHEAD', D('0'))])
        self.assertEqual(self.client.get(BASE + 'preview/', {'company': company}).status_code, 400)
        response = self.client.post(BASE + 'create/', {'company': company, 'period': w.period.pk}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        run = response.json()['data']
        self.assertEqual((len(run['lines']), D(str(run['drift']))), (3, D('0')))
        self.assertEqual(self.client.post(BASE + 'create/', {'company': company, 'period': w.period.pk},
                                          format='json').status_code, 400)
        url = BASE + run['id'] + '/'
        self.assertEqual(self.client.get(url + 'detail/').status_code, 200)
        self.assertEqual(self.client.post(url + 'recompute/').status_code, 200)
        with patch(SUBMIT):
            self.assertEqual(self.client.post(url + 'submit-approval/').status_code, 200)
        listed = self.client.get(BASE + 'fetch/', {'status': 'PENDING_APPROVAL', 'search': 'OTU'}).json()
        self.assertEqual(len(listed['results']), 1)
        self.assertEqual(self.client.get(BASE + 'fetch/', {'status': 'NOPE'}).status_code, 400)
        self.assertEqual(self.client.post(url + 'cancel/', {'reason': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.client.get(url + 'get-history/').status_code, 200)
        self.assertEqual(self.client.get(BASE + NOWHERE + '/detail/').status_code, 404)

    def test_unknown_records_answer_with_an_error(self):
        for method, url in (('post', '{id}/recompute/'), ('post', '{id}/submit-approval/'), ('post', '{id}/cancel/'),
                            ('get', '{id}/get-history/'), ('post', 'create/'), ('get', 'lookups/'),
                            ('get', 'preview/')):
            with self.subTest(url=url):
                response = getattr(self.client, method)(BASE + url.format(id=NOWHERE), {'company': NOWHERE})
                self.assertEqual(response.status_code, 400, url)
                self.assertIn('error', response.json())
