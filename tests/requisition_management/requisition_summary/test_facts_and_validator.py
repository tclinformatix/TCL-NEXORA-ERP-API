from decimal import Decimal

from django.test import SimpleTestCase

from requisition_management.requisition_summary.models import RequisitionSummaryHeader
from requisition_management.requisition_summary.summarizer.facts import (
    ItemFact, build_header_facts, clean_purpose, format_money, format_quantity,
)
from requisition_management.requisition_summary.summarizer.validator import (
    assemble, check_phrase, render_template, repair_phrase, tidy_phrase,
)

from .base import SHEET_DATE, SummaryFixture


def fact(**overrides):
    data = dict(id=1, category="BOQ_ITEM", item="Portland Cement", qty="800", unit="bag", rate="520",
                amount="4,16,000", purpose="Roof slab casting")
    data.update(overrides)
    return ItemFact(**data)


class FormattingTests(SimpleTestCase):

    def test_money_uses_lakh_grouping_and_drops_empty_decimals(self):
        self.assertEqual(format_money(Decimal("416000")), "4,16,000")
        self.assertEqual(format_money(Decimal("12345678.5")), "1,23,45,678.50")
        self.assertEqual(format_money(Decimal("120")), "120")
        self.assertEqual(format_money(None), "0")

    def test_quantity_trims_trailing_zeros(self):
        self.assertEqual(format_quantity(Decimal("800.000")), "800")
        self.assertEqual(format_quantity(Decimal("2.500")), "2.5")
        self.assertEqual(format_quantity(Decimal("0.125")), "0.125")
        self.assertEqual(format_quantity(Decimal("12000")), "12,000")

    def test_purpose_loses_internal_references(self):
        text = "BOQ NO: BOQIJSR.R-2411-00004 Reference: 4: Octane bill for KUET Car(11-0190), previous req no 260315-12410"
        cleaned = clean_purpose(text)
        self.assertNotIn("BOQIJSR", cleaned)
        self.assertNotIn("Reference", cleaned)
        self.assertNotIn("260315-12410", cleaned)
        self.assertIn("Octane bill for KUET Car(11-0190)", cleaned)


class ValidatorTests(SimpleTestCase):

    def test_faithful_phrase_passes(self):
        self.assertEqual(check_phrase(fact(), "800 bags of cement @ 520/bag = (4,16,000) for roof slab casting"), [])

    def test_missing_quantity_or_amount_is_rejected(self):
        problems = check_phrase(fact(), "Cement for roof slab casting (4,16,000)")
        self.assertTrue(any("quantity" in p for p in problems))
        problems = check_phrase(fact(), "800 bags of cement for roof slab casting")
        self.assertTrue(any("amount" in p for p in problems))

    def test_invented_figures_are_rejected(self):
        problems = check_phrase(fact(), "800 bags of cement @ 520/bag = (4,16,000), total 5,00,000")
        self.assertTrue(any("not in the input" in p for p in problems))

    def test_regrouped_digits_still_count_as_the_same_figure(self):
        self.assertEqual(check_phrase(fact(), "800 bag cement @ 520/bag = (416,000) for roof slab casting"), [])

    def test_preamble_and_category_are_rejected(self):
        self.assertTrue(check_phrase(fact(), "Here is the summary: 800 bag cement (4,16,000)"))
        self.assertTrue(check_phrase(fact(), "BOQ Item: 800 bag cement (4,16,000)"))

    def test_amount_must_be_the_parenthesised_figure(self):
        octane = fact(qty="", unit="", rate="", item="Octane", amount="9,000",
                      purpose="Octane bill for KUET Car(11-0190), 5,000/- & 4,000/-")
        # The model overwrote 5,000 with 9,000 inside the remarks: 9,000 is present, but not as the amount.
        problems = check_phrase(octane, "Octane for KUET Car(11-0190), 9,000/- & 4,000/-")
        self.assertTrue(any("amount must be written" in p for p in problems))
        self.assertEqual(check_phrase(octane, "Octane for KUET Car(11-0190) (9,000)"), [])

    def test_unit_must_follow_the_quantity(self):
        problems = check_phrase(fact(), "800 of the Portland composite cement bags @ 520 = (4,16,000) for roof slab casting")
        self.assertTrue(any("unit right after" in p for p in problems))
        self.assertEqual(check_phrase(fact(), "800 big bags of cement @ 520/bag = (4,16,000) for roof slab casting"), [])

    def test_quantity_grouping_is_flexible(self):
        brick = fact(item="Brick", qty="12,000", unit="pcs", rate="14", amount="1,68,000", purpose="")
        self.assertEqual(check_phrase(brick, "12000 pcs of brick @ 14/pcs = (1,68,000)"), [])
        self.assertEqual(check_phrase(brick, "12,000 pcs of brick @ 14/pcs = (1,68,000)"), [])

    def test_rate_must_be_per_the_items_unit(self):
        sand = fact(item="Sand", qty="1,500", unit="cft", rate="65", amount="97,500", purpose="Plaster work 2nd floor")
        problems = check_phrase(sand, "1500 cft of sand @ 65/tonne = (97,500) for plaster work 2nd floor")
        self.assertTrue(any("rate is per cft" in p for p in problems))
        self.assertEqual(check_phrase(sand, "1,500 cft of sand @ 65/cft = (97,500) for plaster work 2nd floor"), [])

    def test_missing_purpose_is_repaired_without_another_call(self):
        rent = fact(item="House Rent", qty="2", unit="Nos", rate="15,000", amount="30,000",
                    purpose="House rent for Consultant Accommodation for the Month of Feb-2026(02nos*15,000/-=30,000/-)")
        phrase = "2 Nos house rent @ 15,000 = (30,000)"
        problems = check_phrase(rent, phrase)
        repaired = repair_phrase(rent, phrase, problems)
        self.assertEqual(repaired, "2 Nos house rent @ 15,000 = (30,000) for Consultant Accommodation for the Month of Feb-2026")
        # Anything wrong besides the purpose still goes back to the model.
        self.assertIsNone(repair_phrase(rent, "2 house rent (30,000)", check_phrase(rent, "2 house rent (30,000)")))

    def test_echoed_item_is_not_passed_off_as_a_purpose(self):
        brick = fact(item="Brick 1st class", qty="12,000", unit="pcs", rate="14", amount="1,68,000", purpose="")
        self.assertEqual(tidy_phrase(brick, "12,000 pcs Brick @ 14/pcs = (1,68,000) for 1st class brick"),
                         "12,000 pcs Brick @ 14/pcs = (1,68,000)")
        self.assertEqual(tidy_phrase(fact(), "800 bag of cement @ 520/bag = (4,16,000) for roof slab casting"),
                         "800 bag of cement @ 520/bag = (4,16,000) for roof slab casting")

    def test_purpose_must_be_kept_and_never_invented(self):
        dropped = check_phrase(fact(), "800 bag of cement @ 520/bag = (4,16,000)")
        self.assertTrue(any("purpose is missing" in p for p in dropped))
        borrowed = check_phrase(fact(purpose=""), "800 bag of cement @ 520/bag = (4,16,000) for plaster work")
        self.assertTrue(any("no purpose" in p for p in borrowed))
        leaked = check_phrase(fact(purpose="Staff mess bazar"), "800 bag of cement @ 520/bag = (4,16,000) for staff lunch party")
        self.assertTrue(any("purpose words not in the input" in p for p in leaked))

    def test_template_always_passes_its_own_check(self):
        samples = [
            fact(),
            fact(qty="", unit="", rate="", amount="9,000", item="Octane", purpose="KUET car 11-0190"),
            fact(item="", purpose="House rent for consultant accommodation"),
            fact(rate="", purpose=""),
        ]
        for sample in samples:
            self.assertEqual(check_phrase(sample, render_template(sample)), [], render_template(sample))

    def test_assemble_groups_by_category_in_fact_order(self):
        facts = [fact(id=1, category="FUEL"), fact(id=2), fact(id=3)]
        line = assemble(facts, {1: "a", 2: "b", 3: "c"})
        self.assertEqual(line, "Fuel: a; BOQ Item: b + c")


