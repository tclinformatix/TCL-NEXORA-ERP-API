"""
The Approval Center's ERP half.

What this pins, in the order it matters:

1. **The parity property.** `PendingApprovalQuery` must agree with
   `ERPSignatoryApproval.can_be_actioned_by` in BOTH directions -- it may not
   offer a row the engine would refuse, and it may not hide one the engine would
   allow. Everything else here is a specific case of that; the parity test is
   the one that would catch a rewrite going wrong.

2. **The "previous layer" subtlety.** `is_previous_approved` looks only at the
   immediately preceding sequence and demands it be entirely `'Approved'`. The
   tempting shortcut -- "my sequence is the lowest pending one" -- agrees with
   it right up until an `Overridden` row appears, and then silently offers
   approvals to people who are not next in line.

3. **The approver-match disclosure.** The code this replaces filtered
   `role_approvers__in=[request.user]`, an `ERPUser` whose `pk` lives in a
   different id space from `EmployeeModelSnapshot.pk`. Wherever an employee id
   is numeric, that matched somebody else's approvals.
"""
import datetime as dt

from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone

from analytics.approvals.query import PendingApprovalQuery
from hrm_bridge.models import HRMTaskSnapshot, HRMTaskType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.signatory_layer.models import (
    NOTIFICATION_APPROVAL_LINK_DICT,
    ERPSignatoryApproval,
    ERPSignatoryEngine,
    ERPSignatoryLayer,
)


class ApprovalQueryTestBase(TestCase):
    """
    Approvals hung off `CompanyModelSnapShot` rows used as stand-in tasks.

    The predicate under test never loads the task -- it reasons only about
    sibling approval rows -- so the concrete model is irrelevant, and using one
    that already exists keeps the fixtures about approvals rather than about
    building a valid requisition.
    """

    def setUp(self):
        self.company = CompanyModelSnapShot.objects.create(
            reference_id='1', company_name='Alpha Ltd',
        )
        self.other_company = CompanyModelSnapShot.objects.create(
            reference_id='2', company_name='Beta Ltd',
        )
        self.task = CompanyModelSnapShot.objects.create(
            reference_id='3', company_name='Task Carrier',
        )
        self.content_type = ContentType.objects.get_for_model(CompanyModelSnapShot)

        self.engine = ERPSignatoryEngine.objects.create(
            company=self.company, task_content_type=self.content_type,
        )

        self.alice = self._employee('EMP001', 'Alice')
        self.bob = self._employee('EMP002', 'Bob')
        # An employee whose business id is numeric -- the shape that turns the
        # old `role_approvers__in=[user]` filter from "empty" into "someone
        # else's approvals".
        self.numeric = self._employee('123', 'Numeric Ned')

        self._layer_seq = 0

    def _employee(self, employee_id, name):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name,
            employee_status='Active', company_reference_id='1',
        )

    def _layer(self, number, can_override=False, signatories=()):
        layer = ERPSignatoryLayer.objects.create(
            engine=self.engine, layer_number=number, name=f'Layer {number}',
            can_override=can_override,
        )
        if signatories:
            layer.signatories.set(signatories)
        return layer

    def _approval(self, sequence, approver, status='Pending', task=None, layer=None,
                  created_at=None):
        approval = ERPSignatoryApproval.objects.create(
            task_content_type=self.content_type,
            task_object_id=str((task or self.task).pk),
            layer=layer if layer is not None else self._layer_for(sequence),
            role_type='signatory',
            sequence=sequence,
            status=status,
            approver_employee_id=approver.employee_id,
        )
        approval.role_approvers.add(approver)
        if created_at is not None:
            ERPSignatoryApproval.objects.filter(pk=approval.pk).update(created_at=created_at)
            approval.refresh_from_db()
        return approval

    def _layer_for(self, sequence):
        """
        The layer for a given approval sequence, creating intermediate layers.

        `ERPSignatoryLayer.save` calls `full_clean`, and the model requires
        layer numbers to be contiguous from 1 -- so a fixture that wants an
        approval at sequence 5 has to fill 3 and 4 first. Worth honouring rather
        than working around: it is a real invariant of the engine, and a test
        fixture that violates it would be testing a state production cannot
        reach.
        """
        existing = ERPSignatoryLayer.objects.filter(engine=self.engine)
        highest = max(existing.values_list('layer_number', flat=True), default=0)
        for number in range(highest + 1, sequence + 1):
            ERPSignatoryLayer.objects.create(
                engine=self.engine, layer_number=number, name=f'Layer {number}',
            )
        return ERPSignatoryLayer.objects.get(engine=self.engine, layer_number=sequence)

    def actionable_for(self, employee, company_ids=None):
        return PendingApprovalQuery(
            employee=employee,
            company_ids=company_ids if company_ids is not None else (str(self.company.id),),
        ).actionable()


