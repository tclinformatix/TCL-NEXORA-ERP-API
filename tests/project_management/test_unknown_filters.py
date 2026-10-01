"""A filter an endpoint does not read is refused, for callers that are services.

The list endpoints read filters with ``query_params.get(name)``; anything under
another name is silently dropped and the whole company comes back with a 200.
Nexora AI sent the budget list ``boq_header_code`` where it reads
``boq_budgeting_header_code`` and told a user their BOQ line had 895 budget
items.

Pinned here:

* a service call naming an unread filter gets a 400 that names it;
* a browser call is left alone, so no screen breaks over a stray parameter;
* the two filters that go by different names on sibling endpoints are accepted
  under both.
"""
from django.test import SimpleTestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from system_manager.utils.query_filters import (company_required, first_param,
                                               reject_unknown_filters,
                                               unknown_filters)

BUDGET_HEADER_FILTERS = ('boq_budgeting_header_code', 'boq_header_code',
                         'project_code', 'status', 'search')


def a_request(params, service=None):
    extra = {'HTTP_X_SERVICE_NAME': service} if service else {}
    return Request(APIRequestFactory().get('/', params, **extra))


class UnknownFilterTests(SimpleTestCase):

    def test_a_service_call_with_an_unread_filter_is_refused(self):
        response = reject_unknown_filters(
            a_request({'company_id': 'c', 'boq_code': 'BOQH-1'}, service='nexora_ai'),
            ('project_code', 'status', 'search'),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['unknown'], ['boq_code'])
        self.assertIn('boq_code', response.data['error'])
        self.assertIn('project_code', response.data['error'])

    def test_a_service_call_with_known_filters_passes(self):
        self.assertIsNone(reject_unknown_filters(
            a_request({'company_id': 'c', 'boq_header_code': 'BOQH-1',
                       'page': 2, 'page_size': 100}, service='nexora_ai'),
            BUDGET_HEADER_FILTERS,
        ))

    def test_a_browser_call_is_never_refused(self):
        """No `X-Service-Name`: the screens keep behaving exactly as before."""
        self.assertIsNone(reject_unknown_filters(
            a_request({'company_id': 'c', '_': '1759300000', 'whatever': 'x'}),
            BUDGET_HEADER_FILTERS,
        ))

    def test_pagination_and_company_are_always_accepted(self):
        self.assertEqual(
            unknown_filters(a_request({'page': 1, 'page_size': 5,
                                       'company_id': 'c'}), ()),
            [],
        )


class AliasTests(SimpleTestCase):

    def test_the_boq_code_is_read_under_either_name(self):
        for name in ('boq_budgeting_header_code', 'boq_header_code'):
            with self.subTest(name=name):
                self.assertEqual(
                    first_param(a_request({name: 'BOQH-2609-0001'}),
                                'boq_budgeting_header_code', 'boq_header_code'),
                    'BOQH-2609-0001',
                )

    def test_project_works_reads_project_or_project_code(self):
        for name in ('project', 'project_code'):
            with self.subTest(name=name):
                self.assertEqual(
                    first_param(a_request({name: 'PB2'}), 'project', 'project_code'),
                    'PB2',
                )

    def test_nothing_sent_is_none(self):
        self.assertIsNone(first_param(a_request({}), 'project', 'project_code'))


class CompanyRequiredTests(SimpleTestCase):

    def test_a_missing_company_is_a_400_not_a_500(self):
        response = company_required(a_request({}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error'], 'Company ID is required')

    def test_a_company_passes(self):
        self.assertIsNone(company_required(a_request({'company_id': 'c'})))