class BuildFactsTests(SummaryFixture):

    def test_staged_quantity_is_what_the_model_sees(self):
        line = self.make_line(self.project_a, self.cement, "1000", "520", remarks="Reference: 2: Roof slab")
        self.stage(self.project_a, line, staged="800")
        [header] = build_header_facts(SHEET_DATE)
        [item] = header.items
        self.assertEqual((item.qty, item.unit, item.rate, item.amount), ("800", "bag", "520", "4,16,000"))
        self.assertEqual(item.purpose, "Roof slab")

    def test_rate_is_left_out_when_it_would_not_equal_the_amount(self):
        line = self.make_line(self.project_a, self.cement, "1", "100000")
        item = self.stage(self.project_a, line)
        item.amount = Decimal("4000")  # a legacy line that inherited another line's amount
        item.save()
        [header] = build_header_facts(SHEET_DATE)
        self.assertEqual((header.items[0].qty, header.items[0].rate, header.items[0].amount), ("1", "", "4,000"))

    def test_items_follow_sheet_category_order(self):
        cement = self.make_line(self.project_a, self.cement, "10", "500")
        diesel = self.make_line(self.project_a, self.diesel, "50", "110")
        self.stage(self.project_a, cement, header_type=RequisitionSummaryHeader.OVERHEAD)
        self.stage(self.project_a, diesel, header_type=RequisitionSummaryHeader.DISEL)
        [header] = build_header_facts(SHEET_DATE)
        self.assertEqual([i.category for i in header.items], ["FUEL", "OVERHEAD"])

    def test_query_count_does_not_grow_with_projects(self):
        for project in (self.project_a, self.project_b, self.project_other):
            for _ in range(3):
                self.stage(project, self.make_line(project, self.cement, "5", "500"))
        with self.assertNumQueries(2):
            headers = build_header_facts(SHEET_DATE)
            self.assertEqual(sum(len(h.items) for h in headers), 9)

    def test_fingerprint_changes_when_staging_changes(self):
        line = self.make_line(self.project_a, self.cement, "10", "500")
        item = self.stage(self.project_a, line)
        before = build_header_facts(SHEET_DATE)[0].fingerprint("v", "m")
        item.staged_quantity = Decimal("6")
        item.amount = Decimal("3000")
        item.save()
        after = build_header_facts(SHEET_DATE)[0].fingerprint("v", "m")
        self.assertNotEqual(before, after)