class ActionableRowsTest(ApprovalQueryTestBase):

    def test_the_first_layer_is_actionable(self):
        approval = self._approval(1, self.alice)

        self.assertEqual([row.pk for row in self.actionable_for(self.alice)], [approval.pk])

    def test_a_later_layer_waits_for_the_one_below(self):
        self._approval(1, self.bob)
        self._approval(2, self.alice)

        self.assertEqual(self.actionable_for(self.alice), [])

    def test_a_later_layer_opens_once_the_one_below_is_approved(self):
        self._approval(1, self.bob, status='Approved')
        mine = self._approval(2, self.alice)

        self.assertEqual([row.pk for row in self.actionable_for(self.alice)], [mine.pk])

    def test_an_overridden_layer_below_does_not_open_the_one_above(self):
        """
        The case that rules out "my sequence is the lowest pending sequence".

        With layer 1 Overridden and layer 2 Pending, layer 2 IS the lowest
        pending sequence -- so that shortcut would offer it. `is_previous_approved`
        refuses, because an overridden row is not an approved one, and this
        query must refuse for the same reason.
        """
        self._approval(1, self.bob, status='Overridden')
        mine = self._approval(2, self.alice)

        self.assertEqual(self.actionable_for(self.alice), [])
        # And the engine agrees -- which is the point.
        self.assertFalse(mine.can_be_actioned_by(self.alice)[0])

    def test_a_rejection_in_my_own_layer_closes_it(self):
        self._approval(1, self.bob, status='Rejected')
        self._approval(1, self.alice)

        self.assertEqual(self.actionable_for(self.alice), [])

    def test_a_resolved_layer_above_makes_a_pending_row_below_stale(self):
        self._approval(1, self.alice)
        self._approval(2, self.bob, status='Approved')

        self.assertEqual(self.actionable_for(self.alice), [])

    def test_only_my_own_rows_are_returned(self):
        self._approval(1, self.bob)

        self.assertEqual(self.actionable_for(self.alice), [])

    def test_an_approver_id_that_looks_like_a_user_id_is_not_confused(self):
        """
        The disclosure. `ERPUser.pk` is an integer HRM user id;
        `EmployeeModelSnapshot.pk` is a business id string. Matching on the
        wrong one returns this employee's approvals to whoever happens to carry
        that number as a user id.
        """
        theirs = self._approval(1, self.numeric)

        self.assertEqual(self.actionable_for(self.alice), [])
        self.assertEqual([row.pk for row in self.actionable_for(self.numeric)], [theirs.pk])

    def test_a_superseded_round_is_not_offered(self):
        approval = self._approval(1, self.alice)
        ERPSignatoryApproval.objects.filter(pk=approval.pk).update(
            is_current_round=False, submission_round=1,
        )

        self.assertEqual(self.actionable_for(self.alice), [])

    def test_an_employee_with_no_snapshot_gets_an_empty_queue(self):
        self._approval(1, self.alice)

        self.assertEqual(PendingApprovalQuery(employee=None).actionable(), [])


class CompanyScopeTest(ApprovalQueryTestBase):

    def test_rows_from_another_companys_engine_are_excluded(self):
        other_engine = ERPSignatoryEngine.objects.create(
            company=self.other_company, task_content_type=self.content_type,
        )
        other_layer = ERPSignatoryLayer.objects.create(
            engine=other_engine, layer_number=1, name='Other L1',
        )
        self._approval(1, self.alice, layer=other_layer)

        self.assertEqual(self.actionable_for(self.alice), [])

    def test_layerless_rows_survive_scoping(self):
        """
        Submitter, line-manager and department-head rows carry no layer, so they
        have no engine to read a company from. They are already restricted to
        the caller by the approver match, so dropping them would delete most of
        a manager's queue to no benefit.
        """
        mine = self._approval(1, self.alice, layer=None)

        self.assertEqual([row.pk for row in self.actionable_for(self.alice)], [mine.pk])


