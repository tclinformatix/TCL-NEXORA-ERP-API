from io import BytesIO
from types import SimpleNamespace
from unittest import mock

import pypdfium2 as pdfium
from openpyxl import load_workbook

from requisition_management.reports.requisition_summary.common.one_page_pdf import OnePagePDFReport
from requisition_management.reports.requisition_summary.daily_site_requisition.utils import ExportDailySiteRequisitionSummaryUtils
from requisition_management.reports.requisition_summary.top_sheet.utils import ExportDailySiteRequisitionSummaryTopSheetUtils
from requisition_management.requisition_summary.models import DailyRequisitionSummaryHeader, RequisitionSummaryHeader

from .base import SHEET_DATE, SummaryFixture

LONG_PARTICULARS = (
    "BOQ Item: 800 bags of cement @ 520/bag = (4,16,000) for 3rd floor roof slab casting & curing + "
    "Generator diesel, 120 ltr @ 110/ltr = (13,200) + Consultant house rent for Feb-2026, 2 Nos @ 15,000 = (30,000) <urgent>; "
    "Overhead: Shahparan bridge toll up/down (120) + Mess bazar, 1 lot = (6,450) for staff lunch"
)


def page_count(pdf_bytes):
    document = pdfium.PdfDocument(pdf_bytes)
    try:
        return len(document)
    finally:
        document.close()


