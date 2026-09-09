"""
Requisition analytics: the endpoint that had never returned a response, the
project code that was never checked, and the zeros that mean nothing.

Built on `tests.requisition_management.test_item_type_invariant
.ItemTypeInvariantBase` -- the requisition team's own object graph, which
already carries a company, a project type, a project, a warehouse and the
factory helpers these endpoints read.

The twelve endpoints in this module had no callers anywhere in the frontend, and
it showed. Three findings, one test class each:

`ProjectAnalyticsTest` covers a hard failure. `by-project` annotated
`total_amount=Sum('total_amount')` and then asked for `Avg('total_amount')`,
which Django resolves against the annotation rather than the field --
`FieldError: 'total_amount' is an aggregate`, every single call, since the day it
was written.

`ProjectAccessTest` covers a disclosure. `project-budget/<project_code>/` passed
the code straight from the URL into `Project.objects.get(project_code=...)` with
no scoping of any kind, so anyone holding `requisition:view` could read any
project's planned cost, consumption and variance. Project codes are short.

`UndecidableTest` covers the quiet kind. `overdue_count` is 0 on this deployment
because not one of the 15,293 requisitions carries a required-by date -- not
because nothing is late. A count that can only ever be zero is not an all-clear,
and `open_with_required_date` is what lets a reader tell the two apart.
"""

import datetime as dt
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.utils import timezone

from project_management.models import Project, ProjectType
from requisition_management.models import Requisition
from snapshot.models import CompanyModelSnapShot
from tests.requisition_management.test_item_type_invariant import ItemTypeInvariantBase

import requisition_management.utils.analytics_utils as analytics_module
from requisition_management.utils.analytics_utils import RequisitionAnalyticsUtils

TODAY = timezone.now().date()


class RequisitionAnalyticsTestBase(ItemTypeInvariantBase):

    def utils(self, own=None, permitted=None):
        """
        The analytics over a fixed grant.

        `get_user_company()` returns `(own_company, permitted_companies)`; both
        halves matter here, because the superuser case is exactly the one where
        the first is `None`.
        """
        request = mock.Mock()
        request.query_params = {}
        patcher = mock.patch.object(analytics_module, 'UserAccessServiceUtils')
        access = patcher.start()
        self.addCleanup(patcher.stop)
        if own is None and permitted is None:
            own, permitted = self.company, [self.company]
        access.return_value.get_user_company.return_value = (own, permitted or [])
        return RequisitionAnalyticsUtils(request)

    def _other_company(self):
        company = CompanyModelSnapShot.objects.create(
            reference_id='OTHER-REQ', company_name='Other Requisition Co',
            company_short_name='ORC')
        project_type = ProjectType.objects.create(company=company, type_name='Other')
        project = Project.objects.create(
            project_code='OTH-PRJ-01', project_type=project_type,
            project_name='Other Project', short_name='OTH')
        return company, project

    def _requisition(self, no, status='SUBMITTED', amount='100.000',
                     project=None, required_by=None):
        requisition = Requisition.objects.create(
            requisition_no=no, project=project or self.project,
            from_store=self.warehouse, to_store=self.warehouse,
            requested_by=self.employee, created_by=self.employee,
            requisition_status=status,
        )
        # `total_amount` is maintained by the line-item cascade; these tests are
        # about the analytics over it, so it is set directly.
        fields = {'total_amount': Decimal(amount)}
        if required_by is not None:
            fields['required_by_date'] = required_by
        Requisition.objects.filter(pk=requisition.pk).update(**fields)
        requisition.refresh_from_db()
        return requisition


class ProjectAnalyticsTest(RequisitionAnalyticsTestBase):

    def test_by_project_returns_a_response(self):
        """
        It never had. `Avg('total_amount')` resolved to the `Sum` annotation
        above it and raised on every call, which is how an endpoint ships broken
        and stays that way: nothing in the frontend called it.
        """
        self._requisition('P-REQ-1', amount='100.000')
        self._requisition('P-REQ-2', amount='300.000')

        data = self.utils().get_project_analytics({})

        self.assertEqual(data['labels'], [self.project.project_name])
        self.assertEqual(data['datasets']['counts'], [2])
        self.assertEqual(data['datasets']['amounts'], [400.0])

    def test_the_average_is_the_mean_of_the_group(self):
        """
        Derived from sum over count rather than aggregated again.
        `total_amount` is non-null with a default of 0, so the two agree exactly
        -- and unlike a second `Avg` this cannot collide with the alias.
        """
        self._requisition('P-REQ-3', amount='100.000')
        self._requisition('P-REQ-4', amount='300.000')

        row = self.utils().get_project_analytics({})['raw_data'][0]

        self.assertEqual(row['total_amount'], Decimal('400.000'))
        self.assertEqual(row['count'], 2)
        self.assertEqual(row['avg_amount'], Decimal('200.000'))

    def test_a_project_with_no_requisitions_does_not_divide_by_zero(self):
        """The guard on the derived mean, which an `Avg` would have had for free."""
        data = self.utils().get_project_analytics({})

        self.assertEqual(data['raw_data'], [])