class ParityWithTheEngineTest(ApprovalQueryTestBase):
    """
    The property that matters: this query and the engine agree, both ways.

    Written as a sweep over a set of deliberately awkward arrangements rather
    than as one example, because the failure mode being guarded against is a
    predicate that is right for the common shape and wrong for an unusual one.
    """

    def _all_pending(self):
        return list(ERPSignatoryApproval.objects.filter(status='Pending'))

    def assert_parity(self, employee):
        engine_says = {
            row.pk for row in self._all_pending()
            if row.can_be_actioned_by(employee)[0]
        }
        query_says = {row.pk for row in self.actionable_for(employee)}

        self.assertEqual(
            query_says - engine_says, set(),
            'The query offered approvals the engine would refuse.',
        )
        self.assertEqual(
            engine_says - query_says, set(),
            'The query hid approvals the engine would allow.',
        )

    def test_parity_across_awkward_arrangements(self):
        tasks = []
        for index in range(6):
            tasks.append(CompanyModelSnapShot.objects.create(
                reference_id=f'T{index}', company_name=f'Task {index}',
            ))

        # 0: single layer, mine, pending
        self._approval(1, self.alice, task=tasks[0])

        # 1: mine sits above a pending layer
        self._approval(1, self.bob, task=tasks[1])
        self._approval(2, self.alice, task=tasks[1])

        # 2: mine sits above an approved layer
        self._approval(1, self.bob, status='Approved', task=tasks[2])
        self._approval(2, self.alice, task=tasks[2])

        # 3: mine sits above an OVERRIDDEN layer
        self._approval(1, self.bob, status='Overridden', task=tasks[3])
        self._approval(2, self.alice, task=tasks[3])

        # 4: two approvers share my layer and the other one rejected
        self._approval(1, self.bob, status='Rejected', task=tasks[4])
        self._approval(1, self.alice, task=tasks[4])

        # 5: a gap in sequence numbers, approved below
        self._approval(1, self.bob, status='Approved', task=tasks[5])
        self._approval(5, self.alice, task=tasks[5])

        self.assert_parity(self.alice)
        self.assert_parity(self.bob)

    def test_parity_when_a_layer_is_only_partly_approved(self):
        task = CompanyModelSnapShot.objects.create(
            reference_id='TP', company_name='Partial',
        )
        # Layer 1 has two approvers; only one has approved.
        self._approval(1, self.bob, status='Approved', task=task)
        self._approval(1, self.numeric, status='Pending', task=task)
        self._approval(2, self.alice, task=task)

        self.assert_parity(self.alice)
        self.assert_parity(self.bob)
        self.assert_parity(self.numeric)
        # Alice must still be waiting: her previous layer is not fully approved.
        self.assertEqual(self.actionable_for(self.alice), [])


class SummaryShapeTest(ApprovalQueryTestBase):

    def test_counts_and_aging_are_grouped_by_module(self):
        now = timezone.now()
        self._approval(1, self.alice, task=self.task,
                       created_at=now - dt.timedelta(days=1))
        second = CompanyModelSnapShot.objects.create(reference_id='S2', company_name='S2')
        self._approval(1, self.alice, task=second,
                       created_at=now - dt.timedelta(days=20))

        query = PendingApprovalQuery(
            employee=self.alice, company_ids=(str(self.company.id),), now=now,
        )
        summary = query.counts_by_content_type()

        self.assertEqual(len(summary), 1)
        entry = summary[0]
        self.assertEqual(entry['count'], 2)
        self.assertEqual(entry['oldest_days'], 20)
        self.assertEqual(entry['aging']['0_3'], 1)
        self.assertEqual(entry['aging']['15_plus'], 1)

    def test_aging_buckets_partition_the_rows(self):
        now = timezone.now()
        for index, days in enumerate((0, 3, 4, 7, 8, 14, 15, 400)):
            task = CompanyModelSnapShot.objects.create(
                reference_id=f'A{index}', company_name=f'A{index}',
            )
            self._approval(1, self.alice, task=task,
                           created_at=now - dt.timedelta(days=days))

        query = PendingApprovalQuery(
            employee=self.alice, company_ids=(str(self.company.id),), now=now,
        )
        summary = query.counts_by_content_type()[0]

        self.assertEqual(sum(summary['aging'].values()), summary['count'])
        self.assertEqual(summary['aging'], {'0_3': 2, '4_7': 2, '8_14': 2, '15_plus': 2})


class QueryBudgetTest(ApprovalQueryTestBase):
    """The old read looped one query per content type; this one must not."""

    def test_cost_does_not_grow_with_the_number_of_tasks(self):
        def build(count, prefix):
            for index in range(count):
                task = CompanyModelSnapShot.objects.create(
                    reference_id=f'{prefix}{index}', company_name=f'{prefix}{index}',
                )
                self._approval(1, self.alice, task=task)

        def count_queries():
            from django.test.utils import CaptureQueriesContext
            from django.db import connection

            with CaptureQueriesContext(connection) as captured:
                self.actionable_for(self.alice)
            return len(captured)

        build(3, 'SMALL')
        small = count_queries()

        build(40, 'LARGE')
        large = count_queries()

        self.assertEqual(
            small, large,
            f'Query count grew from {small} to {large} when the queue grew by 40 tasks',
        )