@mock.patch.object(OnePagePDFReport, "_company_logo_bytes", return_value=None)
class ExportTests(SummaryFixture):

    def request(self):
        return SimpleNamespace(user=SimpleNamespace(username="EMP-SUM-1"), query_params={})

    def build_many_projects(self, count):
        from project_management.models import Project
        for index in range(count):
            project = Project.objects.create(
                project_code=f"BULK-{index}", project_type=self.project_a.project_type,
                project_name=f"Bulk Project {index}", short_name=f"B{index}", project_location=self.location,
            )
            self.stage(project, self.make_line(project, self.cement, "800", "520", remarks="Roof slab casting"))
        DailyRequisitionSummaryHeader.objects.filter(date=SHEET_DATE).update(particulars=LONG_PARTICULARS, is_summarized=True)

    def test_small_top_sheet_is_one_unscaled_a4_page(self, _logo):
        self.build_many_projects(3)
        response = ExportDailySiteRequisitionSummaryTopSheetUtils(self.request()).generate_pdf(SHEET_DATE.isoformat())
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        self.assertEqual(page_count(response.content), 1)
        self.assertEqual(response["X-Page-Fit"], "A4 landscape; font=8.5; scale=1.0")

    def test_large_top_sheet_still_fits_one_page(self, _logo):
        self.build_many_projects(60)
        response = ExportDailySiteRequisitionSummaryTopSheetUtils(self.request()).generate_pdf(SHEET_DATE.isoformat())
        self.assertEqual(page_count(response.content), 1)
        self.assertIn("font=6", response["X-Page-Fit"])

    def test_top_sheet_download_and_png_match_one_page(self, _logo):
        self.build_many_projects(12)
        utils = ExportDailySiteRequisitionSummaryTopSheetUtils(self.request())
        pdf = utils.generate_pdf(SHEET_DATE.isoformat(), download=True)
        self.assertTrue(pdf["Content-Disposition"].startswith("attachment"))
        png = utils.generate_image(SHEET_DATE.isoformat())
        self.assertEqual(png["Content-Type"], "image/png")
        self.assertEqual(png.content[:8], b"\x89PNG\r\n\x1a\n")
        from PIL import Image
        image = Image.open(BytesIO(png.content))
        self.assertGreater(image.width, image.height)  # landscape page

    def test_top_sheet_excel_is_formula_driven_and_prints_on_one_page(self, _logo):
        self.build_many_projects(4)
        response = ExportDailySiteRequisitionSummaryTopSheetUtils(self.request()).generate_excel(SHEET_DATE.isoformat())
        ws = load_workbook(BytesIO(response.content)).active
        header_row = next(r for r in range(1, 10) if ws.cell(r, 1).value == "SL")
        first = header_row + 1
        self.assertEqual(ws.cell(first, 6).value, f"=D{first}-E{first}")
        self.assertEqual(ws.cell(first, 7).value, f"=IFERROR(E{first}/D{first},0)")
        total_row = first + 4
        self.assertEqual(ws.cell(total_row, 4).value, f"=SUM(D{first}:D{total_row - 1})")
        self.assertEqual(ws.page_setup.fitToHeight, 1)
        self.assertEqual(ws.page_setup.fitToWidth, 1)
        self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
        self.assertEqual(ws.page_setup.orientation, "landscape")
        widths = {col: ws.column_dimensions[col].width for col in "ABCDEFGH"}
        self.assertEqual(max(widths, key=widths.get), "C")  # particulars is the widest column
        self.assertTrue(ws.protection.sheet)
        self.assertFalse(ws.cell(first, 4).protection.locked)   # amount is an input
        self.assertTrue(ws.cell(first, 6).protection.locked)    # due is a formula

    def test_empty_date_raises_value_error(self, _logo):
        with self.assertRaises(ValueError):
            ExportDailySiteRequisitionSummaryTopSheetUtils(self.request()).generate_pdf("2020-01-01")

    def test_daily_site_exports_handle_general_items_and_staging(self, _logo):
        cement = self.make_line(self.project_a, self.cement, "1000", "520", remarks="Roof slab & columns")
        self.stage(self.project_a, cement, staged="800", paid="1000")
        self.stage(self.project_a, self.make_line(self.project_a, self.diesel, "40", "110"), header_type=RequisitionSummaryHeader.DISEL)
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "4", "0", total="1000"), header_type=RequisitionSummaryHeader.DISEL)
        utils = ExportDailySiteRequisitionSummaryUtils(self.request())

        pdf = utils.generate_pdf(SHEET_DATE.isoformat(), "PRJ-A")
        self.assertEqual(page_count(pdf.content), 1)
        self.assertEqual(utils.generate_image(SHEET_DATE.isoformat(), "PRJ-A").content[:4], b"\x89PNG")

        ws = load_workbook(BytesIO(utils.generate_excel(SHEET_DATE.isoformat(), "PRJ-A").content)).active
        rows = list(ws.iter_rows(values_only=True))
        header_index = next(i for i, r in enumerate(rows) if r[0] == "Project")
        sections = [r[0] for r in rows if r[0] and str(r[0]).startswith("Requisition for")]
        # Fuel first, each item counted once (the old grouping reset the list per item)
        self.assertEqual(sections, ["Requisition for Fuel", "Requisition for BOQ Item"])
        diesel_row = header_index + 3  # header, section, first item
        self.assertEqual(ws.cell(diesel_row, 9).value, f"=ROUND(E{diesel_row}*H{diesel_row},2)")
        self.assertEqual(ws.cell(diesel_row, 11).value, f"=I{diesel_row}-J{diesel_row}")
        total_only_row = diesel_row + 1
        self.assertEqual(ws.cell(total_only_row, 9).value, 1000)   # priced by total: stored figure, no formula
        grand = [r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Grand Total ="][0]
        self.assertTrue(str(ws.cell(grand, 9).value).startswith("=SUBTOTAL(9,"))
        self.assertEqual(ws.page_setup.fitToHeight, 1)
        widths = {col: ws.column_dimensions[col].width for col in "ABCDEFGHIJKLM"}
        self.assertEqual(max(widths, key=widths.get), "D")  # description is the widest column

    def test_files_are_named_company_report_scope_date(self, _logo):
        self.build_many_projects(2)
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "520"))
        DailyRequisitionSummaryHeader.objects.filter(date=SHEET_DATE).update(particulars=LONG_PARTICULARS, is_summarized=True)
        top = ExportDailySiteRequisitionSummaryTopSheetUtils(self.request())
        daily = ExportDailySiteRequisitionSummaryUtils(self.request())
        day = SHEET_DATE.isoformat()

        def name(response):
            return response["Content-Disposition"].split('filename="')[1].split('"')[0]

        self.assertEqual(name(top.generate_pdf(day, download=True)), "SCO_Top-Sheet_All-Projects_15-Sep-2026.pdf")
        self.assertEqual(name(top.generate_image(day)), "SCO_Top-Sheet_All-Projects_15-Sep-2026.png")
        self.assertEqual(name(top.generate_excel(day)), "SCO_Top-Sheet_All-Projects_15-Sep-2026.xlsx")
        self.assertEqual(name(top.generate_pdf(day, "PRJ-A")), "SCO_Top-Sheet_Alpha-Tower_15-Sep-2026.pdf")
        self.assertEqual(name(daily.generate_excel(day, "PRJ-A")), "SCO_Daily-Site-Requisition_Alpha-Tower_15-Sep-2026.xlsx")
        self.assertEqual(name(daily.generate_image(day)), "SCO_Daily-Site-Requisition_All-Projects_15-Sep-2026.png")

    def test_disposition_keeps_non_latin_names_via_rfc5987(self, _logo):
        from requisition_management.reports.requisition_summary.common.one_page_pdf import content_disposition, safe_file_part
        header = content_disposition("SCO_Top-Sheet_ঢাকা-সাইট_15-Sep-2026.pdf")
        self.assertTrue(header.startswith('attachment; filename="SCO_Top-Sheet_15-Sep-2026.pdf"'))
        self.assertIn("filename*=UTF-8''SCO_Top-Sheet_%E0%A6", header)
        self.assertEqual(safe_file_part('Tower "A" / Block, 2'), "Tower-A-Block-2")
        self.assertEqual(safe_file_part("ঢাকা সাইট"), "ঢাকা-সাইট")