class ProjectAccessTest(RequisitionAnalyticsTestBase):

    def test_a_project_in_the_callers_company_is_owned(self):
        self.assertTrue(self.utils().owns_project(self.project.project_code))

    def test_another_companys_project_is_not(self):
        """
        The disclosure. Before `owns_project` existed the code went from the URL
        straight into `Project.objects.get(project_code=...)`, and the budget
        overview it returns is planned cost, consumption and variance.
        """
        _, foreign = self._other_company()

        self.assertFalse(self.utils().owns_project(foreign.project_code))

    def test_an_unknown_or_missing_code_is_not_owned(self):
        utils = self.utils()

        self.assertFalse(utils.owns_project('NO-SUCH-PROJECT'))
        self.assertFalse(utils.owns_project(''))
        self.assertFalse(utils.owns_project(None))

    def test_a_project_with_no_project_type_reaches_no_company(self):
        """
        `project_type` is nullable and is the only route from a project to a
        company. A project without one belongs to nobody, so it is refused
        rather than waved through -- the fail-closed reading.
        """
        orphan = Project.objects.create(
            project_code='ORPHAN-01', project_name='Orphan', short_name='ORP')

        self.assertFalse(self.utils().owns_project(orphan.project_code))


class ScopeTest(RequisitionAnalyticsTestBase):

    def test_another_companys_requisitions_are_never_counted(self):
        _, foreign = self._other_company()
        self._requisition('S-REQ-MINE', amount='100.000')
        self._requisition('S-REQ-THEIRS', amount='999.000', project=foreign)

        summary = self.utils().get_status_analytics({})['summary']

        self.assertEqual(summary['total_requisitions'], 1)
        self.assertEqual(summary['total_amount'], 100.0)

    def test_a_superuser_gets_figures_rather_than_an_error(self):
        """
        `get_user_company()[0]` is `None` for a superuser of either service, and
        reading it alone raised "User company not found" -- so every endpoint in
        this module was broken for the caller most likely to open them.
        """
        other, foreign = self._other_company()
        self._requisition('SU-REQ-MINE', amount='100.000')
        self._requisition('SU-REQ-THEIRS', amount='400.000', project=foreign)

        summary = self.utils(own=None, permitted=[self.company, other]) \
            .get_status_analytics({})['summary']

        self.assertEqual(summary['total_requisitions'], 2)
        self.assertEqual(summary['total_amount'], 500.0)

    def test_no_company_at_all_still_refuses(self):
        """Fail closed: no grant is an error, not an unfiltered queryset."""
        with self.assertRaises(ValidationError):
            self.utils(own=None, permitted=[]).get_status_analytics({})

    def test_the_payload_names_the_company_it_covered(self):
        """
        This module takes no company parameter, so the dashboard's company
        selector cannot reach it. Saying which company was answered for is what
        stops one company's requisitions being read under another's heading.
        """
        scope = self.utils().get_dashboard_summary({})['scope']

        self.assertEqual(
            [entry['name'] for entry in scope['companies']],
            [self.company.company_name])
        self.assertIn('no company parameter', scope['note'])


class UndecidableTest(RequisitionAnalyticsTestBase):
    """A zero that can only ever be zero is not an all-clear."""

    def test_no_required_by_date_anywhere_is_reported_as_such(self):
        self._requisition('U-REQ-1', status='SUBMITTED')

        summary = self.utils().get_pending_requisitions_summary({})

        self.assertEqual(summary['overdue_count'], 0)
        self.assertEqual(summary['open_with_required_date'], 0)

    def test_a_dated_requisition_makes_the_question_answerable(self):
        self._requisition('U-REQ-2', status='SUBMITTED',
                          required_by=TODAY + dt.timedelta(days=7))

        summary = self.utils().get_pending_requisitions_summary({})

        self.assertEqual(summary['open_with_required_date'], 1)
        self.assertEqual(summary['overdue_count'], 0)

    def test_a_past_date_on_an_open_requisition_is_overdue(self):
        self._requisition('U-REQ-3', status='APPROVED',
                          required_by=TODAY - dt.timedelta(days=3))

        summary = self.utils().get_pending_requisitions_summary({})

        self.assertEqual(summary['open_with_required_date'], 1)
        self.assertEqual(summary['overdue_count'], 1)

    def test_a_closed_requisition_is_never_overdue(self):
        """
        Only DRAFT, SUBMITTED and APPROVED are open. A rejected requisition with
        a date in the past is not waiting on anybody.
        """
        self._requisition('U-REQ-4', status='REJECTED',
                          required_by=TODAY - dt.timedelta(days=3))

        summary = self.utils().get_pending_requisitions_summary({})

        self.assertEqual(summary['open_with_required_date'], 0)
        self.assertEqual(summary['overdue_count'], 0)


class BundleTest(RequisitionAnalyticsTestBase):

    def test_the_dashboard_bundles_what_five_widgets_would_have_fetched(self):
        """
        The tab points five widgets at this one endpoint and the client shares a
        single in-flight request between them, so what it carries is the whole
        contract for that call.
        """
        self._requisition('B-REQ-1')

        data = self.utils().get_dashboard_summary({})

        for key in ('scope', 'status_analytics', 'priority_analytics',
                    'pending_summary', 'item_type_analytics', 'top_items',
                    'trend', 'order_receive'):
            with self.subTest(key=key):
                self.assertIn(key, data)

    def test_the_bundled_status_block_matches_the_standalone_endpoint(self):
        """Same question, two routes; a difference would mean two rules."""
        self._requisition('B-REQ-2', amount='250.000')
        utils = self.utils()

        bundled = utils.get_dashboard_summary({})['status_analytics']['summary']
        standalone = utils.get_status_analytics({})['summary']

        self.assertEqual(bundled, standalone)