class SiblingBatchingTest(ApprovalQueryTestBase):
    """
    Sibling rows are read in bounded batches.

    They used to be read by one query OR-ing a (content type, object id) pair per
    task. For an approver on every requisition that was 1.2 MB of SQL, and
    planning it ran production Postgres out of memory.
    """

    def _queue(self, count, prefix):
        for index in range(count):
            task = CompanyModelSnapShot.objects.create(
                reference_id=f'{prefix}{index}', company_name=f'{prefix}{index}',
            )
            if index % 2:
                self._approval(1, self.bob, status='Approved', task=task)
            else:
                self._approval(1, self.bob, task=task)
            self._approval(2, self.alice, task=task)

    def test_batches_decide_the_same_rows(self):
        from unittest import mock

        self._queue(7, 'B')
        whole = {row.pk for row in self.actionable_for(self.alice)}
        with mock.patch.object(PendingApprovalQuery, 'SIBLING_BATCH_SIZE', 2):
            batched = {row.pk for row in self.actionable_for(self.alice)}

        self.assertEqual(batched, whole)
        self.assertEqual(len(whole), 3)

    def test_statement_size_does_not_grow_with_the_queue(self):
        from unittest import mock
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self._queue(150, 'S')
        with mock.patch.object(PendingApprovalQuery, 'SIBLING_BATCH_SIZE', 10), \
                CaptureQueriesContext(connection) as captured:
            rows = self.actionable_for(self.alice)

        self.assertEqual(len(rows), 75)
        longest = max(len(query['sql']) for query in captured)
        self.assertLess(longest, 10000, f'A {longest}-character statement for a 150-task queue')


