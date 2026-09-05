"""
The ERP scope endpoint: the HRM-to-ERP identifier translation.

This exists because the two services do not name the same company the same way.
HRM's `Company` has an integer primary key; ERP's `CompanyModelSnapShot` has a
UUID one and keeps HRM's id beside it as `reference_id`. The dashboard shell is
served by HRM, so it knows companies as integers, and every ERP endpoint scopes
on the UUID -- sending HRM's `company_id=1` to ERP returns

    400 {"error": "You do not have access to this company"}

which reads as a permission fault and is really a vocabulary mismatch. The
endpoint under test is what lets the client translate one into the other.

`test_the_reference_id_is_the_hrm_company_id` is the load-bearing one: every ERP
tab in the workspace joins on that field, so if it ever stops carrying the HRM
id the tabs do not degrade, they all report the company as unknown.
"""
from django.test import TestCase
from rest_framework.test import APIClient

from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot

SCOPE = '/api/analytics/scope/'


class ScopeEndpointTestBase(TestCase):

    def setUp(self):
        self.alpha = CompanyModelSnapShot.objects.create(
            reference_id='1', company_name='Alpha Ltd', company_short_name='AL',
        )
        self.beta = CompanyModelSnapShot.objects.create(
            reference_id='2', company_name='Beta Ltd', company_short_name='BE',
        )
        self.alpha_hq = LocationModelSnapshot.objects.create(
            reference_id='10', location_name='Alpha HQ', location_code='AHQ',
            company_reference_id='1',
        )
        self.beta_hq = LocationModelSnapshot.objects.create(
            reference_id='20', location_name='Beta HQ', location_code='BHQ',
            company_reference_id='2',
        )

    def scope_for(self, companies):
        """
        Call the endpoint with `get_user_company` stubbed to `companies`.

        Stubbed rather than fixtured because the real resolution round-trips to
        HRM over HMAC for the caller's grant, and this test is about the shape
        of the translation, not about that transport.
        """
        from unittest import mock

        client = APIClient()
        with mock.patch(
            'analytics.scope.views.UserAccessServiceUtils'
        ) as access, mock.patch(
            'authentication.permissions.IsAuthenticated.has_permission',
            return_value=True,
        ):
            access.return_value.get_user_company.return_value = (None, companies)
            return client.get(SCOPE)


class ScopeShapeTest(ScopeEndpointTestBase):

    def test_the_reference_id_is_the_hrm_company_id(self):
        """
        The join key every ERP tab depends on.

        If this stops carrying the HRM id, no tab breaks loudly -- they all
        quietly report the company as not known to ERP, which looks like a sync
        failure and is not one.
        """
        response = self.scope_for([self.alpha])

        self.assertEqual(response.status_code, 200, response.data)
        company = response.data['data']['companies'][0]
        self.assertEqual(company['reference_id'], '1')
        self.assertEqual(company['id'], str(self.alpha.id))

    def test_the_erp_id_is_a_uuid_not_the_hrm_integer(self):
        """The whole reason the endpoint exists."""
        response = self.scope_for([self.alpha])

        company = response.data['data']['companies'][0]
        self.assertNotEqual(company['id'], company['reference_id'])
        self.assertEqual(len(company['id']), 36)

    def test_only_the_callers_own_companies_are_listed(self):
        response = self.scope_for([self.alpha])

        names = {row['name'] for row in response.data['data']['companies']}
        self.assertEqual(names, {'Alpha Ltd'})

    def test_locations_follow_the_companies_the_caller_holds(self):
        """
        `LocationModelSnapshot` has no foreign key to the company snapshot, only
        a `company_reference_id` string, so the filter is on that. Getting it
        wrong lists every location in the group.
        """
        response = self.scope_for([self.alpha])

        names = {row['name'] for row in response.data['data']['locations']}
        self.assertEqual(names, {'Alpha HQ'})

    def test_a_caller_with_two_companies_gets_both_sets(self):
        response = self.scope_for([self.alpha, self.beta])

        self.assertEqual(len(response.data['data']['companies']), 2)
        self.assertEqual(len(response.data['data']['locations']), 2)

    def test_no_companies_yields_no_locations_rather_than_all_of_them(self):
        """
        Fail closed. An empty company grant must not fall through to an
        unfiltered location query, which is the shape that turns "you may see
        nothing" into "you may see everything".
        """
        response = self.scope_for([])

        self.assertEqual(response.data['data']['companies'], [])
        self.assertEqual(response.data['data']['locations'], [])

    def test_a_location_carries_its_companys_hrm_id(self):
        """So the client can narrow locations to the company the shell selected."""
        response = self.scope_for([self.alpha])

        location = response.data['data']['locations'][0]
        self.assertEqual(location['company_reference_id'], '1')
        self.assertEqual(location['reference_id'], '10')
