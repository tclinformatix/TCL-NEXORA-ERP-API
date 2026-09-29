"""Finding one BOQ line, by whichever of its names the caller is holding.

A BOQ line answers to four different things, and which one somebody has
depends entirely on where they are looking:

* ``BOQI-PB2-0926-0006`` — the code ERP generated, shown on Nexora AI's cards;
* ``RHD Basic Rate of Labour 10`` — the reference the client's own BOQ printed
  beside that row, and therefore what a quantity surveyor reads out;
* ``Carrying of Facing Panel (Skilled Labour)`` — the item name;
* the description.

The search covered the first, the third and the unit. Leaving the **client
reference** out was not a gap anyone would notice from the code: it is the one
field the assistant listed back to users when asking which line they meant. So
it printed eight references, the user copied one, and the search returned
nothing. Two round trips to arrive exactly nowhere.

Also pinned: a BOQ code that does not exist is a 404. It used to let
``BOQHeader.DoesNotExist`` escape into the blanket ``except Exception``, which
made it a 500 — and a 500 is read downstream as the service being down. A user
asking Nexora AI to list a BOQ's items was told "Nexora is not responding right
now" when the only thing wrong was that they had typed a line's code where a
BOQ's code goes.
"""
from django.core.exceptions import ValidationError
from rest_framework.test import APIRequestFactory

from project_management.boq_management.boq_header_lineitem.utils import (
    BOQHeaderLineItemsUtils)
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.models import ProjectWorks

from .test_bulk_upload_specs import BulkSpecTestCase


class BOQLineSearchTestCase(BulkSpecTestCase):
    """One BOQ with three lines off the document this went wrong on."""

    def setUp(self):
        super().setUp()
        self.work = ProjectWorks.objects.create(
            project=self.project, project_work_name='Ataikhola2 Bridge',
        )
        self.header = BOQHeader.objects.create(
            project=self.project, project_work=self.work, title='Bridge BOQ',
        )
        self.skilled = self._line('RHD Basic Rate of Labour 10',
                                  'Carrying of Facing Panel (Skilled Labour)')
        self.unskilled = self._line('RHD Basic Rate of Labour 12',
                                    'Carrying of Facing Panel (UnSkilled Labour)')
        self.crane = self._line('MR', 'H.C: of KATO Mobile Crane (Upto 5 Ton)')

    def _line(self, reference, name):
        return BOQHeaderLineItem.objects.create(
            boq_header=self.header, unit=self.uom, item_name=name,
            description=name, reference_to_client_BOQ=reference,
            quantity='250.000', rate='550.000', estimated_cost='137500.000',
        )

    def utils(self):
        """The real utils, without the HRM round trip its constructor makes.

        Everything under test is the queryset and the serializer; the access
        scoping it would otherwise fetch is set here to this company.
        """
        instance = BOQHeaderLineItemsUtils.__new__(BOQHeaderLineItemsUtils)
        instance.request = APIRequestFactory().get('/', {'page_size': 100})
        instance.request.query_params = instance.request.GET
        instance.user_company = self.company
        instance.user_companies = [self.company]
        instance.user_locations = [self.location]
        return instance

    @staticmethod
    def _rows(answer):
        payload = getattr(answer, 'data', answer)
        return payload.get('results', payload.get('data', payload))

    def company_search(self, term):
        return [row['code'] for row in self._rows(
            self.utils().fetch_company_boq_header_line_items(
                self.company.pk, {'search': term}))]

    def header_search(self, term=None, code=None):
        return [row['code'] for row in self._rows(
            self.utils().fetch_boq_header_line_items(
                None, code if code is not None else self.header.code, term))]


class SearchingAcrossTheCompanyTests(BOQLineSearchTestCase):

    def test_the_client_reference_finds_its_line(self):
        """The field the assistant lists back, and could not then search for."""
        self.assertEqual(self.company_search('RHD Basic Rate of Labour 12'),
                         [self.unskilled.code])

    def test_the_generated_code_finds_its_line(self):
        self.assertEqual(self.company_search(self.crane.code),
                         [self.crane.code])

    def test_the_item_name_finds_its_line(self):
        self.assertEqual(self.company_search('KATO Mobile Crane'),
                         [self.crane.code])

    def test_a_partial_reference_still_narrows(self):
        """`icontains` is a net, not an answer — two lines share this prefix,
        and both come back for the caller to choose between."""
        self.assertEqual(
            sorted(self.company_search('RHD Basic Rate')),
            sorted([self.skilled.code, self.unskilled.code]),
        )

    def test_a_term_matching_nothing_returns_nothing(self):
        self.assertEqual(self.company_search('Piling'), [])


class SearchingInsideOneBOQTests(BOQLineSearchTestCase):

    def test_the_client_reference_finds_its_line(self):
        self.assertEqual(self.header_search('RHD Basic Rate of Labour 10'),
                         [self.skilled.code])

    def test_the_generated_code_finds_its_line(self):
        self.assertEqual(self.header_search(self.crane.code),
                         [self.crane.code])

    def test_the_item_name_finds_its_line(self):
        self.assertEqual(self.header_search('KATO'), [self.crane.code])

    def test_no_search_term_is_the_whole_boq(self):
        self.assertEqual(len(self.header_search()), 3)


class AnUnknownBOQIsNotAnOutageTests(BOQLineSearchTestCase):

    def test_an_unknown_code_is_refused_not_raised(self):
        """`ValidationError` is what the view turns into a 404. Before this it
        was `BOQHeader.DoesNotExist`, which reached the blanket handler and
        became a 500."""
        with self.assertRaises(ValidationError) as caught:
            self.header_search(code='BOQH-9999-9999')
        self.assertIn('BOQH-9999-9999', str(caught.exception))

    def test_a_line_code_where_a_boq_code_goes_is_refused_too(self):
        """The exact mistake: BOQI- is a line, BOQH- is the BOQ it sits on."""
        with self.assertRaises(ValidationError):
            self.header_search(code=self.skilled.code)


class EachLineNamesItsBOQTests(BOQLineSearchTestCase):

    def test_a_row_carries_the_header_it_belongs_to(self):
        """The company-wide list spans every BOQ, so a row that cannot name its
        own header cannot be linked back to one — which is why Nexora AI was
        dropping the "open this BOQ" chip."""
        row = self._rows(self.utils().fetch_company_boq_header_line_items(
            self.company.pk, {'search': self.crane.code}))[0]
        self.assertEqual(row['boq_header_code'], self.header.code)
        self.assertEqual(str(row['boq_header_pk']), str(self.header.pk))