class InMemorySiblingChecksTest(ApprovalQueryTestBase):
    """
    The engine's ``siblings`` path must decide exactly as its query path.

    ``get_signatory_details`` hands ``can_be_actioned_by`` and ``can_employee_action``
    the task rows it has already loaded, so each layer is decided in memory rather
    than by a dozen queries. Over awkward arrangements, engine settings and every
    employee, both paths must agree on every row.
    """

    def setUp(self):
        super().setUp()
        now = timezone.now()
        tasks = [
            CompanyModelSnapShot.objects.create(reference_id=f'M{index}', company_name=f'M{index}')
            for index in range(8)
        ]
        self._approval(1, self.alice, task=tasks[0])
        self._approval(1, self.bob, task=tasks[1])
        self._approval(2, self.alice, task=tasks[1])
        self._approval(1, self.bob, status='Approved', task=tasks[2])
        self._approval(2, self.alice, task=tasks[2])
        self._approval(1, self.bob, status='Overridden', task=tasks[3])
        self._approval(2, self.alice, task=tasks[3])
        self._approval(1, self.bob, status='Rejected', task=tasks[4])
        self._approval(1, self.alice, task=tasks[4])
        # A shared last layer where one approver has already decided.
        self._approval(1, self.numeric, status='Approved', task=tasks[5])
        self._approval(2, self.alice, status='Approved', task=tasks[5])
        self._approval(2, self.bob, task=tasks[5])
        # Decisions inside and outside a time window, with and without the next layer acting.
        recent = self._approval(1, self.alice, status='Approved', task=tasks[6])
        self._approval(2, self.bob, task=tasks[6])
        old = self._approval(1, self.alice, status='Rejected', task=tasks[7])
        self._approval(2, self.bob, status='Approved', task=tasks[7])
        for approval, acted_at in ((recent, now), (old, now - dt.timedelta(days=3))):
            ERPSignatoryApproval.objects.filter(pk=approval.pk).update(
                action_by=self.alice, action_by_employee_id=self.alice.employee_id, action_at=acted_at,
            )
        self.employees = [self.alice, self.bob, self.numeric]

    def assert_paths_agree(self):
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        rows = list(
            ERPSignatoryApproval.objects
            .select_related('layer__engine', 'action_by', 'task_content_type')
            .prefetch_related('role_approvers')
        )
        self.assertGreater(len(rows), 15)
        for row in rows:
            siblings = list(
                ERPSignatoryApproval.objects.filter(
                    task_content_type_id=row.task_content_type_id, task_object_id=row.task_object_id,
                ).values_list('pk', 'sequence', 'status')
            )
            for employee in self.employees:
                for allow_time in (True, False):
                    self.assertEqual(
                        ERPSignatoryApproval.objects.get(pk=row.pk).can_be_actioned_by(employee, allow_time),
                        row.can_be_actioned_by(employee, allow_time, siblings=siblings),
                        f'can_be_actioned_by: row {row.pk} ({row.status}, sequence {row.sequence}), '
                        f'{employee.employee_id}, allow_time={allow_time}',
                    )
                self.assertEqual(
                    ERPSignatoryApprovalUtils.can_employee_action(
                        employee.employee_id, row.pk, row.task_content_type_id, row.task_object_id,
                    ),
                    ERPSignatoryApprovalUtils.can_employee_action(
                        employee.employee_id, row.pk, row.task_content_type_id, row.task_object_id,
                        employee=employee, approval=row, siblings=siblings,
                    ),
                    f'can_employee_action: row {row.pk} ({row.status}), {employee.employee_id}',
                )

    def test_paths_agree_without_a_time_window(self):
        self.assert_paths_agree()

    def test_paths_agree_with_a_time_window(self):
        ERPSignatoryEngine.objects.filter(pk=self.engine.pk).update(
            allow_time_limit=True, time_limit=dt.timedelta(hours=1),
        )
        self.assert_paths_agree()

    def test_override_reach_matches_the_rows(self):
        """
        ``_override_reach_ids`` against the reach worked out by hand: for each task, the
        lowest-pk row of every layer below the employee's highest layer on it.
        """
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        rows = list(ERPSignatoryApproval.objects.prefetch_related('role_approvers'))
        expected = set()
        for task_id in {row.task_object_id for row in rows}:
            task_rows = [row for row in rows if row.task_object_id == task_id]
            mine = [row.sequence for row in task_rows
                    if any(a.employee_id == self.alice.employee_id for a in row.role_approvers.all())]
            if not mine:
                continue
            lowest_pk_per_layer = {}
            for row in task_rows:
                if row.sequence < max(mine):
                    lowest_pk_per_layer[row.sequence] = min(lowest_pk_per_layer.get(row.sequence, row.pk), row.pk)
            expected |= set(lowest_pk_per_layer.values())

        self.assertTrue(expected)
        self.assertEqual(set(ERPSignatoryApprovalUtils._override_reach_ids(self.alice.employee_id)), expected)
        self.assertEqual(
            set(ERPSignatoryApprovalUtils._override_reach_ids(self.alice.employee_id, self.content_type.id)),
            expected,
        )
        other_type = ContentType.objects.get_for_model(ERPSignatoryEngine)
        self.assertEqual(set(ERPSignatoryApprovalUtils._override_reach_ids(self.alice.employee_id, other_type.id)), set())

        # A superseded round is out of reach.
        ERPSignatoryApproval.objects.update(is_current_round=False)
        self.assertEqual(set(ERPSignatoryApprovalUtils._override_reach_ids(self.alice.employee_id)), set())

    def test_paths_agree_when_roles_may_override(self):
        ERPSignatoryEngine.objects.filter(pk=self.engine.pk).update(allow_roles_to_override=True)
        ERPSignatoryLayer.objects.filter(engine=self.engine, layer_number=2).update(can_override=True)
        for layer in ERPSignatoryLayer.objects.filter(engine=self.engine, layer_number=2):
            layer.signatories.set([self.alice, self.bob])
        self.assert_paths_agree()


class DeepLinkTest(ApprovalQueryTestBase):
    """
    Where a row sends you, which for every ERP module was a 404.

    `NOTIFICATION_APPROVAL_LINK_DICT` stores its paths WITHOUT a leading slash,
    because the notification sender concatenates them onto a base URL that ends
    in one. The Approval Center hands the same strings to `next/link`, which
    resolves a slashless href against the CURRENT path -- so from
    `/dashboards/workspace` the requisition template became
    `/dashboards/requisition-management/requisition-details/<id>` and opened
    nothing. HRM's half was unaffected because its descriptors write the slash
    themselves, which is why the fault looked ERP-specific.
    """

    def test_every_rendered_link_is_site_absolute(self):
        from analytics.approvals import links

        rendered = [
            links.render(template, {'id': 7, 'company_id': 3, 'project_code': 'P1',
                                    'risk_id': 9})
            for template in NOTIFICATION_APPROVAL_LINK_DICT.values()
        ]

        self.assertTrue(rendered)
        for path in rendered:
            self.assertIsNotNone(path, 'a template failed to render with full context')
            self.assertTrue(
                path.startswith('/'),
                f'{path!r} would resolve against whatever page the panel is on',
            )
            self.assertFalse(path.startswith('//'), f'{path!r} reads as a host')

    def test_a_template_needing_context_we_lack_yields_no_link(self):
        """
        `None`, not a guess.

        The planning-and-forecasting routes interpolate `{project_code}`, which
        is only knowable by loading the task. A missing link renders as a
        non-clickable row; a wrong one sends somebody to a 404 and reads as
        data loss.
        """
        from analytics.approvals import links

        self.assertIsNone(
            links.render('planning-forecasting/projects/{project_code}/risks/{id}',
                         {'id': 7, 'company_id': 3}),
        )


