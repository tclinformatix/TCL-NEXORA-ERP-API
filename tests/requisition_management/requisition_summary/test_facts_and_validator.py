from decimal import Decimal

from django.test import SimpleTestCase

from requisition_management.requisition_summary.models import RequisitionSummaryHeader
from requisition_management.requisition_summary.summarizer.facts import (
    ItemFact, build_header_facts, clean_purpose, format_money, format_quantity, shorten,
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


class CompleteTextTests(SimpleTestCase):

    def test_long_purpose_is_cut_at_a_clause_without_an_ellipsis(self):
        remarks = ("Octane bill for KUET Car(11-0190) used by the consultant team for site visits, "
                   "5,000/- on 08-03-25 and 4,000/- on 11-03-26 as per log book signed by the engineer in charge of the works")
        cleaned = clean_purpose(remarks, limit=120)
        self.assertLessEqual(len(cleaned), 120)
        self.assertNotIn("…", cleaned)
        self.assertEqual(cleaned, "Octane bill for KUET Car(11-0190) used by the consultant team for site visits")

    def test_word_cut_drops_dangling_connectors_and_open_brackets(self):
        self.assertEqual(shorten("Sand filling work for the foundation of the pump house", 30), "Sand filling work")
        self.assertEqual(shorten("Rod binding labour (for 3rd floor columns and beams)", 40), "Rod binding labour")

    def test_ellipses_typed_in_remarks_are_removed(self):
        self.assertEqual(clean_purpose("Cement...for roof slab…urgent"), "Cement for roof slab urgent")


class MergeTests(SimpleTestCase):

    @staticmethod
    def line(id, qty="10", rate="500", amount=None, remarks="Roof slab", item_id=1, unit_id=1, category="BOQ_ITEM", item="Cement", unit="bag"):
        from requisition_management.requisition_summary.summarizer.facts import _Line
        qty = Decimal(qty) if qty else None
        rate = Decimal(rate)
        amount = Decimal(amount) if amount is not None else (qty or 1) * rate
        return _Line(id=id, category=category, item_id=item_id, item=item, unit_id=unit_id, unit=unit,
                     qty=qty, rate=rate if qty else Decimal("0"), amount=amount, remarks=remarks)

    def merge(self, *lines):
        from requisition_management.requisition_summary.summarizer.facts import merge_lines
        return merge_lines(lines)

    def test_same_item_and_unit_sum_quantity_and_amount_keeping_a_shared_rate(self):
        [fact] = self.merge(self.line(1, "10"), self.line(2, "6", remarks="Lintel"), self.line(3, "4", remarks="roof slab"))
        self.assertEqual((fact.id, fact.qty, fact.unit, fact.rate, fact.amount, fact.lines), (1, "20", "bag", "500", "10,000", 3))
        self.assertEqual(fact.purposes, ["Roof slab", "Lintel"])
        self.assertEqual(fact.for_prompt()["purposes"], ["Roof slab", "Lintel"])

    def test_different_rates_merge_without_a_rate(self):
        [fact] = self.merge(self.line(1, "10", "500"), self.line(2, "3", "520"))
        self.assertEqual((fact.qty, fact.rate, fact.amount), ("13", "", "6,560"))

    def test_different_unit_category_or_item_stay_apart(self):
        facts = self.merge(
            self.line(1), self.line(2, unit_id=2, unit="kg"), self.line(3, category="OVERHEAD"), self.line(4, item_id=9, item="Sand"),
        )
        self.assertEqual(len(facts), 4)

    def test_a_line_without_quantity_leaves_the_merge_without_one(self):
        [fact] = self.merge(self.line(1, "10"), self.line(2, qty="", rate="0", amount="700"))
        self.assertEqual((fact.qty, fact.unit, fact.rate, fact.amount), ("", "", "", "5,700"))

    def test_lines_without_an_item_merge_only_on_the_same_purpose(self):
        facts = self.merge(
            self.line(1, qty="", amount="120", item_id=None, item="", remarks="Bridge toll"),
            self.line(2, qty="", amount="120", item_id=None, item="", remarks="bridge toll"),
            self.line(3, qty="", amount="300", item_id=None, item="", remarks="Site conveyance"),
            self.line(4, qty="", amount="50", item_id=None, item="", remarks=""),
            self.line(5, qty="", amount="60", item_id=None, item="", remarks=""),
        )
        self.assertEqual([(f.amount, f.lines) for f in facts], [("240", 2), ("300", 1), ("50", 1), ("60", 1)])


class SameItemAndPlaceholderTests(SimpleTestCase):

    line = staticmethod(MergeTests.line)

    def merge(self, *lines):
        from requisition_management.requisition_summary.summarizer.facts import merge_lines
        return merge_lines(lines)

    def test_one_item_for_several_machines_is_counted_once_and_names_each(self):
        [fact] = self.merge(
            self.line(1, "200", "115", item_id=1, item="Diesel for Excavator", unit="Ltr", remarks="PR3 Road work"),
            self.line(2, "200", "115", item_id=2, item="Diesel for Dump truck", unit="Ltr", unit_id=7, remarks="PR3 Road work"),
            self.line(3, "35", "120", item_id=3, item="Diesel for Bob Cat/JCB/Backhoe loader", unit="ltr.", remarks="Beam casting"),
        )
        self.assertEqual((fact.item, fact.qty, fact.rate, fact.amount, fact.lines), ("Diesel", "435", "", "50,200", 3))
        self.assertEqual(fact.used_for, ["Excavator", "Dump truck", "Bob Cat/JCB/Backhoe loader"])
        self.assertEqual(fact.for_prompt()["used_for"], fact.used_for)

    def test_a_single_machine_keeps_its_full_item_name(self):
        [fact] = self.merge(self.line(1, "30", "115", item="Diesel for Dump truck", unit="Ltr"))
        self.assertEqual((fact.item, fact.used_for), ("Diesel for Dump truck", []))

    def test_every_machine_must_be_named(self):
        diesel = fact(item="Diesel", qty="600", unit="Ltr", rate="115", amount="69,000", purpose="PR3 road work",
                      purposes=["PR3 road work"], used_for=["Excavator", "Dump truck", "Vibratory Roller"])
        self.assertEqual(check_phrase(diesel, "Diesel 600 Ltr @ 115/Ltr = (69,000) for excavator, dump truck and vibratory roller in PR3 road work"), [])
        partial = "Diesel 600 Ltr @ 115/Ltr = (69,000) for excavator in PR3 road work"
        problems = check_phrase(diesel, partial)
        self.assertEqual(problems, ["name everything it was used for: Dump truck, Vibratory Roller"])
        self.assertEqual(repair_phrase(diesel, partial, problems),
                         "Diesel 600 Ltr @ 115/Ltr = (69,000) for Excavator, Dump truck and Vibratory Roller, PR3 road work")
        self.assertEqual(check_phrase(diesel, render_template(diesel)), [])

    def test_template_purposes_drop_working_out_and_collapse_duplicates(self):
        diesel = fact(item="Diesel", qty="65", unit="Ltr", rate="", amount="7,650", used_for=["Dump truck", "Bob Cat"],
                      purpose="x", purposes=["For RCC Beam Palaisading.= Hasnabad up-down - 20ltr.", "For RCC Beam Palaisading.= 31-8-26 =20ltr."])
        self.assertEqual(render_template(diesel), "Diesel 65 Ltr = (7,650) for Dump truck and Bob Cat, RCC Beam Palaisading")
        launch = fact(item="Department", purpose="Launch for SAE, Site Manager = Visit for Beam Casting.")
        self.assertIn("Visit for Beam Casting", render_template(launch))

    def test_placeholder_item_and_unit_never_reach_the_phrase_or_merge_lines(self):
        from requisition_management.requisition_summary.summarizer.facts import _Line
        from types import SimpleNamespace
        from requisition_management.requisition_summary.summarizer import facts as facts_module

        def staged(pk, qty, rate, remarks):
            line = SimpleNamespace(requisition_quantity=Decimal(qty), unit_id=1, unit=SimpleNamespace(symbol="Not Applicable - N/A", name="N/A"),
                                   unit_price=Decimal(rate), requisition_item_id=5, requisition_item=SimpleNamespace(name="other"),
                                   requisition_remarks=remarks)
            return SimpleNamespace(pk=pk, header_type="OVERHEAD", requisition_line=line, staged_quantity=None, amount=Decimal(qty) * Decimal(rate))

        lines = [facts_module._line(staged(1, "1", "700", "Rice cooking pot")), facts_module._line(staged(2, "4", "50", "Bati")),
                 facts_module._line(staged(3, "1", "400", "Pan"))]
        self.assertTrue(all(isinstance(l, _Line) and l.item == "" and l.unit == "" for l in lines))
        pot, bati, pan = self.merge(*lines)
        self.assertEqual((pot.qty, pot.rate, pot.amount, pot.purpose), ("", "", "700", "Rice cooking pot"))
        self.assertEqual((bati.qty, bati.unit, bati.rate), ("4", "", "50"))
        self.assertNotIn("item", pot.for_prompt())
        for f in (pot, bati, pan):
            phrase = render_template(f)
            self.assertNotRegex(phrase, r"(?i)\bother\b|N/A|not applicable")
            self.assertEqual(check_phrase(f, phrase), [], phrase)
        self.assertEqual(render_template(pot), "Rice cooking pot (700)")
        self.assertTrue(any("N/A" in p for p in check_phrase(pot, "Rice cooking pot 1 N/A = (700)")))


class InventedFigureTests(SimpleTestCase):

    def test_no_rate_no_quantity_no_unit_means_none_are_written(self):
        allowance = fact(item="Advance Food Allowance", qty="23", unit="Hr.", rate="", amount="11,000", purpose="S/C Rajib")
        self.assertTrue(any("no rate" in p for p in check_phrase(allowance, "23 Hr. of Advance Food Allowance @ 11,000/Hr = (11,000) for S/C Rajib")))
        cloth = fact(item="", qty="", unit="", rate="", amount="150", purpose="Purchase of Table Cloth for Md. Liakat Ali")
        self.assertTrue(any("no quantity" in p for p in check_phrase(cloth, "Table cloth 150 = (150) for Md. Liakat Ali")))
        self.assertTrue(any("no quantity" in p for p in check_phrase(cloth, "150 Table cloth (150) for Md. Liakat Ali")))
        self.assertEqual(check_phrase(cloth, "Table cloth (150) for Md. Liakat Ali"), [])
        registers = fact(item="", qty="10", unit="", rate="184", amount="1,840", purpose="Stock register and cash book")
        self.assertTrue(any("no unit" in p for p in check_phrase(registers, "10 stock registers @ 184/Unit = (1,840)")))

    def test_amount_first_and_borrowed_names_are_rejected(self):
        pot = fact(item="", qty="", unit="", rate="", amount="700", purpose="Mess -4 Rice cooking pot")
        self.assertTrue(any("start with the item" in p for p in check_phrase(pot, "(700) for Mess -4 Rice cooking pot")))
        registers = fact(item="", qty="10", unit="", rate="184", amount="1,840", purpose="Stock register and cash book")
        self.assertTrue(any("not: mess" in p for p in check_phrase(registers, "10 mess items @ 184 = (1,840) for stock register and cash book")))

    def test_units_written_without_their_dot_still_match(self):
        labour = fact(item="Common Labour", qty="4", unit="Hr.", rate="100", amount="400", purpose="Loading work")
        self.assertEqual(check_phrase(labour, "4 Hr of Common Labour @ 100/Hr = (400) for loading work"), [])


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

    def test_cut_off_phrases_are_rejected(self):
        self.assertTrue(any("in full" in p for p in check_phrase(fact(), "800 bag of cement @ 520/bag = (4,16,000) for roof slab…")))
        self.assertTrue(any("in full" in p for p in check_phrase(fact(), "800 bag of cement @ 520/bag = (4,16,000) for roof slab ...")))
        self.assertTrue(any("mid-clause" in p for p in check_phrase(fact(), "800 bag of cement @ 520/bag = (4,16,000) for roof slab casting of the")))

    def test_every_purpose_of_a_merged_item_must_appear(self):
        merged = fact(qty="20", rate="", amount="10,000", purpose="Roof slab casting; Lintel of 2nd floor",
                      purposes=["Roof slab casting", "Lintel of 2nd floor"], lines=2)
        phrase = "20 bag of cement = (10,000) for roof slab casting"
        problems = check_phrase(merged, phrase)
        self.assertEqual(problems, ["the purpose is missing: Lintel of 2nd floor"])
        repaired = repair_phrase(merged, phrase, problems)
        self.assertEqual(repaired, "20 bag of cement = (10,000) for Roof slab casting and Lintel of 2nd floor")
        self.assertEqual(check_phrase(merged, "20 bag of cement = (10,000) for roof slab and 2nd floor lintel"), [])

    def test_template_never_doubles_for_or_ends_in_an_ellipsis(self):
        long_purpose = "for " + " ".join(["consultant accommodation and site office rent"] * 6)
        phrase = render_template(fact(purpose=long_purpose))
        self.assertNotIn("for for", phrase)
        self.assertNotIn("…", phrase)
        self.assertFalse(phrase.rstrip().endswith((" and", " for", " of")))

    def test_template_always_passes_its_own_check(self):
        samples = [
            fact(purpose="for roof slab casting"),
            fact(qty="20", rate="", amount="10,000", purpose="Roof slab casting; Lintel of 2nd floor",
                 purposes=["Roof slab casting", "Lintel of 2nd floor"], lines=2),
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
            # three identical lines per project merge into one fact each
            self.assertEqual(sum(len(h.items) for h in headers), 3)
            self.assertEqual(sum(i.lines for h in headers for i in h.items), 9)

    def test_fingerprint_changes_when_staging_changes(self):
        line = self.make_line(self.project_a, self.cement, "10", "500")
        item = self.stage(self.project_a, line)
        before = build_header_facts(SHEET_DATE)[0].fingerprint("v", "m")
        item.staged_quantity = Decimal("6")
        item.amount = Decimal("3000")
        item.save()
        after = build_header_facts(SHEET_DATE)[0].fingerprint("v", "m")
        self.assertNotEqual(before, after)