class BridgedHRMWorkflowTest(TestCase):
    """
    The five HRM workflows that reach the panel through ERP, told apart.

    Every HRM record routed to the signatory engine is an `HRMTaskSnapshot`, and
    all of them share ONE ContentType. The Approval Center grouped and labelled
    by content type alone, so payroll runs, loans, salary advances, attendance
    regularizations and payment collections arrived as a single chip reading
    "Hrm task snapshot" -- with `str(snapshot)` for a title
    ("salary_advance:412 (pending)") and no link at all, because
    `NOTIFICATION_APPROVAL_LINK_DICT` has no entry for that verbose name.

    `task_type` carries the real identity. Nothing here is invented; it is read.
    """

    def setUp(self):
        self.company = CompanyModelSnapShot.objects.create(
            # The HRM company id, which is what an HRM page's `?company=` needs.
            reference_id='77', reference_source='hrm', company_name='Bridge Co',
        )
        self.approver = EmployeeModelSnapshot.objects.create(
            employee_id='BR-E1', employee_full_name='Bridget Approver',
            employee_status='Active', company_reference_id='77',
        )
        self.requester = EmployeeModelSnapshot.objects.create(
            employee_id='BR-E2', employee_full_name='Ray Requester',
            employee_status='Active', company_reference_id='77',
        )
        self.content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)

        self.advance = self._task('salary_advance', 'Salary Advance', '412',
                                  {'advance_amount': '15000', 'reason': 'Medical'})
        self.loan = self._task('employee_loan', 'Employee Loan', '88',
                               {'loan_amount': '250000'})

    def _task(self, key, label, hrm_object_id, payload):
        task_type = HRMTaskType.objects.create(key=key, label=label)
        snapshot = HRMTaskSnapshot.objects.create(
            task_type=task_type, hrm_object_id=hrm_object_id, company=self.company,
            submitter=self.requester, status='pending', payload=payload,
        )
        engine = ERPSignatoryEngine.objects.create(
            company=self.company, task_content_type=self.content_type,
            task_type=task_type, name=label,
        )
        layer = ERPSignatoryLayer.objects.create(
            engine=engine, layer_number=1, name='Layer 1',
        )
        layer.signatories.set([self.approver])
        approval = ERPSignatoryApproval.objects.create(
            task_content_type=self.content_type,
            task_object_id=str(snapshot.pk),
            layer=layer, role_type='signatory', sequence=1, status='Pending',
            approver_employee_id=self.approver.employee_id,
        )
        approval.role_approvers.add(self.approver)
        return snapshot

    def service(self):
        from analytics.approvals.service import ApprovalCenterService
        from analytics.core.context import ERPAnalyticsContext

        return ApprovalCenterService(ERPAnalyticsContext(
            request=None, user=None, employee=self.approver,
            company_ids=(str(self.company.id),),
        ))

    # ------------------------------------------------------------------

    def test_each_bridged_workflow_is_its_own_group(self):
        summary = self.service().summary()

        self.assertEqual(summary['total'], 2)
        labels = {group['label'] for group in summary['groups']}
        self.assertEqual(labels, {'Salary Advance', 'Employee Loan'})
        self.assertNotIn(
            'Hrm task snapshot', labels,
            'the shared bridge model is still naming the chips',
        )
        # Two chips, not one with a count of two.
        self.assertEqual([group['count'] for group in summary['groups']], [1, 1])

    def test_a_group_stays_in_the_hr_module_so_the_page_filters_still_match(self):
        """
        The HR and Payroll dashboards keep ERP's `HR` module and drop the rest,
        because that module IS the bridge's own set. Splitting these into finer
        modules would silently empty both panels.
        """
        for group in self.service().summary()['groups']:
            self.assertEqual(group['module'], 'HR')

    def test_a_group_queue_url_narrows_to_its_own_workflow(self):
        summary = self.service().summary()
        advance = next(g for g in summary['groups'] if g['label'] == 'Salary Advance')

        self.assertIn('task_type=salary_advance', advance['queue_url'])

        rows = self.service().queue(
            content_type_id=self.content_type.id, task_type='salary_advance',
        )['rows']

        self.assertEqual(len(rows), 1, 'the loan leaked into the advance queue')
        self.assertEqual(rows[0]['label'], 'Salary Advance')

    def test_a_row_is_named_by_who_asked_and_what_for(self):
        rows = self.service().queue(task_type='salary_advance')['rows']

        self.assertEqual(rows[0]['title'], 'Ray Requester - Salary Advance')
        self.assertIn('15000', rows[0]['subtitle'])
        self.assertIn('Medical', rows[0]['subtitle'])

    def test_a_row_links_to_the_hrm_record_with_the_hrm_ids(self):
        """
        Both ids in the link are HRM's, and neither is the one ERP holds.

        `task_object_id` is the snapshot's own ERP-side id and `company_id` in
        the ERP context is `CompanyModelSnapShot.id`, a UUID. The page at the
        other end is an HRM page: it wants the real record id and the HRM
        company id, which are `hrm_object_id` and the company's `reference_id`.
        """
        rows = self.service().queue(task_type='salary_advance')['rows']
        link = rows[0]['deep_link']

        self.assertEqual(link, '/salary/salary-advance-management/412?company_id=77')
        self.assertTrue(link.startswith('/'))
        # Segment-wise, not `assertNotIn`: the snapshot pk is a small integer
        # and would match as a substring of an unrelated number in the URL.
        path, _, query = link.partition('?')
        self.assertNotEqual(path.rsplit('/', 1)[-1], str(self.advance.pk))
        self.assertNotIn(str(self.company.id), query)

    def test_salary_workflows_link_to_the_pages_that_exist(self):
        for key, page in (
            ('salary_increment_request', 'employee-salary-increment-management'),
            ('salary_appraisal', 'hr-salary-appraisal'),
        ):
            self._task(key, key, '31', {'employee_name': 'Ana', 'action_type': 'Promotion'})
            row = self.service().queue(task_type=key)['rows'][0]
            self.assertEqual(row['deep_link'], f'/salary-appraisal/{page}/31?company=77')
        self.assertEqual(row['subtitle'], 'Employee: Ana · Promotion')

    def test_onboarding_requests_link_and_say_what_they_change(self):
        self._task('employee_onboarding', 'Employee Onboarding', '31', {
            'employee_name': 'Ana', 'request_type': 'Update', 'sections': 'Bank Information'})
        row = self.service().queue(task_type='employee_onboarding')['rows'][0]
        self.assertEqual(row['deep_link'], '/employee-onboarding/onboarding-requests/31?company=77')
        self.assertEqual(row['subtitle'], 'Employee: Ana · Update · Bank Information')

    def test_record_id_is_the_hrm_record_not_the_snapshot(self):
        rows = self.service().queue(task_type='employee_loan')['rows']

        self.assertEqual(rows[0]['record_id'], '88')

    def test_an_unregistered_task_type_still_gets_a_name_and_no_link(self):
        """
        `HRMTaskType` rows are created by admins at runtime, so a workflow can
        exist that this deployment has no route for. It gets its real label and
        a readable title; the link is `None`, which the panel renders as "no
        direct link" rather than as a 404.
        """
        self._task('some_new_workflow', 'Some New Workflow', '5', {})

        rows = self.service().queue(task_type='some_new_workflow')['rows']

        self.assertEqual(rows[0]['label'], 'Some New Workflow')
        self.assertEqual(rows[0]['title'], 'Ray Requester - Some New Workflow')
        self.assertIsNone(rows[0]['deep_link'])


class ModuleCoverageTest(TestCase):
    """
    Every approvable document has an Approval Center group.

    A model reaches the panel through a signatory link but is grouped by
    `MODULE_BY_MODEL`; one missing from that table lands under "Other", which is
    how customer receipts and vendor adjustments sat outside Accounting and
    Procurement until Phase 8b.
    """

    def test_every_linked_document_has_a_module(self):
        from django.apps import apps
        from django.utils.text import capfirst
        from analytics.approvals.service import MODULE_BY_MODEL

        by_label = {}
        for model in apps.get_models():
            by_label.setdefault(capfirst(model._meta.verbose_name), []).append(model._meta.model_name)

        missing = []
        for label in NOTIFICATION_APPROVAL_LINK_DICT:
            names = by_label.get(label, [])
            if not any(MODULE_BY_MODEL.get(name) for name in names):
                missing.append((label, names))
        self.assertEqual(missing, [], 'linked approvable documents grouped under "Other"')

    def test_every_registered_handler_has_link_module_and_dispatch(self):
        from django.utils.text import capfirst
        from analytics.approvals.service import MODULE_BY_MODEL
        from system_manager.signatory_layer.handler_registry import (
            get_approval_handler, registered_models)

        expected = {
            'quotation': 'Sales', 'salesorder': 'Sales', 'salesinvoice': 'Sales',
            'creditnote': 'Sales', 'debitnote': 'Sales', 'pricelist': 'Sales',
            'billofmaterial': 'Production', 'productionorder': 'Production',
            'productionreceipt': 'Production', 'overheadtrueuprun': 'Production',
        }
        registered = {m._meta.model_name: m for m in registered_models()}
        for name, module in expected.items():
            with self.subTest(model=name):
                self.assertIn(name, registered)
                self.assertEqual(MODULE_BY_MODEL.get(name), module)
                self.assertIn(capfirst(registered[name]._meta.verbose_name), NOTIFICATION_APPROVAL_LINK_DICT)
                handler = get_approval_handler(name)
                for hook in ('post_approval_logic', 'post_rejection_logic', 'get_main_status'):
                    self.assertTrue(callable(getattr(handler, hook, None)), f'{name}.{hook}')

    def test_legacy_receipt_and_vendor_adjustment_are_grouped(self):
        from analytics.approvals.service import MODULE_BY_MODEL

        self.assertEqual(MODULE_BY_MODEL['receipt'], 'Accounting')
        self.assertEqual(MODULE_BY_MODEL['vendoradjustment'], 'Procurement')


class DecisionInDocumentHistoryTest(ApprovalQueryTestBase):
    """
    A signatory decision lands in the document's own history (Phase 8b).

    History pages read CRUDLog rows on the document; the signatory utils only
    audited the approval row, so a Sales Order's history never said who
    approved it. The engine's own approve/reject is stubbed: what is pinned
    here is the audit write around it, not the engine.
    """

    def setUp(self):
        super().setUp()
        from django.test import RequestFactory
        from authentication.models import ERPUser
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        request = RequestFactory().post('/')
        request.user = ERPUser({'user_id': 1, 'username': 'alice', 'employee_id': self.alice.employee_id, 'is_authenticated': True})
        self.utils = ERPSignatoryApprovalUtils(request)
        self.approval = self._approval(1, self.alice)

    def _document_logs(self, action):
        from audit.models import CRUDLog
        return CRUDLog.objects.filter(content_type=self.content_type, object_id=str(self.task.pk), action=action)

    def test_approve_and_reject_are_logged_on_the_document(self):
        from unittest.mock import patch

        with patch.object(ERPSignatoryApproval, 'approve'), \
                patch('system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalDetailsSerializer'):
            self.utils.approve(self.approval, 'Looks right')
        log = self._document_logs('APPROVE').get()
        self.assertEqual(log.operation, 'Approved at signatory layer 1')
        self.assertEqual(log.changes, {'comments': 'Looks right'})

        with patch.object(ERPSignatoryApproval, 'reject'), \
                patch('system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalDetailsSerializer'):
            self.utils.reject(self.approval)
        log = self._document_logs('REJECT').get()
        self.assertEqual(log.operation, 'Rejected at signatory layer 1')
        self.assertIsNone(log.changes)

    def test_overrides_are_logged_on_the_document(self):
        from unittest.mock import patch

        ser = 'system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalDetailsSerializer'
        with patch.object(ERPSignatoryApproval, 'override_approve', return_value=self.approval), patch(ser):
            self.utils.override_approve(self.content_type.pk, self.task.pk, 'urgent')
        with patch.object(ERPSignatoryApproval, 'override_reject', return_value=self.approval), patch(ser):
            self.utils.override_reject(self.content_type.pk, self.task.pk)
        self.assertEqual(self._document_logs('APPROVE').get().operation,
                         'Approved by override (last signatory layer)')
        self.assertEqual(self._document_logs('REJECT').get().operation,
                         'Rejected by override (last signatory layer)')

    def test_hrm_snapshots_and_missing_documents_are_skipped(self):
        from audit.models import CRUDLog

        before = CRUDLog.objects.count()
        hrm_type = ContentType.objects.get_for_model(HRMTaskSnapshot)
        self.utils._log_on_document(hrm_type, '1', 'APPROVE', 'x')
        self.utils._log_on_document(self.content_type, '999999', 'APPROVE', 'x')
        self.assertEqual(CRUDLog.objects.count(), before)
